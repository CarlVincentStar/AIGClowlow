"""Read-only and scope-proposal tools for documents."""

from __future__ import annotations

from app.agent.domain import ToolResult
from app.services.document_diagnostics import build_document_diagnostics

from .contracts import EmptyInput, SegmentIdsInput, ToolContext, rejected


def _protected_ids(context: ToolContext) -> set[int]:
    frozen = set(context.run.constraints.protected_seg_ids)
    actual = {
        segment.seg_id
        for segment in context.document.segments
        if segment.protected or segment.status == "skipped"
    }
    return frozen | actual


def authorize_scope(segment_ids: list[int], context: ToolContext) -> ToolResult | None:
    requested = set(segment_ids)
    if requested & _protected_ids(context):
        return rejected("protected_scope", "requested scope contains protected segments")
    if not requested.issubset(set(context.run.constraints.authorized_editable_ids)):
        return rejected("unauthorized_scope", "requested scope is outside the frozen scope")
    existing = {segment.seg_id for segment in context.document.segments}
    if not requested.issubset(existing):
        return rejected("document_scope_mismatch", "document scope does not match the run")
    return None


class InspectDocumentTool:
    name = "document.inspect"
    input_model = EmptyInput

    async def execute(self, arguments: EmptyInput, context: ToolContext) -> ToolResult:
        protected = _protected_ids(context)
        existing = {segment.seg_id for segment in context.document.segments}
        editable = [
            segment_id
            for segment_id in context.run.constraints.authorized_editable_ids
            if segment_id in existing and segment_id not in protected
        ]
        protected_ordered = [
            segment.seg_id
            for segment in context.document.segments
            if segment.seg_id in protected
        ]
        heading_ids = [
            segment.seg_id
            for segment in context.document.segments
            if segment.type == "heading"
        ]
        return ToolResult(
            status="succeeded",
            facts={
                "segment_count": len(context.document.segments),
                "editable_count": len(editable),
                "protected_count": len(protected_ordered),
                "editable_ids": editable,
                "protected_seg_ids": protected_ordered,
                "heading_ids": heading_ids,
                "heading_count": len(heading_ids),
                "language": context.run.constraints.language,
                "style_sample_configured": context.run.constraints.style_sample_configured,
            },
        )


class RunDiagnosticsTool:
    name = "diagnostics.run"
    input_model = EmptyInput

    async def execute(self, arguments: EmptyInput, context: ToolContext) -> ToolResult:
        diagnostics = build_document_diagnostics(context.document)
        protected = _protected_ids(context)
        existing = {segment.seg_id for segment in context.document.segments}
        recommended = [
            segment_id
            for segment_id in context.run.constraints.authorized_editable_ids
            if segment_id in existing and segment_id not in protected
        ][:20]
        finding_count = sum(diagnostics.get("risk_counts", {}).values()) + len(
            diagnostics.get("warnings", [])
        )
        evidence_ref = f"diagnostics/{context.document.doc_id}/local-v1"
        return ToolResult(
            status="succeeded",
            facts={
                "recommended_scope": recommended,
                "hard_failure_ids": [],
                "review_ids": [],
                "finding_count": finding_count,
                "evidence_available": True,
            },
            evidence_refs=(evidence_ref,),
        )


class ProposeScopeTool:
    name = "rewrite.propose_scope"
    input_model = SegmentIdsInput

    async def execute(self, arguments: SegmentIdsInput, context: ToolContext) -> ToolResult:
        refusal = authorize_scope(arguments.segment_ids, context)
        if refusal is not None:
            return refusal
        return ToolResult(
            status="succeeded",
            facts={
                "proposed_ids": arguments.segment_ids,
                "proposed_count": len(arguments.segment_ids),
            },
        )


__all__ = [
    "InspectDocumentTool",
    "ProposeScopeTool",
    "RunDiagnosticsTool",
    "authorize_scope",
]
