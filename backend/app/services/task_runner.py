import asyncio
import time
from typing import Any

from app.config import get_settings
from app.models.document import Segment
from app.providers import get_provider
from app.services.rewrite_plan import prepare_rewrite_run
from app.services.section_context import section_context_for_segment
from app.services.segment_executor import (
    QualityCheckFailed,
    QualityCheckRetry,
    _candidate_count,
    _execute_segment_with_retry,
    rewrite_segment_with_retry,
)
from app.services.segment_state import mark_rewrite_done, mark_rewrite_failed
from app.services.store import get_document, get_task
from app.services.task_state import (
    append_task_log,
    increment_processed,
    mark_task_completed,
    mark_task_failed,
    mark_task_processing,
    set_task_totals,
)
from app.services.strategy import (
    build_rewrite_options,
    describe_prompt_source,
)
from app.services.usage_history import record_task_status


def _normalized_provider(raw: str) -> str:
    return "provider_a" if raw.lower() in {"provider_a", "providera"} else "mock"


def _single_or_mixed(values: set) -> str | None:
    if not values:
        return None
    if len(values) == 1:
        return next(iter(values))
    return "mixed"


def _build_base_run_meta(
    provider_raw: str,
    language: str,
    strength: str,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
) -> dict:
    return {
        "provider": _normalized_provider(provider_raw),
        "language": language,
        "strength": strength,
        "section_aware": True,
        "preset": preset,
        "protected_terms": list(protected_terms or []),
        "style_profile": style_profile,
        "change_density": change_density,
        # Never store the raw style sample in run meta (it would leak into the
        # frontend, history, usage, export package, and quality report); only a
        # boolean flag that a custom sample was supplied is recorded.
        "style_sample_configured": bool((style_sample or "").strip()),
    }


def _segment_rewrite_options(
    document: Any,
    segment: Segment,
    language: str,
    strength: str,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
) -> dict:
    """Strategy options for one segment, with its real section context applied.

    This is the single source of truth for "which prompt/profile does this
    segment actually get": both the run-meta aggregation and the per-segment
    provider call must agree with it.
    """
    section_options = section_context_for_segment(document, segment)
    options = build_rewrite_options(
        seg_id=segment.seg_id,
        segment_type=segment.type,
        language=language,
        strength=strength,
        section_kind=section_options.get("section_kind", "unknown"),
        source_text=segment.text,
        preset=preset,
        protected_terms=protected_terms or [],
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
    )
    options.update(section_options)
    return options


def _build_run_meta(
    provider_raw: str,
    language: str,
    strength: str,
    document: Any,
    targets: list[Segment],
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
) -> dict:
    """Low-key evidence of which strategies actually drive this run.

    Aggregated from the real rewrite targets (after the rewrite plan), so a
    methods-only run reports the conservative profile and a mixed-section run
    reports ``mixed`` plus the full per-kind arrays.
    """
    meta = _build_base_run_meta(
        provider_raw,
        language,
        strength,
        preset,
        protected_terms,
        style_profile,
        change_density,
        style_sample,
    )

    if not targets:
        # No rewrite targets (e.g. every segment protected). The legacy fields
        # are required strings in the frontend RewriteMeta contract, so fall
        # back to the deterministic request-level values (language + strength
        # only — no per-segment guessing). Profile/section evidence stays
        # empty/None because no segment strategy was actually applied.
        fallback = build_rewrite_options(
            seg_id=0, segment_type="paragraph", language=language, strength=strength
        )
        meta.update(
            {
                "strategy_strength": fallback["strategy_strength"],
                "requested_strategy_strength": fallback["requested_strategy_strength"],
                "prompt_profile": fallback["prompt_profile"],
                "prompt_profiles": [],
                "system_prompt_source": describe_prompt_source(fallback["prompt_profile"]),
                "humanizer_profile": None,
                "humanizer_profiles": [],
                "humanizer_sources": [],
                "section_kinds": [],
            }
        )
        return meta

    prompt_profiles: set[str] = set()
    humanizer_profiles: set[str] = set()
    humanizer_sources: set[str] = set()
    section_kinds: set[str] = set()
    strategy_strengths: set[str] = set()
    requested_strategy_strengths: set[str] = set()

    for segment in targets:
        options = _segment_rewrite_options(
            document,
            segment,
            language,
            strength,
            preset,
            protected_terms,
            style_profile,
            change_density,
            style_sample,
        )
        if options.get("prompt_profile"):
            prompt_profiles.add(options["prompt_profile"])
        if options.get("humanizer_profile"):
            humanizer_profiles.add(options["humanizer_profile"])
        if options.get("section_kind"):
            section_kinds.add(options["section_kind"])
        if options.get("strategy_strength"):
            strategy_strengths.add(options["strategy_strength"])
        if options.get("requested_strategy_strength"):
            requested_strategy_strengths.add(options["requested_strategy_strength"])
        humanizer_sources.update(options.get("humanizer_sources", []))

    selected_prompt = _single_or_mixed(prompt_profiles)

    meta.update(
        {
            "strategy_strength": _single_or_mixed(strategy_strengths),
            "requested_strategy_strength": _single_or_mixed(requested_strategy_strengths),
            "prompt_profile": selected_prompt,
            "prompt_profiles": sorted(prompt_profiles),
            "system_prompt_source": (
                describe_prompt_source(selected_prompt)
                if selected_prompt and selected_prompt != "mixed"
                else "；".join(
                    describe_prompt_source(profile) for profile in sorted(prompt_profiles)
                )
            ),
            "humanizer_profile": _single_or_mixed(humanizer_profiles),
            "humanizer_profiles": sorted(humanizer_profiles),
            "humanizer_sources": sorted(humanizer_sources),
            "section_kinds": sorted(section_kinds),
        }
    )
    return meta


def _quality_enabled() -> bool:
    return get_settings().rewrite_quality_check


async def run_rewrite_task(
    task_id: str,
    doc_id: str,
    language: str,
    strength: str,
    protected_seg_ids: list[int],
    target_seg_ids: list[int] | None = None,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
) -> None:
    """Run a rewrite task.

    Full rewrite (``target_seg_ids is None``): process every non-protected
    segment. Single-segment retry (``target_seg_ids`` given): process only the
    requested segment IDs, resetting them to ``pending`` first and leaving all
    other segments untouched. A requested protected segment is marked
    ``skipped`` and never sent to the provider.

    Any orchestration-level failure (provider construction, strategy artifact
    loading, missing document) must still leave the task in a terminal state:
    otherwise the frontend polls forever and the document can never be deleted
    (``has_active_tasks`` would stay true). Per-segment failures are already
    isolated inside ``worker``.
    """
    task = get_task(task_id)
    if task is None:
        return
    try:
        await _run_rewrite_task_inner(
            task,
            doc_id,
            language,
            strength,
            protected_seg_ids,
            target_seg_ids,
            preset,
            protected_terms,
            style_profile,
            change_density,
            style_sample,
        )
    except Exception as exc:  # noqa: BLE001 - task must reach a terminal state.
        mark_task_failed(task, exc)
    finally:
        # Reflect the task's terminal status on its recent-history entry (if any).
        record_task_status(doc_id, task.get("status"))


async def _run_rewrite_task_inner(
    task: dict,
    doc_id: str,
    language: str,
    strength: str,
    protected_seg_ids: list[int],
    target_seg_ids: list[int] | None = None,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
) -> None:
    settings = get_settings()
    document = get_document(doc_id)
    if document is None:
        raise RuntimeError(f"Document not found: {doc_id}")
    mark_task_processing(task)

    # Heading/user protection and stale accept-reject resets live in the
    # rewrite plan rules (see app.services.rewrite_plan for the v1.0 semantics).
    run_plan = prepare_rewrite_run(
        document,
        protected_seg_ids=protected_seg_ids,
        target_seg_ids=target_seg_ids,
    )
    skipped = run_plan.skipped
    targets = run_plan.targets

    # Record which provider / strategy profiles actually drive this run so the
    # UI can show low-key "skill applied" evidence. Built AFTER the rewrite plan
    # so the meta reflects the real target segments, not a default guess.
    run_meta = _build_run_meta(
        settings.rewrite_provider,
        language,
        strength,
        document,
        targets,
        preset,
        protected_terms,
        style_profile,
        change_density,
        style_sample,
    )
    task["meta"] = run_meta
    document.meta["rewrite"] = run_meta

    set_task_totals(task, skipped_count=len(skipped), target_count=len(targets))

    provider = get_provider()
    semaphore = asyncio.Semaphore(settings.rewrite_concurrency)

    async def worker(segment: Segment) -> None:
        async with semaphore:
            started = time.perf_counter()
            try:
                result = await rewrite_segment_with_retry(
                    provider=provider,
                    document=document,
                    segment=segment,
                    language=language,
                    strength=strength,
                    preset=preset,
                    protected_terms=protected_terms or [],
                    style_profile=style_profile,
                    change_density=change_density,
                    style_sample=style_sample,
                )
                mark_rewrite_done(segment, result.rewritten_text)
                append_task_log(
                    task,
                    {
                        "seg_id": segment.seg_id,
                        "status": "done",
                        "provider": result.provider,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    },
                )
            except Exception as exc:  # noqa: BLE001 - failures must be isolated per segment.
                mark_rewrite_failed(segment, str(exc))
                append_task_log(
                    task,
                    {
                        "seg_id": segment.seg_id,
                        "status": "failed",
                        "error": str(exc),
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    },
                )
            finally:
                increment_processed(task)

    await asyncio.gather(*(worker(segment) for segment in targets))
    # Terminal status reflects the segments processed in THIS run, so a retry of
    # a single segment reports its own success/failure rather than the whole doc.
    mark_task_completed(task, skipped + targets)


async def _rewrite_with_retry(
    provider: Any,
    segment: Segment,
    language: str,
    strength: str,
    context: dict[str, str] | None = None,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
    style_prompt_override: str | None = None,
):
    """Backward-compatible positional wrapper for existing importers."""

    return await _execute_segment_with_retry(
        provider=provider,
        segment=segment,
        language=language,
        strength=strength,
        context=context,
        preset=preset,
        protected_terms=protected_terms or [],
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
        style_prompt_override=style_prompt_override,
        quality_enabled=_quality_enabled(),
        candidate_count_selector=_candidate_count,
    )
