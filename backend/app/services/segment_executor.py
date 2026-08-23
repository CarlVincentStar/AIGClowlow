"""Shared, bounded execution for one document segment.

The caller owns segment lifecycle mutations.  This service attaches only the
quality report produced for the selected candidate and returns the provider
result.  A provider-call gate, when supplied, runs immediately before every
actual provider invocation (including every candidate and retry attempt).

The in-memory gate is a test/local implementation of that boundary.  The agent
runner must replace it with a repository-owned gate that atomically reserves a
call from the current executing snapshot, validates the worker lease, and
re-checks cancellation before returning.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from tenacity import (
    AsyncRetrying,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings
from app.models.document import Document, Segment
from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider
from app.services.humanizer_signals import score_rewrite_candidate
from app.services.section_context import section_context_for_segment
from app.services.strategy import (
    attach_candidate_metadata,
    audit_rewrite,
    build_rewrite_options,
    check_quality,
)
from app.services.usage_history import record_provider_call


class ProviderCallRejected(RuntimeError):
    """A provider call was stopped at the last safe pre-call boundary."""


class ProviderCallBudgetExhausted(ProviderCallRejected):
    """The durable provider-call allowance is exhausted."""


class ProviderCallCancelled(ProviderCallRejected):
    """The owning run was cancelled before the provider call started."""


class ProviderCallStorageFailed(ProviderCallRejected):
    """The durable pre-call authority store could not be read or written."""


class ProviderCallGate(Protocol):
    """Atomic pre-call authority boundary.

    Implementations must serialize concurrent reservations and return only
    after one call has been reserved.  The durable implementation must read a
    repository-owned executing snapshot, verify its lease, and re-check cancel
    in the same atomic operation.  Raising leaves the provider untouched.
    """

    async def __call__(self) -> None:
        raise NotImplementedError


class InMemoryProviderCallGate:
    """Concurrency-safe local gate used by contract tests and offline callers."""

    def __init__(self, max_calls: int):
        if type(max_calls) is not int or max_calls < 0:
            raise ValueError("max_calls must be a nonnegative integer")
        self._max_calls = max_calls
        self._calls = 0
        self._cancelled = False
        self._lock = asyncio.Lock()

    @property
    def reserved_calls(self) -> int:
        return self._calls

    async def cancel(self) -> None:
        async with self._lock:
            self._cancelled = True

    async def __call__(self) -> None:
        async with self._lock:
            if self._cancelled:
                raise ProviderCallCancelled("provider call cancelled")
            if self._calls >= self._max_calls:
                raise ProviderCallBudgetExhausted("provider call budget exhausted")
            self._calls += 1


class QualityCheckFailed(Exception):
    """Quality checker returned a hard fail; not retryable."""


class QualityCheckRetry(Exception):
    """Quality checker asked for another attempt; retryable."""


CONSERVATIVE_SECTIONS = {"methods", "data", "model", "results", "robustness"}
HIGH_REWRITE_SECTIONS = {
    "abstract",
    "introduction",
    "literature_review",
    "discussion",
    "conclusion",
}

CANDIDATE_GOALS = {
    1: "句式重组优先：打破整齐连接词和套话，但保留原论点。",
    2: "节奏自然优先：调整长短句分布，减少模板化学术连接词。",
    3: "压缩冗余优先：去掉空泛总结和解释性膨胀，保持科研语域。",
}


def _quality_enabled() -> bool:
    return get_settings().rewrite_quality_check


def _candidate_count(
    language: str, strength: str, section_kind: str, humanizer_profile: str | None
) -> int:
    if language != "zh" or strength == "light":
        return 1
    if section_kind in CONSERVATIVE_SECTIONS or humanizer_profile == "zh_scientific_conservative":
        return 1
    if section_kind not in HIGH_REWRITE_SECTIONS:
        return 1
    settings = get_settings()
    if strength == "strong":
        return settings.rewrite_candidates_strong
    return settings.rewrite_candidates_standard


def _candidate_goal(candidate_index: int) -> str:
    return CANDIDATE_GOALS.get(candidate_index, CANDIDATE_GOALS[1])


def _safe_provider_validation_issue(exc: ValueError) -> str:
    """Map provider validation failures to stable, non-sensitive evidence."""

    lowered = str(exc).lower()
    if any(token in lowered for token in ("wrapper", "explanation", "control", "context", "tag")):
        return "provider output failed wrapper validation"
    return "provider output was invalid"


def _segment_context(document: Document, segment: Segment, window: int = 1) -> dict[str, str]:
    index = next(
        (i for i, item in enumerate(document.segments) if item.seg_id == segment.seg_id),
        -1,
    )
    if index < 0:
        return {"context_before": "", "context_after": ""}

    before_items = [
        item.text.strip()
        for item in document.segments[max(0, index - window) : index]
        if item.text.strip()
    ]
    after_items = [
        item.text.strip()
        for item in document.segments[index + 1 : index + 1 + window]
        if item.text.strip()
    ]
    return {
        "context_before": "\n".join(before_items)[-500:],
        "context_after": "\n".join(after_items)[:500],
    }


async def _noop_provider_call_gate() -> None:
    return None


async def rewrite_segment_with_retry(
    *,
    provider: RewriteProvider,
    document: Document,
    segment: Segment,
    language: str,
    strength: str,
    preset: str,
    protected_terms: list[str],
    style_profile: str,
    change_density: str,
    style_sample: str | None,
    style_prompt_override: str | None = None,
    before_provider_call: ProviderCallGate | Callable[[], Awaitable[None]] | None = None,
    candidate_count_override: int | None = None,
) -> RewriteResult:
    """Attach only quality evidence and return the selected rewrite result.

    ``candidate_count_override`` is the agent run's frozen upper bound. Legacy
    callers omit it and retain the section-aware live configuration selector.
    Both paths still force one candidate for conservative, unknown, and light
    rewrites.
    """

    context = {
        **_segment_context(document, segment),
        **section_context_for_segment(document, segment),
    }
    return await _execute_segment_with_retry(
        provider=provider,
        segment=segment,
        language=language,
        strength=strength,
        context=context,
        preset=preset,
        protected_terms=protected_terms,
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
        style_prompt_override=style_prompt_override,
        before_provider_call=before_provider_call,
        candidate_count_override=candidate_count_override,
    )


async def _execute_segment_with_retry(
    *,
    provider: RewriteProvider,
    segment: Segment,
    language: str,
    strength: str,
    context: dict[str, str] | None,
    preset: str,
    protected_terms: list[str],
    style_profile: str,
    change_density: str,
    style_sample: str | None,
    style_prompt_override: str | None = None,
    before_provider_call: ProviderCallGate | Callable[[], Awaitable[None]] | None = None,
    candidate_count_override: int | None = None,
    quality_enabled: bool | None = None,
    candidate_count_selector: Callable[[str, str, str, str | None], int] | None = None,
) -> RewriteResult:
    """Compatibility seam used by the legacy positional wrapper."""

    quality_on = _quality_enabled() if quality_enabled is None else quality_enabled
    if candidate_count_override is not None and (
        type(candidate_count_override) is not int
        or not 1 <= candidate_count_override <= 3
    ):
        raise ValueError("candidate_count_override must be between one and three")
    select_candidate_count = candidate_count_selector or _candidate_count
    gate = before_provider_call or _noop_provider_call_gate
    retry_hint: str | None = None
    attempt_no = 0

    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.1, min=0.1, max=2),
        retry=retry_if_not_exception_type((QualityCheckFailed, ProviderCallRejected)),
        reraise=True,
    ):
        with attempt:
            attempt_no += 1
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
                protected_terms=protected_terms,
                style_profile=style_profile,
                change_density=change_density,
                style_sample=style_sample,
                style_prompt_override=style_prompt_override,
            )
            if retry_hint:
                options["quality_retry_hint"] = retry_hint
            if context:
                options.update(context)

            section_kind = options.get("section_kind", "unknown")
            humanizer_profile = options.get("humanizer_profile")
            if candidate_count_override is None:
                candidate_count = select_candidate_count(
                    language,
                    strength,
                    section_kind,
                    humanizer_profile,
                )
            elif (
                language != "zh"
                or strength == "light"
                or section_kind in CONSERVATIVE_SECTIONS
                or humanizer_profile == "zh_scientific_conservative"
                or section_kind not in HIGH_REWRITE_SECTIONS
            ):
                candidate_count = 1
            else:
                candidate_count = candidate_count_override
            best_result: RewriteResult | None = None
            best_report = None
            best_score: float | None = None
            best_candidate_index: int | None = None
            last_rejected_report = None
            candidate_scores: list[dict[str, Any]] = []

            for candidate_index in range(1, candidate_count + 1):
                candidate_options = dict(options)
                candidate_options["candidate_index"] = candidate_index
                candidate_options["candidate_count"] = candidate_count
                candidate_options["candidate_goal"] = _candidate_goal(candidate_index)

                try:
                    await gate()
                    result = await provider.rewrite(
                        segment.text,
                        language=language,
                        strength=strength,
                        options=candidate_options,
                    )
                    record_provider_call(
                        input_chars=len(segment.text or ""),
                        output_chars=len(result.rewritten_text or ""),
                        candidate_call=candidate_count > 1,
                    )
                except ValueError as exc:
                    candidate_scores.append(
                        {
                            "candidate_index": candidate_index,
                            "score": -100.0,
                            "action": "fail",
                            "risk_before": None,
                            "risk_after": None,
                            "risk_delta": None,
                            "changed_ratio": 0.0,
                            "issues": [_safe_provider_validation_issue(exc)],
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
                action_penalty = {
                    "pass": 0,
                    "review": -8,
                    "retry": -25,
                    "fail": -100,
                }.get(report.action, -25)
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

    raise RuntimeError("segment rewrite exhausted without a result")


def _quality_message(outcome: Any) -> str:
    hint = getattr(outcome, "retry_hint", "") or "原意保持或可读性未达标"
    return f"质量检查未通过：{hint}"


__all__ = [
    "InMemoryProviderCallGate",
    "ProviderCallBudgetExhausted",
    "ProviderCallCancelled",
    "ProviderCallGate",
    "ProviderCallRejected",
    "QualityCheckFailed",
    "QualityCheckRetry",
    "rewrite_segment_with_retry",
]
