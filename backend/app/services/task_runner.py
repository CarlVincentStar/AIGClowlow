import asyncio
import time
from typing import Any

from tenacity import (
    AsyncRetrying,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings
from app.models.document import Segment
from app.models.provider import RewriteResult
from app.providers import get_provider
from app.services.humanizer_signals import score_rewrite_candidate
from app.services.rewrite_plan import prepare_rewrite_run
from app.services.section_context import section_context_for_segment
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
    attach_candidate_metadata,
    audit_rewrite,
    build_rewrite_options,
    check_quality,
    describe_prompt_source,
)
from app.services.usage_history import record_provider_call, record_task_status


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


class QualityCheckFailed(Exception):
    """Quality checker returned a hard fail; not retryable."""


class QualityCheckRetry(Exception):
    """Quality checker asked for another attempt; retryable."""


def _quality_enabled() -> bool:
    return get_settings().rewrite_quality_check


# v1.5 best-of-N gating. Conservative scientific-fact sections stay single
# candidate (do-no-harm); only high-risk Chinese discursive sections get a
# bounded best-of-N pass. Unknown sections also stay single candidate so a
# missing/ambiguous heading never multiplies provider calls.
CONSERVATIVE_SECTIONS = {"methods", "data", "model", "results", "robustness"}
HIGH_REWRITE_SECTIONS = {
    "abstract",
    "introduction",
    "literature_review",
    "discussion",
    "conclusion",
}

# Per-candidate emphasis. Passed to the provider as a read-only control hint so
# repeated calls explore different rewrite directions instead of near-duplicates.
CANDIDATE_GOALS = {
    1: "句式重组优先：打破整齐连接词和套话，但保留原论点。",
    2: "节奏自然优先：调整长短句分布，减少模板化学术连接词。",
    3: "压缩冗余优先：去掉空泛总结和解释性膨胀，保持科研语域。",
}

def _candidate_count(
    language: str, strength: str, section_kind: str, humanizer_profile: str | None
) -> int:
    if language != "zh" or strength == "light":
        return 1
    if section_kind in CONSERVATIVE_SECTIONS or humanizer_profile == "zh_scientific_conservative":
        return 1
    # Only known high-risk discursive sections get best-of-N. (An unknown
    # section defaults to the humanized profile but is not reliably discursive,
    # so it stays single-candidate to avoid multiplying low-value calls.)
    if section_kind not in HIGH_REWRITE_SECTIONS:
        return 1
    settings = get_settings()
    if strength == "strong":
        return settings.rewrite_candidates_strong
    return settings.rewrite_candidates_standard


def _candidate_goal(candidate_index: int) -> str:
    return CANDIDATE_GOALS.get(candidate_index, CANDIDATE_GOALS[1])


def _segment_context(document: Any, segment: Segment, window: int = 1) -> dict[str, str]:
    """Collect nearby segment text to give the provider coherence context.

    Returns the ``window`` previous and next non-empty segment texts (clamped to
    a few hundred characters). This is passed to the provider as read-only
    context; it is never rewritten as output.
    """
    index = next(
        (i for i, item in enumerate(document.segments) if item.seg_id == segment.seg_id),
        -1,
    )
    if index < 0:
        return {"context_before": "", "context_after": ""}

    before_items = []
    for item in document.segments[max(0, index - window):index]:
        if item.text.strip():
            before_items.append(item.text.strip())

    after_items = []
    for item in document.segments[index + 1:index + 1 + window]:
        if item.text.strip():
            after_items.append(item.text.strip())

    return {
        "context_before": "\n".join(before_items)[-500:],
        "context_after": "\n".join(after_items)[:500],
    }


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
                context = {
                    **_segment_context(document, segment),
                    **section_context_for_segment(document, segment),
                }
                result = await _rewrite_with_retry(
                    provider,
                    segment,
                    language,
                    strength,
                    context=context,
                    preset=preset,
                    protected_terms=protected_terms,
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
):
    quality_on = _quality_enabled()
    retry_hint: str | None = None
    attempt_no = 0

    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.1, min=0.1, max=2),
        # Retry on provider errors and quality "retry"; never retry a hard fail.
        retry=retry_if_not_exception_type(QualityCheckFailed),
        reraise=True,
    ):
        with attempt:
            attempt_no += 1
            # Build options fresh each attempt so a retry hint from the previous
            # audit can be threaded into the provider call.
            section_options = context or {}
            section_kind = section_options.get("section_kind", "unknown")
            options = build_rewrite_options(
                seg_id=segment.seg_id,
                segment_type=segment.type,
                language=language,
                strength=strength,
                section_kind=section_kind,
                source_text=segment.text,
                preset=preset,
                protected_terms=protected_terms or [],
                style_profile=style_profile,
                change_density=change_density,
                style_sample=style_sample,
            )
            if retry_hint:
                options["quality_retry_hint"] = retry_hint
            if context:
                options.update(context)

            # v1.5 bounded best-of-N: high-risk zh discursive sections generate a
            # few candidates with different goals; conservative/light/en/unknown
            # stay single-candidate. The best AVAILABLE (non-fail) candidate is
            # chosen by local AI-risk signal + quality action; hard redlines lose
            # heavily. A "review" winner is still returned (UI asks to inspect);
            # a "retry" winner re-raises to the outer retry loop as before.
            candidate_count = _candidate_count(
                language,
                strength,
                options.get("section_kind", "unknown"),
                options.get("humanizer_profile"),
            )
            best_result: RewriteResult | None = None
            best_report = None
            best_score: float | None = None
            best_candidate_index: int | None = None
            last_rejected_report = None
            candidate_scores: list[dict] = []

            for candidate_index in range(1, candidate_count + 1):
                candidate_options = dict(options)
                candidate_options["candidate_index"] = candidate_index
                candidate_options["candidate_count"] = candidate_count
                candidate_options["candidate_goal"] = _candidate_goal(candidate_index)

                try:
                    result = await provider.rewrite(
                        segment.text,
                        language=language,
                        strength=strength,
                        options=candidate_options,
                    )
                    # Count each actual candidate call (not just each segment) for
                    # the lightweight usage snapshot. ``candidate_call`` flags the
                    # best-of-N case so the UI can show how many extra candidate
                    # explorations happened beyond the base pass.
                    record_provider_call(
                        input_chars=len(segment.text or ""),
                        output_chars=len(result.rewritten_text or ""),
                        candidate_call=candidate_count > 1,
                    )
                except ValueError as exc:
                    # ProviderA uses ValueError for malformed model outputs after
                    # the HTTP call succeeds, for example wrapper labels, control
                    # tag echoes, or explanation leakage. That is a bad candidate,
                    # not a reason to skip evaluating the remaining candidates in
                    # the same best-of-N pass.
                    candidate_scores.append(
                        {
                            "candidate_index": candidate_index,
                            "score": -100.0,
                            "action": "fail",
                            "risk_before": None,
                            "risk_after": None,
                            "risk_delta": None,
                            "changed_ratio": 0.0,
                            "issues": [str(exc)[:240]],
                            "integrity_status": "not_checked",
                        }
                    )
                    continue

                checker_outcome = None
                if quality_on:
                    checker_outcome = check_quality(
                        segment.text,
                        result.rewritten_text,
                        language=language,
                        strength=strength,
                    )

                report = audit_rewrite(
                    segment.text,
                    result.rewritten_text,
                    language=language,
                    strength=strength,
                    attempts=attempt_no,
                    checker_outcome=checker_outcome,
                    section_kind=options.get("section_kind", "unknown"),
                    humanizer_profile=options.get("humanizer_profile"),
                    protected_terms=options.get("protected_terms", []),
                    evidence_level=(
                        "demo" if result.provider.lower() == "mock" else "local_heuristic"
                    ),
                )
                signal_score = score_rewrite_candidate(
                    segment.text,
                    result.rewritten_text,
                    section_kind=options.get("section_kind", "unknown"),
                    strength=strength,
                    hard_issue_count=sum(
                        [len(report.integrity_issues), int(report.action == "fail")]
                    ),
                )
                action_penalty = {"pass": 0, "review": -8, "retry": -25, "fail": -100}.get(
                    report.action, -25
                )
                # Demo mode still needs deterministic internal candidate
                # selection, but that private ranking must never be exposed as
                # a quality score.
                audit_selection_score = (
                    report.overall_score if report.overall_score is not None else 100.0
                )
                final_score = signal_score.score + action_penalty + audit_selection_score / 20
                is_demo = report.evidence_level == "demo"
                candidate_scores.append(
                    {
                        "candidate_index": candidate_index,
                        "score": None if is_demo else round(final_score, 2),
                        "action": report.action,
                        "risk_before": report.risk_before,
                        "risk_after": report.risk_after,
                        "risk_delta": report.risk_delta,
                        "changed_ratio": report.changed_ratio,
                        "issues": report.issues[:3],
                        "integrity_status": report.integrity_status,
                        "evidence_level": report.evidence_level,
                        "meaning_check_status": report.meaning_check_status,
                    }
                )

                if report.integrity_status == "failed":
                    last_rejected_report = report
                    continue

                if report.action != "fail" and (
                    best_score is None or final_score > best_score
                ):
                    best_result = result
                    best_report = report
                    best_score = final_score
                    best_candidate_index = candidate_index

            if best_result is None or best_report is None:
                if last_rejected_report is not None:
                    segment.quality_report = attach_candidate_metadata(
                        last_rejected_report,
                        selected_candidate=None,
                        candidate_count=candidate_count,
                        candidate_scores=candidate_scores,
                    )
                    retry_hint = last_rejected_report.retry_hint
                    raise QualityCheckRetry(_quality_message(last_rejected_report))
                failed_score = candidate_scores[-1] if candidate_scores else {}
                raise QualityCheckFailed(
                    str(failed_score.get("issues") or "所有候选均未通过质量检查")
                )

            best_report = attach_candidate_metadata(
                best_report,
                selected_candidate=best_candidate_index or 1,
                candidate_count=candidate_count,
                candidate_scores=candidate_scores,
            )
            segment.quality_report = best_report

            if best_report.action == "retry":
                retry_hint = best_report.retry_hint
                raise QualityCheckRetry(_quality_message(best_report))
            return best_result


def _quality_message(outcome: Any) -> str:
    hint = getattr(outcome, "retry_hint", "") or "原意保持或可读性未达标"
    return f"质量检查未通过：{hint}"
