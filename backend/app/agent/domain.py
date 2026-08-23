from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from typing import Annotated, Any, Literal, Self, Union

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from typing_extensions import TypeAliasType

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


def _strip_text(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


Identifier = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=128),
]
ToolName = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=128),
]
GoalText = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=1000),
]
ReasonText = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=500),
]
SummaryText = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=500),
]
PlannerSummary = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=240),
]
ResolutionText = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=128),
]
EvidenceRef = Annotated[
    str,
    BeforeValidator(_strip_text),
    Field(min_length=1, max_length=256),
]
JsonValue = TypeAliasType(
    "JsonValue",
    Union[
        None,
        bool,
        int,
        float,
        str,
        list["JsonValue"],
        tuple["JsonValue", ...],
        dict[str, "JsonValue"],
    ],
)
JsonObject = TypeAliasType("JsonObject", dict[str, JsonValue])


class FrozenJsonObject(dict[str, Any]):
    """A dict-shaped JSON object that rejects all in-place mutations."""

    def __init__(self, values: Mapping[str, Any] | None = None):
        dict.__init__(self, {} if values is None else values)

    @staticmethod
    def _immutable(*_args: Any, **_kwargs: Any) -> None:
        raise TypeError("JSON objects are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable

    def copy(self) -> "FrozenJsonObject":
        return type(self)(self)

    def __deepcopy__(self, memo: dict[int, Any]) -> "FrozenJsonObject":
        copied = type(self)()
        memo[id(self)] = copied
        for key, value in self.items():
            dict.__setitem__(copied, key, deepcopy(value, memo))
        return copied


class FrozenJsonList(list[Any]):
    """A list-shaped JSON array that rejects all in-place mutations."""

    def __init__(self, values: tuple[Any, ...] | list[Any] = ()):
        list.__init__(self, values)

    @staticmethod
    def _immutable(*_args: Any, **_kwargs: Any) -> None:
        raise TypeError("JSON arrays are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    append = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    clear = _immutable
    sort = _immutable
    reverse = _immutable
    __iadd__ = _immutable
    __imul__ = _immutable

    def copy(self) -> "FrozenJsonList":
        return type(self)(self)

    def __deepcopy__(self, memo: dict[int, Any]) -> "FrozenJsonList":
        copied = type(self)()
        memo[id(self)] = copied
        list.extend(copied, [deepcopy(value, memo) for value in self])
        return copied


def _freeze_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("JSON values must contain only finite numbers")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("JSON object keys must be strings")
        return FrozenJsonObject(
            {key: _freeze_json_value(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return FrozenJsonList([_freeze_json_value(item) for item in value])
    raise ValueError("value is not JSON-compatible")


def _freeze_json_object(value: Mapping[str, Any]) -> FrozenJsonObject:
    frozen = _freeze_json_value(value)
    if not isinstance(frozen, FrozenJsonObject):
        raise ValueError("JSON object expected")
    return frozen


class DomainModel(BaseModel):
    model_config = ConfigDict(
        allow_inf_nan=False,
        extra="forbid",
        validate_default=True,
        validate_assignment=True,
        revalidate_instances="always",
    )

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if update is None:
            return super().model_copy(deep=deep)
        values = self.model_dump(mode="python", round_trip=True)
        values.update(update)
        return type(self).model_validate(values)


class FrozenDomainModel(DomainModel):
    model_config = ConfigDict(
        allow_inf_nan=False,
        extra="forbid",
        frozen=True,
        validate_default=True,
        validate_assignment=True,
        revalidate_instances="always",
    )


def _normalize_utc_timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


class RunBudget(FrozenDomainModel):
    max_steps: int = Field(default=40, ge=1, le=40)
    max_planner_calls: int = Field(default=20, ge=1, le=20)
    max_replans: int = Field(default=5, ge=0, le=5)
    max_no_progress: int = Field(default=3, ge=1, le=3)
    max_wall_seconds: int = Field(default=900, ge=10, le=900)
    max_provider_calls: int = Field(default=1, ge=0, le=5000)


class RunUsage(DomainModel):
    steps: int = Field(default=0, ge=0)
    planner_calls: int = Field(default=0, ge=0)
    replans: int = Field(default=0, ge=0)
    provider_calls: int = Field(default=0, ge=0)
    consecutive_no_progress: int = Field(default=0, ge=0)
    elapsed_seconds: float = Field(default=0, ge=0)


class RunConstraints(FrozenDomainModel):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    candidate_count: int = Field(default=1, strict=True, ge=1, le=3)
    preset: RewritePreset = "scientific_paper"
    protected_terms: tuple[str, ...] = Field(default_factory=tuple)
    protected_seg_ids: tuple[int, ...] = Field(default_factory=tuple)
    authorized_editable_ids: tuple[int, ...] = Field(default_factory=tuple)
    style_profile: StyleProfile = "academic_natural"
    change_density: ChangeDensity = "balanced"
    style_sample_configured: bool = False

    @field_validator("protected_terms")
    @classmethod
    def _normalize_terms(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(normalize_protected_terms(list(value)))

    @field_validator("protected_seg_ids", "authorized_editable_ids")
    @classmethod
    def _unique_nonnegative_ids(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(item < 0 for item in value):
            raise ValueError("segment ids must be nonnegative")
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def _scope_is_disjoint(self):
        if set(self.authorized_editable_ids) & set(self.protected_seg_ids):
            raise ValueError("authorized scope cannot include protected segments")
        return self


class PlannerDecision(FrozenDomainModel):
    schema_version: Literal["1"] = "1"
    action: PlannerAction
    tool_name: ToolName | None = None
    arguments: JsonObject = Field(default_factory=FrozenJsonObject)
    reason_summary: PlannerSummary
    expected_observation: PlannerSummary

    @field_validator("arguments")
    @classmethod
    def _freeze_arguments(cls, value: Mapping[str, Any]) -> FrozenJsonObject:
        return _freeze_json_object(value)

    @model_validator(mode="after")
    def _control_shape(self):
        if self.action == "call_tool" and not self.tool_name:
            raise ValueError("call_tool requires tool_name")
        if self.action != "call_tool" and self.tool_name is not None:
            raise ValueError("control actions cannot include tool_name")
        if self.action != "call_tool" and self.arguments:
            raise ValueError("control actions cannot include arguments")
        return self


class ToolError(FrozenDomainModel):
    code: Identifier
    message: ReasonText
    retryable: bool = False
    checkpoint_reason: ReasonText | None = None


class ToolResult(FrozenDomainModel):
    schema_version: Literal["1"] = "1"
    status: ToolResultStatus
    facts: JsonObject = Field(default_factory=FrozenJsonObject)
    evidence_refs: tuple[EvidenceRef, ...] = Field(default_factory=tuple)
    mutations: list[JsonObject] = Field(default_factory=FrozenJsonList)
    error: ToolError | None = None

    @field_validator("facts", "mutations")
    @classmethod
    def _freeze_dynamic_values(cls, value: Any) -> Any:
        return _freeze_json_value(value)

    @model_validator(mode="after")
    def _outcome_error_shape(self):
        if self.status in {"failed", "rejected"} and self.error is None:
            raise ValueError(f"{self.status} tool results require error")
        if self.status == "succeeded" and self.error is not None:
            raise ValueError("succeeded tool results cannot include error")
        return self


class AgentEvent(FrozenDomainModel):
    schema_version: Literal["1"] = "1"
    run_id: Identifier
    sequence: int = Field(ge=1)
    step_id: Identifier
    event_type: Identifier
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    summary: SummaryText
    payload: JsonObject = Field(default_factory=FrozenJsonObject)
    evidence_refs: tuple[EvidenceRef, ...] = Field(default_factory=tuple)
    idempotency_key: Identifier | None = None
    redaction_status: Literal["clean", "redacted"] = "clean"

    @field_validator("payload")
    @classmethod
    def _freeze_payload(cls, value: Mapping[str, Any]) -> FrozenJsonObject:
        return _freeze_json_object(value)

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return _normalize_utc_timestamp(value)


class Checkpoint(FrozenDomainModel):
    checkpoint_id: Identifier
    kind: Identifier
    reason: ReasonText
    allowed_resolutions: tuple[ResolutionText, ...] = Field(min_length=1)
    details: JsonObject = Field(default_factory=FrozenJsonObject)
    resolved_as: ResolutionText | None = None

    @field_validator("details")
    @classmethod
    def _freeze_details(cls, value: Mapping[str, Any]) -> FrozenJsonObject:
        return _freeze_json_object(value)

    @field_validator("allowed_resolutions")
    @classmethod
    def _dedupe_resolutions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def _resolved_as_is_allowed(self):
        if self.resolved_as is not None and self.resolved_as not in self.allowed_resolutions:
            raise ValueError("resolved_as must be one of allowed_resolutions")
        return self


class AgentRunSnapshot(DomainModel):
    schema_version: Literal["1"] = "1"
    run_id: Identifier
    doc_id: Identifier
    goal: GoalText
    status: AgentRunStatus = "queued"
    constraints: RunConstraints
    budget: RunBudget
    usage: RunUsage = Field(default_factory=RunUsage)
    planner: ToolName
    planner_model: ToolName | None = None
    version: int = Field(default=0, ge=0)
    last_sequence: int = Field(default=0, ge=0)
    plan_revision: int = Field(default=0, ge=0)
    current_step_id: Identifier | None = None
    terminal_reason: ReasonText | None = None
    open_checkpoint: Checkpoint | None = None
    pause_requested: bool = False
    cancel_requested: bool = False
    artifact_ref: EvidenceRef | None = None
    lease_owner: Identifier | None = None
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
