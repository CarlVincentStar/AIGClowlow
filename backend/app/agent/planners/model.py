from __future__ import annotations

import json
from math import isfinite
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings

from ..domain import PlannerDecision
from ..policy import ALLOWED_TOOLS
from ..redaction import redact_event_payload
from .base import Planner, PlannerContext
from .deterministic import DeterministicPlanner


_CONFIGURATION_ERROR = "invalid model planner configuration"
_REQUEST_ERROR = "planner request failed"
_OUTPUT_ERROR = "invalid structured output"
_MAX_RESPONSE_BYTES = 65_536
_MAX_DECISION_CHARS = 16_384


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


def _validated_base_url(value: Any) -> str:
    if not _valid_server_text(value, max_length=2_048):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR)
    try:
        parsed = httpx.URL(value)
    except (TypeError, ValueError, httpx.InvalidURL):
        raise PlannerConfigurationError(_CONFIGURATION_ERROR) from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.host
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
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


def _scrub_credential(value: Any, credential: str) -> Any:
    if isinstance(value, str):
        return value.replace(credential, "[REDACTED]")
    if isinstance(value, dict):
        scrubbed: dict[Any, Any] = {}
        for key, item in value.items():
            output_key = _scrub_credential(key, credential)
            if output_key in scrubbed:
                suffix = 2
                while f"{output_key}~{suffix}" in scrubbed:
                    suffix += 1
                output_key = f"{output_key}~{suffix}"
            scrubbed[output_key] = _scrub_credential(item, credential)
        return scrubbed
    if isinstance(value, (list, tuple)):
        return [_scrub_credential(item, credential) for item in value]
    return value


def _decision_schema() -> dict[str, Any]:
    return PlannerDecision.model_json_schema()


def _system_contract() -> dict[str, Any]:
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
        "decision_schema": _decision_schema(),
    }


def _public_context(context: PlannerContext, credential: str) -> dict[str, Any]:
    redacted_facts, _status = redact_event_payload(context.facts)
    events = [
        {
            "sequence": event.sequence,
            "event_type": event.event_type,
            "summary": event.summary,
            "evidence_refs": list(event.evidence_refs),
            "redaction_status": event.redaction_status,
        }
        for event in context.recent_events
    ]
    public: dict[str, Any] = {
        "schema_version": "1",
        "run": {
            "status": context.run.status,
            "plan_revision": context.run.plan_revision,
            "constraints": context.run.constraints.model_dump(mode="json"),
            "budget": context.run.budget.model_dump(mode="json"),
            "usage": context.run.usage.model_dump(mode="json"),
        },
        "facts": redacted_facts,
        "recent_event_summaries": events,
    }
    if context.validation_error is not None:
        public["validation_error"] = context.validation_error
    return _scrub_credential(public, credential)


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


def _parse_decision(response: httpx.Response) -> PlannerDecision:
    try:
        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        envelope = json.loads(
            response.content,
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
        if not isinstance(decoded, dict):
            raise ValueError("decision object required")
        return PlannerDecision.model_validate(decoded)
    except (
        UnicodeError,
        ValueError,
        TypeError,
        RecursionError,
        json.JSONDecodeError,
        ValidationError,
    ):
        raise PlannerOutputError(_OUTPUT_ERROR) from None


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
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base_url = _validated_base_url(base_url)
        if not _valid_server_text(api_key, max_length=4_096) or not _valid_server_text(
            model, max_length=256
        ):
            raise PlannerConfigurationError(_CONFIGURATION_ERROR)
        self._api_key = api_key
        self.model = model
        self.timeout = _validated_timeout(timeout)
        self._transport = transport

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        schema = _decision_schema()
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _json_content(_system_contract())},
                {
                    "role": "user",
                    "content": _json_content(_public_context(context, self._api_key)),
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
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=body,
                )
                response.raise_for_status()
                return _parse_decision(response)
        except PlannerOutputError:
            raise
        except httpx.HTTPError:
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
        )
    raise PlannerConfigurationError("unsupported agent planner")


__all__ = [
    "ModelPlanner",
    "PlannerConfigurationError",
    "PlannerOutputError",
    "get_planner",
]
