"""Bounded candidate generation, quality classification, and retry tools."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass

from app.agent.domain import ToolResult
from app.models.document import QualityReport, Segment
from app.services.segment_executor import (
    ProviderCallBudgetExhausted,
    ProviderCallCancelled,
    ProviderCallRejected,
    ProviderCallStorageFailed,
    QualityCheckFailed,
    QualityCheckRetry,
)
from app.services.segment_state import (
    mark_rewrite_done,
    mark_rewrite_failed,
    mark_rewrite_started,
)

from .contracts import (
    GenerateCandidatesInput,
    RetrySegmentsInput,
    SegmentIdsInput,
    ToolContext,
    rejected,
    tool_error,
)
from .document import authorize_scope


@dataclass(frozen=True)
class _ExecutionOutcome:
    segment_id: int
    succeeded: bool
    error_code: str | None = None


_NON_RETRYABLE_FAILURE_CODES = frozenset(
    {
        "provider_gate_storage_failed",
        "provider_call_cancelled",
        "provider_call_rejected",
        "provider_budget_exhausted",
        "quality_hard_failure",
    }
)
_ERROR_PRIORITY = {
    "provider_gate_storage_failed": -1,
    "provider_call_cancelled": 0,
    "provider_call_rejected": 1,
    "provider_budget_exhausted": 2,
    "quality_hard_failure": 3,
    "quality_retry_exhausted": 4,
    "segment_execution_failed": 5,
}


def _segment_map(context: ToolContext) -> dict[int, Segment]:
    result: dict[int, Segment] = {}
    for segment in context.document.segments:
        if segment.seg_id in result:
            raise ValueError("document contains duplicate segment ids")
        result[segment.seg_id] = segment
    return result


def _evidence_ref(context: ToolContext, segment: Segment) -> str:
    level = segment.quality_report.evidence_level if segment.quality_report else "missing"
    return f"quality/{context.document.doc_id}/segment-{segment.seg_id}/{level}-v1"


def _hard_quality_report(report: QualityReport | None) -> bool:
    return report is not None and (
        report.integrity_status == "failed"
        or report.meaning_check_status == "failed"
        or report.action == "fail"
    )


def _classify(segments: list[Segment]) -> dict[str, list[int]]:
    groups = {
        "hard_failure_ids": [],
        "retryable_ids": [],
        "review_ids": [],
        "passed_ids": [],
    }
    for segment in segments:
        report = segment.quality_report
        if _hard_quality_report(report):
            groups["hard_failure_ids"].append(segment.seg_id)
        elif segment.failure_code in _NON_RETRYABLE_FAILURE_CODES:
            groups["review_ids"].append(segment.seg_id)
        elif report is not None and report.action == "retry":
            groups["retryable_ids"].append(segment.seg_id)
        elif report is not None and (
            report.meaning_check_status in {"needs_review", "not_checked"}
            or report.integrity_status == "not_checked"
            or report.evidence_level == "demo"
            or report.action == "review"
        ):
            groups["review_ids"].append(segment.seg_id)
        elif (
            report is not None
            and report.action == "pass"
            and segment.status == "done"
            and bool((segment.rewritten or "").strip())
            and report.meaning_check_status == "passed"
            and report.integrity_status == "passed"
            and report.evidence_level == "provider_review"
        ):
            groups["passed_ids"].append(segment.seg_id)
        elif segment.status == "failed":
            groups["retryable_ids"].append(segment.seg_id)
        else:
            groups["review_ids"].append(segment.seg_id)
    return groups


async def _execute_one(context: ToolContext, segment: Segment) -> _ExecutionOutcome:
    async with context.semaphore:
        mark_rewrite_started(segment)
        try:
            result = await context.segment_executor(
                provider=context.provider,
                document=context.document,
                segment=segment,
                language=context.run.constraints.language,
                strength=context.run.constraints.strength,
                preset=context.run.constraints.preset,
                protected_terms=list(context.run.constraints.protected_terms),
                style_profile=context.run.constraints.style_profile,
                change_density=context.run.constraints.change_density,
                style_sample=None,
                style_prompt_override=context.style_prompt_override,
                before_provider_call=context.before_provider_call,
                candidate_count_override=context.run.constraints.candidate_count,
            )
            mark_rewrite_done(segment, result.rewritten_text)
            return _ExecutionOutcome(segment.seg_id, True)
        except QualityCheckFailed:
            segment.quality_report = QualityReport(
                action="fail",
                evidence_level="local_heuristic",
                meaning_check_status="not_checked",
                integrity_status="not_checked",
                issues=["segment quality hard failure"],
            )
            mark_rewrite_failed(
                segment,
                "segment quality hard failure",
                failure_code="quality_hard_failure",
            )
            return _ExecutionOutcome(segment.seg_id, False, "quality_hard_failure")
        except QualityCheckRetry:
            if _hard_quality_report(segment.quality_report):
                mark_rewrite_failed(
                    segment,
                    "segment quality hard failure",
                    failure_code="quality_hard_failure",
                )
                return _ExecutionOutcome(
                    segment.seg_id, False, "quality_hard_failure"
                )
            if segment.quality_report is None:
                segment.quality_report = QualityReport(
                    action="retry",
                    evidence_level="local_heuristic",
                    meaning_check_status="not_checked",
                    integrity_status="not_checked",
                    issues=["segment quality retry exhausted"],
                )
            mark_rewrite_failed(
                segment,
                "segment quality retry exhausted",
                failure_code="quality_retry_exhausted",
            )
            return _ExecutionOutcome(segment.seg_id, False, "quality_retry_exhausted")
        except ProviderCallStorageFailed:
            mark_rewrite_failed(
                segment,
                "provider gate storage failed",
                failure_code="provider_gate_storage_failed",
            )
            return _ExecutionOutcome(
                segment.seg_id, False, "provider_gate_storage_failed"
            )
        except ProviderCallBudgetExhausted:
            mark_rewrite_failed(
                segment,
                "provider call budget exhausted",
                failure_code="provider_budget_exhausted",
            )
            return _ExecutionOutcome(segment.seg_id, False, "provider_budget_exhausted")
        except ProviderCallCancelled:
            mark_rewrite_failed(
                segment,
                "provider call cancelled",
                failure_code="provider_call_cancelled",
            )
            return _ExecutionOutcome(segment.seg_id, False, "provider_call_cancelled")
        except ProviderCallRejected:
            mark_rewrite_failed(
                segment,
                "provider call rejected",
                failure_code="provider_call_rejected",
            )
            return _ExecutionOutcome(segment.seg_id, False, "provider_call_rejected")
        except asyncio.CancelledError:
            mark_rewrite_failed(segment, "segment rewrite cancelled")
            raise
        except Exception:
            mark_rewrite_failed(
                segment,
                "segment rewrite failed",
                failure_code="segment_execution_failed",
            )
            return _ExecutionOutcome(segment.seg_id, False, "segment_execution_failed")


def _execution_result(
    *,
    context: ToolContext,
    requested_ids: list[int],
    outcomes: list[_ExecutionOutcome],
    retry: bool,
    candidate_count: int,
    before_segments: dict[int, Segment],
) -> ToolResult:
    requested = set(requested_ids)
    canonical_requested_ids = [
        segment_id
        for segment_id in context.run.constraints.authorized_editable_ids
        if segment_id in requested
    ]
    succeeded_ids = {item.segment_id for item in outcomes if item.succeeded}
    failed_ids = {item.segment_id for item in outcomes if not item.succeeded}
    succeeded = [
        segment_id
        for segment_id in canonical_requested_ids
        if segment_id in succeeded_ids
    ]
    failed = [
        segment_id for segment_id in canonical_requested_ids if segment_id in failed_ids
    ]
    errors = [item.error_code for item in outcomes if item.error_code]
    segments_by_id = _segment_map(context)
    requested_segments = [
        segments_by_id[segment_id] for segment_id in canonical_requested_ids
    ]
    evidence_refs = tuple(
        _evidence_ref(context, segment)
        for segment in requested_segments
        if segment.quality_report is not None
    )
    mutations = [
        {
            "entity": "segment",
            "id": segment.seg_id,
            "status": segment.status,
        }
        for segment in requested_segments
    ]

    try:
        context.artifact_store.save(context.document)
    except Exception:
        # This leaves no durable segment mutation. The runtime must treat the
        # stable error below as fatal and transition the owning run to failed.
        current_by_id = _segment_map(context)
        for segment_id, before in before_segments.items():
            current = current_by_id[segment_id]
            for field_name in Segment.model_fields:
                setattr(current, field_name, deepcopy(getattr(before, field_name)))
        return ToolResult(
            status="failed",
            facts={},
            mutations=[],
            error=tool_error(
                "artifact_persistence_failed",
                "document artifact could not be persisted",
                checkpoint_reason="storage_failure",
            ),
        )

    if retry:
        facts = {
            "retried_ids": canonical_requested_ids,
            "retried_count": len(succeeded),
            "failed_count": len(failed),
            **_classify(requested_segments),
        }
    else:
        facts = {
            "generated_ids": canonical_requested_ids,
            "generated_count": len(succeeded),
            "failed_ids": failed,
            "failed_count": len(failed),
            "candidate_count": candidate_count,
        }

    if not failed:
        return ToolResult(
            status="succeeded",
            facts=facts,
            evidence_refs=evidence_refs,
            mutations=mutations,
        )

    code = min(
        errors or ["segment_execution_failed"],
        key=lambda item: _ERROR_PRIORITY.get(item, len(_ERROR_PRIORITY)),
    )
    error_metadata = {
        "provider_gate_storage_failed": (
            "provider call authority could not be persisted",
            False,
            "storage_failure",
        ),
        "quality_hard_failure": (
            "one or more segment rewrites failed a hard quality check",
            False,
            "quality_hard_failure",
        ),
        "quality_retry_exhausted": (
            "one or more segment rewrites exhausted quality retries",
            True,
            "quality_retry_exhausted",
        ),
        "provider_call_rejected": (
            "provider call was rejected",
            False,
            "provider_call_rejected",
        ),
        "provider_budget_exhausted": (
            "provider call budget is exhausted",
            False,
            "provider_budget_exhausted",
        ),
        "provider_call_cancelled": (
            "provider call was cancelled",
            False,
            "run_cancelled",
        ),
        "segment_execution_failed": (
            "one or more segment rewrites failed",
            True,
            "provider_failure",
        ),
    }
    message, retryable, checkpoint_reason = error_metadata.get(
        code,
        ("one or more segment rewrites failed", False, "execution_failure"),
    )
    return ToolResult(
        status="failed" if not succeeded else "partial",
        facts=facts,
        evidence_refs=evidence_refs,
        mutations=mutations,
        error=tool_error(
            code,
            message,
            retryable=retryable,
            checkpoint_reason=checkpoint_reason,
        ),
    )


class GenerateCandidatesTool:
    name = "rewrite.generate_candidates"
    input_model = GenerateCandidatesInput

    async def execute(
        self, arguments: GenerateCandidatesInput, context: ToolContext
    ) -> ToolResult:
        refusal = authorize_scope(arguments.segment_ids, context)
        if refusal is not None:
            return refusal
        if arguments.candidate_count != context.candidate_count:
            return rejected(
                "invalid_arguments", "candidate count does not match server configuration"
            )
        try:
            by_id = _segment_map(context)
        except ValueError:
            return rejected("document_scope_mismatch", "document scope does not match the run")
        before_segments = {
            segment_id: by_id[segment_id].model_copy(deep=True)
            for segment_id in arguments.segment_ids
        }
        outcomes = await asyncio.gather(
            *(_execute_one(context, by_id[segment_id]) for segment_id in arguments.segment_ids)
        )
        return _execution_result(
            context=context,
            requested_ids=arguments.segment_ids,
            outcomes=outcomes,
            retry=False,
            candidate_count=arguments.candidate_count,
            before_segments=before_segments,
        )


class EvaluateQualityTool:
    name = "quality.evaluate"
    input_model = SegmentIdsInput

    async def execute(self, arguments: SegmentIdsInput, context: ToolContext) -> ToolResult:
        refusal = authorize_scope(arguments.segment_ids, context)
        if refusal is not None:
            return refusal
        try:
            by_id = _segment_map(context)
        except ValueError:
            return rejected("document_scope_mismatch", "document scope does not match the run")
        segments = [by_id[segment_id] for segment_id in arguments.segment_ids]
        facts = {
            "evaluated_ids": arguments.segment_ids,
            "evaluated_count": len(arguments.segment_ids),
            **_classify(segments),
        }
        return ToolResult(
            status="succeeded",
            facts=facts,
            evidence_refs=tuple(
                _evidence_ref(context, segment)
                for segment in segments
                if segment.quality_report is not None
            ),
        )


class RetrySegmentsTool:
    name = "rewrite.retry_segments"
    input_model = RetrySegmentsInput

    async def execute(self, arguments: RetrySegmentsInput, context: ToolContext) -> ToolResult:
        refusal = authorize_scope(arguments.segment_ids, context)
        if refusal is not None:
            return refusal
        candidate_count = (
            context.candidate_count
            if arguments.candidate_count is None
            else arguments.candidate_count
        )
        if candidate_count != context.candidate_count:
            return rejected(
                "invalid_arguments", "candidate count does not match server configuration"
            )
        try:
            by_id = _segment_map(context)
        except ValueError:
            return rejected("document_scope_mismatch", "document scope does not match the run")
        segments = [by_id[segment_id] for segment_id in arguments.segment_ids]
        if any(
            _hard_quality_report(segment.quality_report)
            or segment.failure_code in _NON_RETRYABLE_FAILURE_CODES
            or (
                segment.status != "failed"
                and not (
                    segment.quality_report is not None
                    and segment.quality_report.action == "retry"
                )
            )
            for segment in segments
        ):
            return rejected(
                "retry_not_allowed", "retry is limited to failed or retryable segments"
            )

        before_segments = {
            segment.seg_id: segment.model_copy(deep=True) for segment in segments
        }
        outcomes = await asyncio.gather(
            *(_execute_one(context, segment) for segment in segments)
        )
        return _execution_result(
            context=context,
            requested_ids=arguments.segment_ids,
            outcomes=outcomes,
            retry=True,
            candidate_count=candidate_count,
            before_segments=before_segments,
        )


__all__ = [
    "EvaluateQualityTool",
    "GenerateCandidatesTool",
    "RetrySegmentsTool",
]
