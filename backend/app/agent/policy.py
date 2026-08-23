from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any

from .domain import AgentRunSnapshot, PlannerDecision


ALLOWED_TOOLS = frozenset(
    {
        "document.inspect",
        "diagnostics.run",
        "rewrite.propose_scope",
        "rewrite.generate_candidates",
        "quality.evaluate",
        "rewrite.retry_segments",
    }
)
_SEGMENT_TOOLS = frozenset(
    {
        "rewrite.propose_scope",
        "rewrite.generate_candidates",
        "quality.evaluate",
        "rewrite.retry_segments",
    }
)
_CANDIDATE_TOOLS = frozenset({"rewrite.generate_candidates", "rewrite.retry_segments"})
_TERMINAL_STATES = frozenset(
    {"completed", "completed_with_errors", "cancelled", "failed"}
)
_MAX_BATCH_SIZE = 20
_MAX_CANDIDATE_COUNT = 3


@dataclass(frozen=True)
class PolicyResult:
    """Stable policy outcome; cost is this plan's first candidate round only."""

    allowed: bool
    code: str
    message: str
    provider_call_cost: int = 0


@dataclass(frozen=True)
class PolicyContext:
    open_checkpoint: bool = False
    duplicate_idempotency_key: bool = False
    elapsed_seconds: int | float = 0

    def __post_init__(self) -> None:
        if type(self.open_checkpoint) is not bool:
            raise ValueError("open_checkpoint must be a boolean")
        if type(self.duplicate_idempotency_key) is not bool:
            raise ValueError("duplicate_idempotency_key must be a boolean")
        if isinstance(self.elapsed_seconds, bool) or not isinstance(
            self.elapsed_seconds, (int, float)
        ):
            raise ValueError("elapsed_seconds must be a finite nonnegative number")
        try:
            finite = isfinite(float(self.elapsed_seconds))
        except (OverflowError, ValueError):
            finite = False
        if not finite or self.elapsed_seconds < 0:
            raise ValueError("elapsed_seconds must be a finite nonnegative number")


def _result(code: str, *, allowed: bool = False, cost: int = 0) -> PolicyResult:
    messages = {
        "allowed": "action is allowed",
        "open_checkpoint": "run has an open checkpoint",
        "duplicate_idempotency_key": "idempotency key was already used",
        "terminal_run": "run is terminal",
        "run_paused": "run is paused",
        "pause_requested": "run pause was requested",
        "cancel_requested": "run cancellation was requested",
        "step_budget_exhausted": "step budget is exhausted",
        "planner_budget_exhausted": "planner budget is exhausted",
        "replan_budget_exhausted": "replan budget is exhausted",
        "provider_budget_exhausted": "provider budget is exhausted",
        "wall_time_exhausted": "wall time budget is exhausted",
        "no_progress_limit": "no-progress limit is exhausted",
        "unknown_tool": "tool is not allowed",
        "invalid_arguments": "arguments are invalid",
        "protected_scope": "requested scope contains protected segments",
        "unauthorized_scope": "requested scope is outside the frozen scope",
        "batch_limit_exceeded": "requested batch exceeds the limit",
    }
    return PolicyResult(allowed, code, messages[code], cost)


def _requested_segment_ids(decision: PlannerDecision) -> tuple[int, ...] | None:
    """Return validated IDs, with no coercion and no caller-controlled errors."""
    try:
        raw = decision.arguments.get("segment_ids", None)
    except Exception:
        return None
    if not isinstance(raw, list) or not raw:
        return None
    if any(type(value) is not int or value < 0 for value in raw):
        return None
    if len(set(raw)) != len(raw):
        return None
    return tuple(raw)


def _candidate_count(
    decision: PlannerDecision, *, required: bool, default: int
) -> int | None:
    try:
        present = "candidate_count" in decision.arguments
        value = decision.arguments.get("candidate_count")
    except Exception:
        return None
    if not present:
        return default if not required else None
    if type(value) is not int or not 1 <= value <= _MAX_CANDIDATE_COUNT:
        return None
    return value


def provider_call_allowed(
    run: AgentRunSnapshot, reserved_calls: int = 0
) -> bool:
    """Pure single-provider-call budget decision.

    This only evaluates the repository-owned snapshot and reservation count;
    it does not reserve anything or execute a provider. Task 7/8 must perform
    an atomic gate immediately before every provider rewrite (including
    candidates, tenacity retries, and concurrent work), then re-check cancel.
    ``provider_call_cost`` is the planned first-round candidate cost, not a
    reservation for later retry attempts.
    """
    if type(reserved_calls) is not int or reserved_calls < 0:
        return False
    if (
        run.status != "executing"
        or run.open_checkpoint is not None
        or run.cancel_requested
        or run.pause_requested
    ):
        return False
    return run.usage.provider_calls + reserved_calls + 1 <= run.budget.max_provider_calls


def can_start_provider_call(run: AgentRunSnapshot, reserved_calls: int = 0) -> bool:
    """Public spelling for callers that gate one provider attempt."""
    return provider_call_allowed(run, reserved_calls)


class AgentPolicy:
    """Pure, fail-closed authority and budget checks for one planner decision."""

    def __init__(self, candidate_count: int = 1, batch_size: int = _MAX_BATCH_SIZE):
        if type(candidate_count) is not int or not 1 <= candidate_count <= _MAX_CANDIDATE_COUNT:
            raise ValueError("candidate_count must be between one and three")
        if type(batch_size) is not int or not 1 <= batch_size <= _MAX_BATCH_SIZE:
            raise ValueError("batch_size must be between one and twenty")
        # Compatibility-only constructor validation. Policy authority comes
        # from the immutable run snapshot passed to ``evaluate``.
        self._legacy_candidate_count = candidate_count
        self._batch_size = batch_size

    def evaluate(
        self,
        run: AgentRunSnapshot,
        decision: PlannerDecision,
        context: PolicyContext,
    ) -> PolicyResult:
        # Context is validated at construction. Everything below is a bounded
        # read of validated models and deliberately has no external dependencies.
        if context.open_checkpoint or run.open_checkpoint is not None:
            return _result("open_checkpoint")
        if context.duplicate_idempotency_key:
            return _result("duplicate_idempotency_key")
        if run.status in _TERMINAL_STATES:
            return _result("terminal_run")
        if run.status == "paused":
            return _result("run_paused")
        if run.pause_requested:
            return _result("pause_requested")
        if run.cancel_requested:
            return _result("cancel_requested")

        usage = run.usage
        budget = run.budget
        if usage.steps >= budget.max_steps:
            return _result("step_budget_exhausted")
        # A proposal produced at the exact planner-call boundary may still be
        # executed; a later proposal cannot make the value exceed the bound.
        if usage.planner_calls > budget.max_planner_calls:
            return _result("planner_budget_exhausted")
        # A zero replan budget still permits the initial plan; once a positive
        # budget has been consumed, the next turn must stop at the boundary.
        if usage.replans > budget.max_replans or (
            usage.replans == budget.max_replans and usage.replans > 0
        ):
            return _result("replan_budget_exhausted")
        if context.elapsed_seconds >= budget.max_wall_seconds or usage.elapsed_seconds >= budget.max_wall_seconds:
            return _result("wall_time_exhausted")
        if usage.consecutive_no_progress >= budget.max_no_progress:
            return _result("no_progress_limit")

        if decision.action != "call_tool":
            return _result("allowed", allowed=True)

        tool_name = decision.tool_name
        if tool_name not in ALLOWED_TOOLS:
            return _result("unknown_tool")

        try:
            arguments = decision.arguments
            argument_keys = set(arguments.keys())
        except Exception:
            return _result("invalid_arguments")
        allowed_keys = {"segment_ids"} if tool_name in _SEGMENT_TOOLS else set()
        if tool_name in _CANDIDATE_TOOLS:
            allowed_keys.add("candidate_count")
        if not argument_keys.issubset(allowed_keys):
            return _result("invalid_arguments")

        cost = 0
        ids: tuple[int, ...] | None = None
        count: int | None = None
        if tool_name in _SEGMENT_TOOLS:
            # Parse every tool-specific argument before consulting scope. This
            # keeps malformed authority-bearing requests at invalid_arguments.
            ids = _requested_segment_ids(decision)
            if ids is None:
                return _result("invalid_arguments")
            if tool_name in _CANDIDATE_TOOLS:
                frozen_candidate_count = run.constraints.candidate_count
                count = _candidate_count(
                    decision,
                    required=tool_name == "rewrite.generate_candidates",
                    default=frozen_candidate_count,
                )
                if count is None or count != frozen_candidate_count:
                    return _result("invalid_arguments")
            requested = set(ids)
            protected = set(run.constraints.protected_seg_ids)
            # The protected check intentionally precedes frozen-scope checking.
            if requested & protected:
                return _result("protected_scope")
            authorized = set(run.constraints.authorized_editable_ids)
            if not requested.issubset(authorized):
                return _result("unauthorized_scope")
            if len(ids) > self._batch_size:
                return _result("batch_limit_exceeded")

            if tool_name in _CANDIDATE_TOOLS and count is not None:
                cost = len(ids) * count

        if usage.provider_calls + cost > budget.max_provider_calls:
            return _result("provider_budget_exhausted")
        return _result("allowed", allowed=True, cost=cost)


__all__ = [
    "ALLOWED_TOOLS",
    "AgentPolicy",
    "PolicyContext",
    "PolicyResult",
    "can_start_provider_call",
    "provider_call_allowed",
]
