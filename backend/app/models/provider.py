from typing import Any

from pydantic import BaseModel, Field


class RewriteResult(BaseModel):
    rewritten_text: str
    raw: dict[str, Any] = Field(default_factory=dict)
    tokens_used: int | None = None
    provider: str


class DetectResult(BaseModel):
    score: float | None = None
    raw: dict[str, Any] = Field(default_factory=dict)
    provider: str
