"""Response models for pre-run document diagnostics (P2-1).

These give ``GET /api/documents/{doc_id}/diagnostics`` a real OpenAPI schema so
the TypeScript ``DocumentDiagnostics`` contract is anchored to the backend shape
rather than silently drifting. Fields mirror ``build_document_diagnostics``.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SegmentDiagnostic(BaseModel):
    seg_id: int
    type: str
    protected: bool
    section_kind: str
    risk_tags: list[str] = Field(default_factory=list)
    preview: str


class DocumentDiagnosticsResponse(BaseModel):
    doc_id: str
    filename: str
    segment_count: int
    protected_count: int
    editable_count: int
    section_counts: dict[str, int] = Field(default_factory=dict)
    risk_counts: dict[str, int] = Field(default_factory=dict)
    recommended_strength: str
    recommended_preset: str
    warnings: list[str] = Field(default_factory=list)
    segments: list[SegmentDiagnostic] = Field(default_factory=list)
