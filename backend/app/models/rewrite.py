"""v1.3 rewrite contract models.

Shared request payloads for the preset + protected-term controls, the bulk
review actions, and batch retry. The normalization helper is the single source
of truth for how protected terms are cleaned (trim, collapse whitespace,
deduplicate, cap count/length) so the router, strategy, and audit all agree.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.style_controls import normalize_style_sample


RewritePreset = Literal[
    "scientific_paper",
    "thesis_chapter",
    "literature_review",
    "general_academic",
]


# v1.7 expression-style controls. ``style_profile`` selects a register; ``custom``
# additionally consumes an optional ``style_sample`` (a coarse fingerprint of it,
# never the raw text). ``change_density`` tunes how aggressively句式/节奏 may move.
StyleProfile = Literal[
    "academic_natural",
    "academic_concise",
    "supervisor_revision",
    "journal_polish",
    "custom",
]

ChangeDensity = Literal["conservative", "balanced", "assertive"]


def normalize_protected_terms(terms: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in terms:
        # A single raw item may itself contain several terms joined by common
        # separators (newline / English+Chinese comma / semicolon / 顿号), so a
        # user who pastes "DID模型、全要素生产率、政策冲击" gets three terms, not one.
        for piece in re.split(r"[\n,，;；、]+", raw or ""):
            term = " ".join(piece.strip().split())
            if not term:
                continue
            if len(term) > 80:
                raise ValueError("Each protected term must be 80 characters or fewer.")
            if term not in seen:
                seen.add(term)
                normalized.append(term)
    if len(normalized) > 50:
        raise ValueError("At most 50 protected terms are allowed.")
    return normalized


class RewriteOptionsPayload(BaseModel):
    preset: RewritePreset = "scientific_paper"
    protected_terms: list[str] = Field(default_factory=list)
    style_profile: StyleProfile = "academic_natural"
    change_density: ChangeDensity = "balanced"
    style_sample: str | None = Field(default=None, max_length=1500)

    @field_validator("protected_terms")
    @classmethod
    def _normalize_terms(cls, value: list[str]) -> list[str]:
        return normalize_protected_terms(value)

    @field_validator("style_sample", mode="before")
    @classmethod
    def _normalize_sample(cls, value: str | None) -> str | None:
        # Normalize (strip, empty -> None, cap at 1500) BEFORE the length
        # constraint so an over-long paste is truncated rather than rejected.
        return normalize_style_sample(value)


class RetryControlsPayload(BaseModel):
    """Retry-only controls where each field is optional.

    ``None`` means "the caller omitted this control" — the router then reuses the
    document's last rewrite meta. An explicit value (including an empty term list)
    is an override. This is why retry cannot reuse ``RewriteOptionsPayload``,
    whose ``preset`` defaults to ``scientific_paper`` and can't be told apart from
    an explicit choice.
    """

    preset: RewritePreset | None = None
    protected_terms: list[str] | None = None
    style_profile: StyleProfile | None = None
    change_density: ChangeDensity | None = None
    style_sample: str | None = Field(default=None, max_length=1500)

    @field_validator("protected_terms")
    @classmethod
    def _normalize_retry_terms(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_protected_terms(value)

    @field_validator("style_sample", mode="before")
    @classmethod
    def _normalize_retry_sample(cls, value: str | None) -> str | None:
        return normalize_style_sample(value)


class BulkSegmentActionRequest(BaseModel):
    action: Literal["accept", "reject"]
    seg_ids: list[int] = Field(min_length=1, max_length=500)


class BulkSegmentActionResponse(BaseModel):
    updated: int
    skipped: list[dict]
    segments: list[dict]


class BatchRetryRequest(RetryControlsPayload):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    seg_ids: list[int] = Field(min_length=1, max_length=500)
