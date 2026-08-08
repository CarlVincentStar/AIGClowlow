"""v1.7 local evaluation response models.

Document / segment / sentence level AI-trace risk + naturalness signals used to
power the compare-page evaluation panel and the risk-targeted retry entry point.
These are LOCAL heuristics built on ``humanizer_signals`` and the existing
``quality_report``; they are not a third-party detector result and never claim a
detection pass rate.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.document import EvidenceLevel, MeaningCheckStatus


EvaluationAction = Literal["ok", "review", "retry", "failed", "protected"]


class SentenceRisk(BaseModel):
    index: int
    text: str
    risk_score: float
    reasons: list[str] = Field(default_factory=list)


class SegmentEvaluation(BaseModel):
    seg_id: int
    type: str
    protected: bool
    status: str
    accepted: bool | None = None
    evidence_level: EvidenceLevel | None = None
    meaning_check_status: MeaningCheckStatus
    risk_before: float | None = None
    risk_after: float | None = None
    risk_delta: float | None = None
    changed_ratio: float | None = None
    action: EvaluationAction
    reasons: list[str] = Field(default_factory=list)
    sentence_risks_before: list[SentenceRisk] = Field(default_factory=list)
    sentence_risks_after: list[SentenceRisk] = Field(default_factory=list)


class DocumentEvaluationResponse(BaseModel):
    doc_id: str
    filename: str
    total: int
    evaluated: int
    protected: int
    failed: int
    risk_not_reduced: int
    average_risk_before: float | None = None
    average_risk_after: float | None = None
    average_risk_delta: float | None = None
    evidence_counts: dict[EvidenceLevel, int] = Field(default_factory=dict)
    meaning_review_count: int = 0
    segments: list[SegmentEvaluation]
    disclaimer: str = "本地启发式仅提供表达模式提示，用于辅助人工复核，不构成质量结论。"
