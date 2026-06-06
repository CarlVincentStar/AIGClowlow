from typing import Any, Literal

from pydantic import BaseModel, Field


SegmentType = Literal["heading", "paragraph", "table_cell", "caption"]
SegmentStatus = Literal["pending", "done", "failed", "skipped"]
PlaceholderKind = Literal["image", "table", "equation"]


class Segment(BaseModel):
    seg_id: int
    type: SegmentType
    level: int | None = None
    text: str
    protected: bool = False
    rewritten: str | None = None
    status: SegmentStatus = "pending"
    error: str | None = None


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
    language: Literal["zh", "en"] = "zh"
    segments: list[Segment] = Field(default_factory=list)
    placeholders: list[Placeholder] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
