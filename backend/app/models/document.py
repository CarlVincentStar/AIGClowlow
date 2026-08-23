from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic.json_schema import SkipJsonSchema


SegmentType = Literal["heading", "paragraph", "table_cell", "caption"]
SegmentStatus = Literal["pending", "done", "failed", "skipped"]
SegmentFailureCode = Literal[
    "provider_gate_storage_failed",
    "provider_budget_exhausted",
    "provider_call_cancelled",
    "provider_call_rejected",
    "quality_hard_failure",
    "quality_retry_exhausted",
    "segment_execution_failed",
]
PlaceholderKind = Literal["image", "table", "equation"]
EvidenceLevel = Literal["demo", "local_heuristic", "provider_review", "external_detector"]
MeaningCheckStatus = Literal["not_checked", "needs_review", "passed", "failed"]


class QualityReport(BaseModel):
    action: Literal["pass", "retry", "fail", "review"] = "pass"
    # Every displayed quality signal declares where its evidence came from.
    # Defaults are intentionally conservative; production paths set these
    # explicitly so a source is never inferred from a numeric score.
    evidence_level: EvidenceLevel = "local_heuristic"
    meaning_check_status: MeaningCheckStatus = "needs_review"
    overall_score: float | None = None
    changed_ratio: float = 0.0
    attempts: int = 1
    issues: list[str] = Field(default_factory=list)
    retry_hint: str | None = None
    # v1.5 local humanizer signal + best-of-N candidate evidence (all optional;
    # absent for non-zh runs and single-candidate segments).
    risk_before: float | None = None
    risk_after: float | None = None
    risk_delta: float | None = None
    selected_candidate: int | None = None
    candidate_count: int | None = None
    candidate_scores: list[dict[str, Any]] = Field(default_factory=list)
    # Deterministic hard-gate evidence.  These fields are separate from the
    # writer-facing ``issues`` strings so orchestration never infers integrity
    # state by matching localized text.
    integrity_status: Literal["not_checked", "passed", "failed"] = "not_checked"
    integrity_issues: list[str] = Field(default_factory=list)
    integrity_anchors_before: dict[str, list[str]] = Field(default_factory=dict)
    integrity_anchors_after: dict[str, list[str]] = Field(default_factory=dict)


class Segment(BaseModel):
    seg_id: int
    type: SegmentType
    level: int | None = None
    text: str
    protected: bool = False
    source_ref: str | None = None
    rewritten: str | None = None
    status: SegmentStatus = "pending"
    error: str | None = None
    failure_code: SkipJsonSchema[SegmentFailureCode | None] = Field(
        default=None,
        exclude=True,
    )
    quality_report: QualityReport | None = None
    accepted: bool | None = None


class Placeholder(BaseModel):
    after_seg_id: int
    kind: PlaceholderKind
    ref: str
    rows: int | None = None
    cols: int | None = None
    cell_seg_ids: list[int] = Field(default_factory=list)
    content_type: str | None = None
    data_base64: str | None = None


class Document(BaseModel):
    doc_id: str
    filename: str
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    language: Literal["zh", "en"] = "zh"
    segments: list[Segment] = Field(default_factory=list)
    placeholders: list[Placeholder] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("uploaded_at")
    @classmethod
    def ensure_uploaded_at_is_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("uploaded_at must include timezone information")
        return value.astimezone(timezone.utc)
