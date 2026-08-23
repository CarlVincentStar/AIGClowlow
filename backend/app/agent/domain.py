from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.rewrite import (
    ChangeDensity,
    RewritePreset,
    StyleProfile,
    normalize_protected_terms,
)


AgentRunStatus = Literal[
    "queued",
    "planning",
    "executing",
    "awaiting_human",
    "paused",
    "completed",
    "completed_with_errors",
    "cancelled",
    "failed",
]
PlannerAction = Literal["call_tool", "request_human", "finish"]
ToolResultStatus = Literal["succeeded", "partial", "rejected", "failed"]


def _normalize_utc_timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


class RunBudget(BaseModel):
    max_steps: int = Field(default=40, ge=1, le=40)
    max_planner_calls: int = Field(default=20, ge=1, le=20)
    max_replans: int = Field(default=5, ge=0, le=5)
    max_no_progress: int = Field(default=3, ge=1, le=3)
    max_wall_seconds: int = Field(default=900, ge=10, le=900)
    max_provider_calls: int = Field(default=1, ge=0, le=5000)


class RunUsage(BaseModel):
    steps: int = Field(default=0, ge=0)
    planner_calls: int = Field(default=0, ge=0)
    replans: int = Field(default=0, ge=0)
    provider_calls: int = Field(default=0, ge=0)
    consecutive_no_progress: int = Field(default=0, ge=0)
    elapsed_seconds: float = Field(default=0, ge=0)


class RunConstraints(BaseModel):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    preset: RewritePreset = "scientific_paper"
    protected_terms: list[str] = Field(default_factory=list)
    protected_seg_ids: list[int] = Field(default_factory=list)
    authorized_editable_ids: list[int] = Field(default_factory=list)
    style_profile: StyleProfile = "academic_natural"
    change_density: ChangeDensity = "balanced"
    style_sample_configured: bool = False

    @field_validator("protected_terms")
    @classmethod
    def _normalize_terms(cls, value: list[str]) -> list[str]:
        return normalize_protected_terms(value)

    @field_validator("protected_seg_ids", "authorized_editable_ids")
    @classmethod
    def _unique_nonnegative_ids(cls, value: list[int]) -> list[int]:
        if any(item < 0 for item in value):
            raise ValueError("segment ids must be nonnegative")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _scope_is_disjoint(self):
        if set(self.authorized_editable_ids) & set(self.protected_seg_ids):
            raise ValueError("authorized scope cannot include protected segments")
        return self


class PlannerDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = "1"
    action: PlannerAction
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason_summary: str = Field(min_length=1, max_length=240)
    expected_observation: str = Field(min_length=1, max_length=240)

    @model_validator(mode="after")
    def _control_shape(self):
        if self.action == "call_tool" and not self.tool_name:
            raise ValueError("call_tool requires tool_name")
        if self.action != "call_tool" and self.tool_name is not None:
            raise ValueError("control actions cannot include tool_name")
        if self.action != "call_tool" and self.arguments:
            raise ValueError("control actions cannot include arguments")
        return self


class ToolError(BaseModel):
    code: str
    message: str
    retryable: bool = False
    checkpoint_reason: str | None = None


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = "1"
    status: ToolResultStatus
    facts: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    mutations: list[dict[str, Any]] = Field(default_factory=list)
    error: ToolError | None = None

    @model_validator(mode="after")
    def _outcome_error_shape(self):
        if self.status in {"failed", "rejected"} and self.error is None:
            raise ValueError(f"{self.status} tool results require error")
        if self.status == "succeeded" and self.error is not None:
            raise ValueError("succeeded tool results cannot include error")
        return self


class AgentEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = "1"
    run_id: str
    sequence: int = Field(ge=1)
    step_id: str
    event_type: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    summary: str = Field(max_length=500)
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    idempotency_key: str | None = None
    redaction_status: Literal["clean", "redacted"] = "clean"

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return _normalize_utc_timestamp(value)


class Checkpoint(BaseModel):
    checkpoint_id: str
    kind: str
    reason: str
    allowed_resolutions: list[str] = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)
    resolved_as: str | None = None

    @field_validator("allowed_resolutions")
    @classmethod
    def _dedupe_resolutions(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _resolved_as_is_allowed(self):
        if self.resolved_as is not None and self.resolved_as not in self.allowed_resolutions:
            raise ValueError("resolved_as must be one of allowed_resolutions")
        return self


class AgentRunSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = "1"
    run_id: str
    doc_id: str
    goal: str = Field(min_length=1, max_length=1000)
    status: AgentRunStatus = "queued"
    constraints: RunConstraints
    budget: RunBudget
    usage: RunUsage = Field(default_factory=RunUsage)
    planner: str
    planner_model: str | None = None
    version: int = Field(default=0, ge=0)
    last_sequence: int = Field(default=0, ge=0)
    plan_revision: int = Field(default=0, ge=0)
    current_step_id: str | None = None
    terminal_reason: str | None = None
    open_checkpoint: Checkpoint | None = None
    pause_requested: bool = False
    cancel_requested: bool = False
    artifact_ref: str | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    heartbeat_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator(
        "lease_expires_at", "heartbeat_at", "created_at", "updated_at"
    )
    @classmethod
    def _normalize_timestamps(cls, value: datetime | None) -> datetime | None:
        return _normalize_utc_timestamp(value)
