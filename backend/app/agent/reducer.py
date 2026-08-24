from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Any

from pydantic import ValidationError

from .domain import AgentEvent, AgentRunSnapshot, Checkpoint


class InvalidTransition(Exception):
    """Raised when an event cannot be applied to a run snapshot."""


ALLOWED_FROM: dict[str, set[str]] = {
    "run.created": {"queued"},
    "plan.proposed": {"planning"},
    "policy.approved": {"planning"},
    "policy.rejected": {"planning"},
    "tool.started": {"executing"},
    "tool.completed": {"executing"},
    "tool.failed": {"executing"},
    "checkpoint.requested": {"planning", "executing"},
    "checkpoint.resolved": {"awaiting_human"},
    "run.pause_requested": {"planning", "executing", "awaiting_human"},
    "run.paused": {"planning", "executing", "awaiting_human"},
    "run.resumed": {"paused"},
    "run.cancel_requested": {"queued", "planning", "executing", "awaiting_human", "paused"},
    "run.cancelled": {"queued", "planning", "executing", "awaiting_human", "paused"},
    "run.completed": {"planning", "awaiting_human"},
    "run.completed_with_errors": {"planning", "awaiting_human"},
    "run.failed": {"queued", "planning", "executing", "awaiting_human", "paused"},
}

_TERMINAL = {"completed", "completed_with_errors", "cancelled", "failed"}


def _invalid() -> InvalidTransition:
    # Keep transition errors bounded and independent of caller-controlled values.
    return InvalidTransition("event cannot be applied to snapshot")


def _fact(payload: Mapping[str, Any], key: str) -> Any:
    if key in payload:
        return payload[key]
    facts = payload.get("facts")
    if isinstance(facts, Mapping):
        return facts.get(key)
    return None


def _nonnegative_int(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    return None


def _planner_call_count(payload: Mapping[str, Any], *, default: int = 0) -> int:
    value = _fact(payload, "planner_calls")
    # One ordinary proposal consumes one call; a repaired proposal or an
    # invalid-output checkpoint may account for exactly two calls.  Larger
    # caller-controlled increments fail closed to the event-specific default.
    return value if type(value) is int and value in {1, 2} else default


def _elapsed_seconds(payload: Mapping[str, Any]) -> float | None:
    value = _fact(payload, "elapsed_seconds")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not isfinite(numeric) or numeric < 0:
        return None
    return numeric


def _safe_reason(event: AgentEvent) -> str:
    reason = _fact(event.payload, "reason")
    if isinstance(reason, str):
        reason = reason.strip()
        if 1 <= len(reason) <= 500:
            return reason
    return event.summary


def _build_checkpoint(payload: Mapping[str, Any]) -> Checkpoint:
    required = ("checkpoint_id", "kind", "reason", "allowed_resolutions")
    if any(key not in payload for key in required):
        raise _invalid()
    details = payload.get("details", {})
    if not isinstance(details, Mapping):
        raise _invalid()
    try:
        return Checkpoint(
            checkpoint_id=payload["checkpoint_id"],
            kind=payload["kind"],
            reason=payload["reason"],
            allowed_resolutions=payload["allowed_resolutions"],
            details=details,
        )
    except (TypeError, ValueError, ValidationError):
        raise _invalid() from None


def reduce_event(snapshot: AgentRunSnapshot, event: AgentEvent) -> AgentRunSnapshot:
    """Apply one validated event, returning a new snapshot without side effects."""
    result = snapshot.model_copy(deep=True)
    event_type = event.event_type
    if event_type not in ALLOWED_FROM:
        raise _invalid()
    if snapshot.status in _TERMINAL:
        raise _invalid()
    if event.run_id != snapshot.run_id:
        raise _invalid()
    if event.sequence != snapshot.last_sequence + 1:
        raise _invalid()
    if snapshot.status not in ALLOWED_FROM[event_type]:
        raise _invalid()

    result.last_sequence = event.sequence
    result.version += 1
    result.updated_at = event.created_at
    result.current_step_id = event.step_id
    payload = event.payload
    elapsed = _elapsed_seconds(payload)
    if elapsed is not None:
        result.usage.elapsed_seconds = max(
            result.usage.elapsed_seconds, elapsed
        )

    if event_type == "run.created":
        result.status = "planning"
    elif event_type == "plan.proposed":
        result.status = "planning"
        result.usage.planner_calls += _planner_call_count(payload, default=1)
        result.plan_revision += 1
    elif event_type == "policy.approved":
        result.status = "executing"
    elif event_type == "policy.rejected":
        result.status = "planning"
        result.usage.replans += 1
    elif event_type == "tool.started":
        result.status = "executing"
    elif event_type in {"tool.completed", "tool.failed"}:
        result.status = "planning"
        result.usage.steps += 1
        provider_calls = _nonnegative_int(_fact(payload, "provider_calls"))
        if provider_calls is not None:
            result.usage.provider_calls += provider_calls
        if _fact(payload, "progress") is True:
            result.usage.consecutive_no_progress = 0
        else:
            result.usage.consecutive_no_progress += 1
    elif event_type == "checkpoint.requested":
        result.usage.planner_calls += _planner_call_count(payload)
        result.open_checkpoint = _build_checkpoint(payload)
        result.status = "awaiting_human"
    elif event_type == "checkpoint.resolved":
        checkpoint = result.open_checkpoint
        checkpoint_id = _fact(payload, "checkpoint_id")
        resolution = _fact(payload, "resolution")
        if checkpoint is None or checkpoint_id != checkpoint.checkpoint_id:
            raise _invalid()
        if (
            not isinstance(resolution, str)
            or resolution not in checkpoint.allowed_resolutions
        ):
            raise _invalid()
        if resolution == "end_run_for_manual_review" or (
            checkpoint.kind == "final_review" and resolution == "enter_manual_review"
        ):
            has_errors = _fact(payload, "has_errors")
            if type(has_errors) is not bool:
                raise _invalid()
            result.status = "completed_with_errors" if has_errors else "completed"
            result.terminal_reason = _safe_reason(event)
            result.pause_requested = False
            result.cancel_requested = False
        else:
            result.status = "planning"
        result.open_checkpoint = None
    elif event_type == "run.pause_requested":
        result.pause_requested = True
    elif event_type == "run.paused":
        result.status = "paused"
        result.usage.planner_calls += _planner_call_count(payload)
        result.pause_requested = False
        reason = _safe_reason(event)
        if reason == "service_restart":
            result.terminal_reason = reason
    elif event_type == "run.resumed":
        result.status = "awaiting_human" if result.open_checkpoint is not None else "planning"
        result.pause_requested = False
    elif event_type == "run.cancel_requested":
        result.cancel_requested = True
    elif event_type == "run.cancelled":
        result.status = "cancelled"
        result.usage.planner_calls += _planner_call_count(payload)
        result.open_checkpoint = None
        result.pause_requested = False
        result.cancel_requested = False
        result.terminal_reason = _safe_reason(event)
    elif event_type in {"run.completed", "run.completed_with_errors", "run.failed"}:
        result.status = event_type.removeprefix("run.")
        if event_type == "run.failed":
            provider_calls = _nonnegative_int(_fact(payload, "provider_calls"))
            planner_calls = _nonnegative_int(_fact(payload, "planner_calls"))
            if provider_calls is not None:
                result.usage.provider_calls += provider_calls
            if planner_calls is not None:
                result.usage.planner_calls += planner_calls
        result.open_checkpoint = None
        result.pause_requested = False
        result.cancel_requested = False
        result.terminal_reason = _safe_reason(event)

    return result
