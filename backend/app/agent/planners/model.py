from __future__ import annotations

import json
import re
from ipaddress import ip_address
from math import isfinite
from typing import Any

import httpx

from app.config import Settings

from ..domain import PlannerDecision
from ..policy import ALLOWED_TOOLS
from .base import Planner, PlannerContext
from .deterministic import DeterministicPlanner


_CONFIGURATION_ERROR = "invalid model planner configuration"
_REQUEST_ERROR = "planner request failed"
_OUTPUT_ERROR = "invalid structured output"
_MAX_RESPONSE_BYTES = 65_536
_STREAM_CHUNK_SIZE = _MAX_RESPONSE_BYTES + 1
_MAX_DECISION_CHARS = 16_384
_MAX_ID = 2_147_483_647
_MAX_FACT_IDS = 5_000
_MAX_PUBLIC_GOAL_CHARS = 1_000
_MAX_BATCH_SIZE = 20
_MAX_CANDIDATE_COUNT = 3
_MAX_ATTEMPTS = 3
_VALID_STATUSES = frozenset({"succeeded", "partial", "rejected", "failed"})
_CHECKPOINT_RESOLUTIONS = frozenset(
    {
        "keep_original",
        "retry_selected_within_budget",
        "continue_without_failed_segments",
        "end_run_for_manual_review",
        "enter_manual_review",
    }
)
_EVENT_SUMMARIES = {
    "run.created": "Run created.",
    "plan.proposed": "Plan proposed.",
    "policy.approved": "Policy approved the action.",
    "policy.rejected": "Policy rejected the action.",
    "tool.started": "Tool started.",
    "tool.completed": "Tool completed.",
    "tool.failed": "Tool failed.",
    "checkpoint.requested": "Human checkpoint requested.",
    "checkpoint.resolved": "Human checkpoint resolved.",
    "run.pause_requested": "Run pause requested.",
    "run.paused": "Run paused.",
    "run.resumed": "Run resumed.",
    "run.cancel_requested": "Run cancellation requested.",
    "run.cancelled": "Run cancelled.",
    "run.completed": "Run completed.",
    "run.completed_with_errors": "Run completed with errors.",
    "run.failed": "Run failed.",
}
_FACT_ID_FIELDS = {
    "document.inspect": frozenset(
        {"editable_ids", "protected_seg_ids", "heading_ids"}
    ),
    "diagnostics.run": frozenset(
        {"recommended_scope", "hard_failure_ids", "review_ids"}
    ),
    "rewrite.propose_scope": frozenset({"proposed_ids"}),
    "rewrite.generate_candidates": frozenset({"generated_ids", "failed_ids"}),
    "quality.evaluate": frozenset(
        {
            "evaluated_ids",
            "hard_failure_ids",
            "retryable_ids",
            "review_ids",
            "passed_ids",
        }
    ),
    "rewrite.retry_segments": frozenset(
        {
            "retried_ids",
            "hard_failure_ids",
            "retryable_ids",
            "review_ids",
            "passed_ids",
        }
    ),
}
_FACT_COUNT_FIELDS = {
    "document.inspect": frozenset(
        {"segment_count", "editable_count", "protected_count", "heading_count"}
    ),
    "diagnostics.run": frozenset({"finding_count"}),
    "rewrite.propose_scope": frozenset({"proposed_count"}),
    "rewrite.generate_candidates": frozenset(
        {"generated_count", "failed_count", "candidate_count"}
    ),
    "quality.evaluate": frozenset({"evaluated_count"}),
    "rewrite.retry_segments": frozenset({"retried_count", "failed_count"}),
}
_FACT_BOOL_FIELDS = {
    "document.inspect": frozenset({"style_sample_configured"}),
    "diagnostics.run": frozenset({"evidence_available"}),
    "rewrite.propose_scope": frozenset(),
    "rewrite.generate_candidates": frozenset(),
    "quality.evaluate": frozenset(),
    "rewrite.retry_segments": frozenset(),
}
_ROOT_DECISION_KEYS = frozenset(
    {
        "schema_version",
        "action",
        "tool_name",
        "arguments",
        "reason_summary",
        "expected_observation",
    }
)


class PlannerConfigurationError(ValueError):
    """The server-side model planner configuration is invalid."""


class PlannerOutputError(RuntimeError):
    """The remote planner did not return one safe structured decision."""


def _valid_server_text(value: Any, *, max_length: int) -> bool:
    return (
        isinstance(value, str)
        and value == value.strip()
        and 0 < len(value) <= max_length
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


def _valid_bearer_key(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 6 <= len(value) <= 4_096
        and all(33 <= ord(character) <= 126 for character in value)
        and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value) is not None
    )


def _validated_base_url(value: Any) -> str:
    if not _valid_server_text(value, max_length=2_048):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    try:
        parsed = httpx.URL(value)
    except (TypeError, ValueError, httpx.InvalidURL):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR) from None
    if (
        not parsed.host
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    if parsed.scheme == "http":
        is_loopback = parsed.host == "localhost"
        if not is_loopback:
            try:
                is_loopback = ip_address(parsed.host).is_loopback
            except ValueError:
                is_loopback = False
        if not is_loopback:
            raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    elif parsed.scheme != "https":
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    return value.rstrip("/")


def _validated_timeout(value: Any) -> int | float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(float(value))
        or value <= 0
    ):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    return value


def _validated_limit(value: Any, *, upper: int) -> int:
    if type(value) is not int or not 1 <= value <= upper:
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    return value


def _closed_object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _decision_schema(*, candidate_count: int) -> dict[str, Any]:
    segment_ids = {
        "type": "array",
        "items": {"type": "integer"},
    }
    arguments = {
        "anyOf": [
            _closed_object({}),
            _closed_object({"segment_ids": segment_ids}),
            _closed_object(
                {
                    "segment_ids": segment_ids,
                    "candidate_count": {
                        "type": "integer",
                        "enum": [candidate_count],
                    },
                }
            ),
        ]
    }
    return _closed_object(
        {
            "schema_version": {"type": "string", "enum": ["1"]},
            "action": {
                "type": "string",
                "enum": ["call_tool", "request_human", "finish"],
            },
            "tool_name": {
                "anyOf": [
                    {"type": "string", "enum": sorted(ALLOWED_TOOLS)},
                    {"type": "null"},
                ]
            },
            "arguments": arguments,
            "reason_summary": {"type": "string"},
            "expected_observation": {
                "type": "string",
            },
        }
    )


def _maximum_budget(context: PlannerContext) -> dict[str, int]:
    budget = context.run.budget
    return {
        "steps": budget.max_steps,
        "planner_calls": budget.max_planner_calls,
        "replans": budget.max_replans,
        "provider_calls": budget.max_provider_calls,
        "no_progress": budget.max_no_progress,
        "wall_seconds": budget.max_wall_seconds,
    }


def _remaining_budget(context: PlannerContext) -> dict[str, int | float]:
    maximum = _maximum_budget(context)
    usage = context.run.usage
    remaining: dict[str, int | float] = {
        "steps": max(0, maximum["steps"] - usage.steps),
        "planner_calls": max(0, maximum["planner_calls"] - usage.planner_calls),
        "replans": max(0, maximum["replans"] - usage.replans),
        "provider_calls": max(
            0, maximum["provider_calls"] - usage.provider_calls
        ),
        "no_progress": max(
            0, maximum["no_progress"] - usage.consecutive_no_progress
        ),
        "wall_seconds": max(
            0, maximum["wall_seconds"] - usage.elapsed_seconds
        ),
    }
    wall = remaining["wall_seconds"]
    if isinstance(wall, float) and wall.is_integer():
        remaining["wall_seconds"] = int(wall)
    return remaining


def _system_contract(
    context: PlannerContext,
    *,
    candidate_count: int,
    batch_size: int,
    max_attempts: int,
    schema: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "1",
        "role": "bounded_agent_runtime_planner",
        "allowed_tools": sorted(ALLOWED_TOOLS),
        "immutable_rules": [
            "Run constraints and budgets are server-owned and immutable.",
            "Use only the listed tools or the request_human and finish control actions.",
            "Never request, configure, or reveal provider credentials.",
            "Never accept, reject, edit, or export on the user's behalf.",
            "Never claim an external detector effect.",
        ],
        "limits": {
            "maximum": _maximum_budget(context),
            "remaining": _remaining_budget(context),
            "candidate_count": candidate_count,
            "batch_size": batch_size,
            "max_attempts_per_segment": max_attempts,
        },
        "decision_schema": schema,
    }


def _bounded_ids(value: Any) -> list[int] | None:
    if not isinstance(value, (list, tuple)) or len(value) > _MAX_FACT_IDS:
        return None
    if any(type(item) is not int or not 0 <= item <= _MAX_ID for item in value):
        return None
    if len(set(value)) != len(value):
        return None
    return list(value)


def _project_facts(facts: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(facts, dict):
        return {}
    projected: dict[str, dict[str, Any]] = {}
    for tool_name in sorted(ALLOWED_TOOLS):
        fact = facts.get(tool_name)
        if not isinstance(fact, dict):
            continue
        public: dict[str, Any] = {}
        for field in _FACT_ID_FIELDS[tool_name]:
            ids = _bounded_ids(fact.get(field))
            if ids is not None:
                public[field] = ids
        for field in _FACT_COUNT_FIELDS[tool_name]:
            value = fact.get(field)
            if type(value) is int and 0 <= value <= _MAX_FACT_IDS:
                public[field] = value
        for field in _FACT_BOOL_FIELDS[tool_name]:
            value = fact.get(field)
            if type(value) is bool:
                public[field] = value
        status = fact.get("status")
        if isinstance(status, str) and status in _VALID_STATUSES:
            public["status"] = status
        if tool_name == "document.inspect" and fact.get("language") in {"zh", "en"}:
            public["language"] = fact["language"]
        projected[tool_name] = public
    return projected


def _project_checkpoint_resolution(
    context: PlannerContext,
) -> dict[str, Any] | None:
    facts = context.facts
    if not isinstance(facts, dict):
        return None
    value = facts.get("checkpoint.resolved")
    if not isinstance(value, dict):
        return None
    resolution = value.get("resolution")
    scope_ids = _bounded_ids(value.get("scope_ids"))
    retryable_ids = _bounded_ids(value.get("retryable_ids"))
    if (
        resolution not in _CHECKPOINT_RESOLUTIONS
        or value.get("scope_unchanged") is not True
        or scope_ids is None
        or retryable_ids is None
    ):
        return None
    authorized = set(context.run.constraints.authorized_editable_ids)
    protected = set(context.run.constraints.protected_seg_ids)
    scope = set(scope_ids)
    retryable = set(retryable_ids)
    if (
        not scope.issubset(authorized)
        or scope & protected
        or not retryable.issubset(scope)
        or (resolution == "retry_selected_within_budget" and not retryable)
    ):
        return None
    return {
        "resolution": resolution,
        "scope_ids": scope_ids,
        "retryable_ids": retryable_ids,
        "scope_unchanged": True,
    }


_AUTHORIZATION_BEARER = re.compile(
    r"(?i)\bauthorization\s*[:=]\s*bearer\s+[^\s,;]+"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[^\s,;]+")
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|authorization|token|secret|password)\s*[:=]\s*[^\s,;]+"
)


def _redacted_goal(goal: str, credential: str) -> str:
    value = goal.replace(credential, "[REDACTED]")
    value = _AUTHORIZATION_BEARER.sub("authorization=[REDACTED]", value)
    value = _BEARER.sub("Bearer [REDACTED]", value)
    value = _CREDENTIAL_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}=[REDACTED]", value
    )
    return value[:_MAX_PUBLIC_GOAL_CHARS]


def _public_constraints(context: PlannerContext) -> dict[str, Any]:
    constraints = context.run.constraints
    return {
        "language": constraints.language,
        "strength": constraints.strength,
        "candidate_count": constraints.candidate_count,
        "preset": constraints.preset,
        "protected_term_count": len(constraints.protected_terms),
        "protected_seg_ids": list(constraints.protected_seg_ids),
        "authorized_editable_ids": list(constraints.authorized_editable_ids),
        "style_profile": constraints.style_profile,
        "change_density": constraints.change_density,
        "style_sample_configured": constraints.style_sample_configured,
    }


def _public_context(context: PlannerContext, credential: str) -> dict[str, Any]:
    events = []
    for event in context.recent_events:
        summary = _EVENT_SUMMARIES.get(event.event_type)
        if summary is not None:
            events.append(
                {
                    "sequence": event.sequence,
                    "event_type": event.event_type,
                    "summary": summary,
                }
            )
    public: dict[str, Any] = {
        "schema_version": "1",
        "run": {
            "status": context.run.status,
            "plan_revision": context.run.plan_revision,
            "goal": _redacted_goal(context.run.goal, credential),
            "constraints": _public_constraints(context),
            "budget": context.run.budget.model_dump(mode="json"),
            "usage": context.run.usage.model_dump(mode="json"),
        },
        "remaining_budget": _remaining_budget(context),
        "facts": _project_facts(context.facts),
        "recent_event_summaries": events,
    }
    checkpoint_resolution = _project_checkpoint_resolution(context)
    if checkpoint_resolution is not None:
        public["checkpoint_resolution"] = checkpoint_resolution
    if context.validation_error is not None:
        public["validation_error"] = (
            "Previous planner output failed structured validation."
        )
    return public


def _json_content(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite JSON constant")


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _validate_transport_decision(
    decoded: Any, *, candidate_count: int, batch_size: int
) -> dict[str, Any]:
    if not isinstance(decoded, dict) or set(decoded) != _ROOT_DECISION_KEYS:
        raise ValueError("exact decision object required")
    tool_name = decoded["tool_name"]
    if tool_name is not None and tool_name not in ALLOWED_TOOLS:
        raise ValueError("tool is outside the transport allowlist")
    arguments = decoded["arguments"]
    if not isinstance(arguments, dict):
        raise ValueError("arguments object required")
    keys = set(arguments)
    if keys not in (
        set(),
        {"segment_ids"},
        {"segment_ids", "candidate_count"},
    ):
        raise ValueError("closed arguments object required")
    if "segment_ids" in arguments:
        ids = arguments["segment_ids"]
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= batch_size
            or any(type(item) is not int or not 0 <= item <= _MAX_ID for item in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("bounded unique segment IDs required")
    if "candidate_count" in arguments:
        if (
            type(arguments["candidate_count"]) is not int
            or arguments["candidate_count"] != candidate_count
        ):
            raise ValueError("frozen candidate count required")
    return decoded


def _parse_decision(
    payload: bytes, *, candidate_count: int, batch_size: int
) -> PlannerDecision:
    try:
        envelope = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_constant,
        )
        if not isinstance(envelope, dict):
            raise ValueError("response object required")
        choices = envelope.get("choices")
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("one choice required")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise ValueError("choice object required")
        message = choice.get("message")
        if not isinstance(message, dict):
            raise ValueError("message object required")
        content = message.get("content")
        if (
            not isinstance(content, str)
            or not content
            or len(content) > _MAX_DECISION_CHARS
            or "```" in content
        ):
            raise ValueError("bounded plain JSON content required")
        decoded = json.loads(
            content,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_constant,
        )
        validated = _validate_transport_decision(
            decoded,
            candidate_count=candidate_count,
            batch_size=batch_size,
        )
        return PlannerDecision.model_validate(validated)
    except Exception:
        raise PlannerOutputError(_OUTPUT_ERROR) from None


async def _read_bounded_response(response: httpx.Response) -> bytes:
    content_encodings = response.headers.get_list("content-encoding")
    if content_encodings and (
        len(content_encodings) != 1
        or content_encodings[0].strip().casefold() != "identity"
    ):
        raise PlannerOutputError(_OUTPUT_ERROR)
    content_lengths = response.headers.get_list("content-length")
    if content_lengths:
        if len(content_lengths) != 1:
            raise PlannerOutputError(_OUTPUT_ERROR)
        declared = content_lengths[0]
        if not declared.isascii() or not declared.isdecimal():
            raise PlannerOutputError(_OUTPUT_ERROR)
        if int(declared) > _MAX_RESPONSE_BYTES:
            raise PlannerOutputError(_OUTPUT_ERROR)
    if response.is_stream_consumed:
        payload = response.content
        if len(payload) > _MAX_RESPONSE_BYTES:
            raise PlannerOutputError(_OUTPUT_ERROR)
        return payload
    payload = bytearray()
    async for chunk in response.aiter_raw(chunk_size=_STREAM_CHUNK_SIZE):
        if len(payload) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise PlannerOutputError(_OUTPUT_ERROR)
        payload.extend(chunk)
    return bytes(payload)


class _BorrowedTransport(httpx.AsyncBaseTransport):
    """Let short-lived clients borrow without closing planner-owned transport."""

    def __init__(self, transport: httpx.AsyncBaseTransport):
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        return None


class ModelPlanner:
    """OpenAI-compatible adapter for one bounded structured planner decision."""

    name = "model"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: int | float = 60,
        candidate_count: int = 1,
        batch_size: int = _MAX_BATCH_SIZE,
        max_attempts: int = _MAX_ATTEMPTS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base_url = _validated_base_url(base_url)
        if not _valid_bearer_key(api_key) or not _valid_server_text(
            model, max_length=256
        ):
            raise PlannerConfigurationError(_CONFIGURATION_ERROR)
        if transport is not None and not isinstance(transport, httpx.AsyncBaseTransport):
            raise PlannerConfigurationError(_CONFIGURATION_ERROR)
        self._api_key = api_key
        self.model = model
        self.timeout = _validated_timeout(timeout)
        # Kept only to reject invalid legacy construction. Request schemas and
        # response validation always use the repository-owned run snapshot.
        self._legacy_candidate_count = _validated_limit(
            candidate_count, upper=_MAX_CANDIDATE_COUNT
        )
        self.batch_size = _validated_limit(batch_size, upper=_MAX_BATCH_SIZE)
        self.max_attempts = _validated_limit(max_attempts, upper=_MAX_ATTEMPTS)
        self._transport = transport
        self._closed = False

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        if self._closed:
            raise PlannerOutputError(_REQUEST_ERROR)
        try:
            candidate_count = context.run.constraints.candidate_count
            schema = _decision_schema(candidate_count=candidate_count)
            body = {
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": _json_content(
                            _system_contract(
                                context,
                                candidate_count=candidate_count,
                                batch_size=self.batch_size,
                                max_attempts=self.max_attempts,
                                schema=schema,
                            )
                        ),
                    },
                    {
                        "role": "user",
                        "content": _json_content(
                            _public_context(context, self._api_key)
                        ),
                    },
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "planner_decision",
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
            serialized = _json_content(body)
            if self._api_key in serialized:
                raise PlannerOutputError(_REQUEST_ERROR)
            request_content = serialized.encode("utf-8")
            client_transport = (
                _BorrowedTransport(self._transport)
                if self._transport is not None
                else None
            )
            async with httpx.AsyncClient(
                timeout=self.timeout,
                transport=client_transport,
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Accept-Encoding": "identity",
                        "Content-Type": "application/json",
                    },
                    content=request_content,
                ) as response:
                    response.raise_for_status()
                    payload = await _read_bounded_response(response)
            return _parse_decision(
                payload,
                candidate_count=candidate_count,
                batch_size=self.batch_size,
            )
        except PlannerOutputError:
            raise
        except Exception:
            raise PlannerOutputError(_REQUEST_ERROR) from None

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._transport is None:
            return
        try:
            await self._transport.aclose()
        except Exception:
            raise PlannerOutputError(_REQUEST_ERROR) from None


def get_planner(settings: Settings) -> Planner:
    if settings.agent_planner == "deterministic":
        return DeterministicPlanner()
    if settings.agent_planner == "model":
        return ModelPlanner(
            base_url=settings.agent_planner_base_url,
            api_key=settings.agent_planner_api_key,
            model=settings.agent_planner_model,
            timeout=settings.rewrite_timeout,
            candidate_count=1,
            batch_size=_MAX_BATCH_SIZE,
            max_attempts=_MAX_ATTEMPTS,
        )
    raise PlannerConfigurationError("unsupported agent planner")


__all__ = [
    "ModelPlanner",
    "PlannerConfigurationError",
    "PlannerOutputError",
    "get_planner",
]
