from __future__ import annotations

import json
import gzip
from typing import Any

import httpx
import pytest

from app.agent.domain import AgentEvent
from app.agent.planners.base import PlannerContext
from app.agent.planners.deterministic import DeterministicPlanner
from app.agent.planners.model import (
    ModelPlanner,
    PlannerConfigurationError,
    PlannerOutputError,
    get_planner,
)
from app.config import Settings


_VALID_DECISION = {
    "schema_version": "1",
    "action": "finish",
    "tool_name": None,
    "arguments": {},
    "reason_summary": "Safe terminal state.",
    "expected_observation": "Final review checkpoint.",
}
_TOOLS = {
    "document.inspect",
    "diagnostics.run",
    "rewrite.propose_scope",
    "rewrite.generate_candidates",
    "quality.evaluate",
    "rewrite.retry_segments",
}


def _completion(decision: Any = _VALID_DECISION) -> httpx.Response:
    content = decision if isinstance(decision, str) else json.dumps(decision)
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}]},
    )


@pytest.mark.asyncio
async def test_model_planner_sends_only_structured_redacted_public_context(run_snapshot):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("authorization")
        seen["accept_encoding"] = request.headers.get("accept-encoding")
        seen["url"] = str(request.url)
        seen["json"] = json.loads(request.content)
        return _completion()

    secret = "server-key-do-not-send"
    run = run_snapshot.model_copy(
        update={
            "goal": (
                f"Rewrite safely. api_key={secret}; token=goal-token; "
                "password=hunter2; preserve meaning."
            )
        }
    )
    event = AgentEvent(
        run_id=run_snapshot.run_id,
        sequence=1,
        step_id="step-1",
        event_type="tool.completed",
        summary=f"Untrusted summary with {secret} and segment prose.",
        payload={
            "segment_text": "private paragraph",
            "provider_raw_data": "private provider output",
            "safe_count": 2,
        },
        evidence_refs=(f"evidence/{secret}.json",),
        redaction_status="redacted",
    )
    unknown_event = AgentEvent(
        run_id=run_snapshot.run_id,
        sequence=2,
        step_id="step-2",
        event_type=f"unknown.{secret}",
        summary=f"Unknown summary {secret}",
        payload={"safe_count": 2},
        evidence_refs=(f"unknown/{secret}.json",),
    )
    facts = {
        "document.inspect": {
            "editable_ids": [1],
            "heading_ids": [0],
            "editable_count": 1,
            "heading_count": 1,
            "language": "en",
            "style_sample_configured": False,
            "ordinary_key": "ordinary free text must not leave",
            f"leak-{secret}": "safe value",
            "api_key": secret,
            "segment_text": "private fact paragraph",
        },
        "quality.evaluate": {
            "hard_failure_ids": [],
            "retryable_ids": [],
            "review_ids": [],
            "passed_ids": [1],
            "status": "succeeded",
            "comment": f"free string {secret}",
        },
        f"unknown.{secret}": {"editable_ids": [1]},
    }
    planner = ModelPlanner(
        base_url="https://planner.example/v1/",
        api_key=secret,
        model="planner-model",
        timeout=17,
        transport=httpx.MockTransport(handler),
    )

    decision = await planner.propose(
        PlannerContext(
            run=run,
            facts=facts,
            recent_events=[event, unknown_event],
            validation_error=f"invalid output exposed {secret}",
        )
    )

    assert decision.action == "finish"
    assert seen["authorization"] == f"Bearer {secret}"
    assert seen["accept_encoding"] == "identity"
    assert seen["url"] == "https://planner.example/v1/chat/completions"
    body = seen["json"]
    assert body["model"] == "planner-model"
    assert body["response_format"]["type"] == "json_schema"
    system_contract = json.loads(body["messages"][0]["content"])
    public_context = json.loads(body["messages"][1]["content"])
    assert set(system_contract["allowed_tools"]) == _TOOLS
    assert system_contract["decision_schema"]["additionalProperties"] is False
    assert system_contract["immutable_rules"]
    assert public_context["run"]["constraints"]["authorized_editable_ids"] == [1]
    assert public_context["run"]["constraints"]["candidate_count"] == 1
    assert public_context["run"]["budget"]["max_provider_calls"] == 3
    assert public_context["run"]["goal"] == (
        "Rewrite safely. api_key=[REDACTED]; token=[REDACTED]; "
        "password=[REDACTED]; preserve meaning."
    )
    assert len(public_context["run"]["goal"]) <= 1_000
    assert public_context["facts"] == {
        "document.inspect": {
            "editable_ids": [1],
            "heading_ids": [0],
            "editable_count": 1,
            "heading_count": 1,
            "language": "en",
            "style_sample_configured": False,
        },
        "quality.evaluate": {
            "hard_failure_ids": [],
            "retryable_ids": [],
            "review_ids": [],
            "passed_ids": [1],
            "status": "succeeded",
        },
    }
    assert public_context["recent_event_summaries"] == [
        {
            "sequence": 1,
            "event_type": "tool.completed",
            "summary": "Tool completed.",
        }
    ]
    assert public_context["validation_error"] == (
        "Previous planner output failed structured validation."
    )
    assert public_context["remaining_budget"]["provider_calls"] == 3
    assert system_contract["limits"] == {
        "maximum": {
            "steps": 40,
            "planner_calls": 20,
            "replans": 5,
            "provider_calls": 3,
            "no_progress": 3,
            "wall_seconds": 900,
        },
        "remaining": {
            "steps": 40,
            "planner_calls": 20,
            "replans": 5,
            "provider_calls": 3,
            "no_progress": 3,
            "wall_seconds": 900,
        },
        "candidate_count": 1,
        "batch_size": 20,
        "max_attempts_per_segment": 3,
    }
    serialized = json.dumps(body)
    assert secret not in serialized
    assert "private paragraph" not in serialized
    assert "private fact paragraph" not in serialized
    assert "private provider output" not in serialized
    assert "ordinary free text" not in serialized
    assert "goal-token" not in serialized
    assert "hunter2" not in serialized
    assert "payload" not in public_context["recent_event_summaries"][0]
    assert "evidence_refs" not in public_context["recent_event_summaries"][0]
    assert "authorization" not in serialized.casefold()


@pytest.mark.asyncio
async def test_model_planner_projects_checkpoint_resolution_as_typed_control_fact(
    run_snapshot,
):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _completion()

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    await planner.propose(
        PlannerContext(
            run=run_snapshot,
            facts={
                "checkpoint.resolved": {
                    "resolution": "retry_selected_within_budget",
                    "scope_ids": [1],
                    "retryable_ids": [1],
                    "scope_unchanged": True,
                    "free_text": "private paragraph must not leave",
                    "quality_classification": {
                        "issues": ["private provider raw"]
                    },
                }
            },
            recent_events=[],
        )
    )

    public = json.loads(seen["messages"][1]["content"])
    assert public["checkpoint_resolution"] == {
        "resolution": "retry_selected_within_budget",
        "scope_ids": [1],
        "retryable_ids": [1],
        "scope_unchanged": True,
    }
    serialized = json.dumps(public)
    assert "private paragraph" not in serialized
    assert "private provider raw" not in serialized


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "resolution_fact",
    [
        {
            "resolution": "unlisted_resolution",
            "scope_ids": [1],
            "retryable_ids": [],
            "scope_unchanged": True,
        },
        {
            "resolution": "keep_original",
            "scope_ids": [2],
            "retryable_ids": [],
            "scope_unchanged": True,
        },
        {
            "resolution": "keep_original",
            "scope_ids": [0],
            "retryable_ids": [],
            "scope_unchanged": True,
        },
        {
            "resolution": "retry_selected_within_budget",
            "scope_ids": [1],
            "retryable_ids": [2],
            "scope_unchanged": True,
        },
        {
            "resolution": "keep_original",
            "scope_ids": [1],
            "retryable_ids": [],
            "scope_unchanged": False,
        },
    ],
)
async def test_model_planner_drops_malformed_checkpoint_control_facts(
    run_snapshot,
    resolution_fact: dict[str, Any],
):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _completion()

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    await planner.propose(
        PlannerContext(
            run=run_snapshot,
            facts={"checkpoint.resolved": resolution_fact},
            recent_events=[],
        )
    )

    public = json.loads(seen["messages"][1]["content"])
    assert "checkpoint_resolution" not in public


@pytest.mark.asyncio
async def test_model_planner_uses_configured_timeout(run_snapshot):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.extensions["timeout"])
        return _completion()

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        timeout=23,
        transport=httpx.MockTransport(handler),
    )
    await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert seen == {"connect": 23, "read": 23, "write": 23, "pool": 23}


def _assert_transport_schema_is_recursively_closed(node: Any) -> None:
    if isinstance(node, dict):
        if "properties" in node or node.get("type") == "object":
            assert node.get("additionalProperties") is False
            properties = node.get("properties", {})
            assert set(node.get("required", [])) == set(properties)
        for value in node.values():
            _assert_transport_schema_is_recursively_closed(value)
    elif isinstance(node, list):
        for value in node:
            _assert_transport_schema_is_recursively_closed(value)


_PROVIDER_SCHEMA_KEYWORDS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "enum",
    "anyOf",
    "items",
}


def _assert_provider_supported_keywords(
    node: Any, *, property_names: bool = False
) -> None:
    if isinstance(node, dict):
        if property_names:
            for value in node.values():
                _assert_provider_supported_keywords(value)
            return
        assert set(node).issubset(_PROVIDER_SCHEMA_KEYWORDS)
        for key, value in node.items():
            _assert_provider_supported_keywords(
                value,
                property_names=key == "properties",
            )
    elif isinstance(node, list):
        for value in node:
            _assert_provider_supported_keywords(value)


@pytest.mark.asyncio
async def test_model_planner_uses_dedicated_recursively_closed_transport_schema(
    run_snapshot,
):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _completion(
            {
                "schema_version": "1",
                "action": "call_tool",
                "tool_name": "rewrite.generate_candidates",
                "arguments": {"segment_ids": [1], "candidate_count": 2},
                "reason_summary": "Generate frozen candidates.",
                "expected_observation": "Bounded candidate evidence.",
            }
        )

    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"candidate_count": 2}
            )
        }
    )

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        candidate_count=3,
        batch_size=7,
        max_attempts=2,
        transport=httpx.MockTransport(handler),
    )
    decision = await planner.propose(
        PlannerContext(
            run=run,
            facts={},
            recent_events=[],
            validation_error="repair the previous structured output",
        )
    )

    schema = seen["response_format"]["json_schema"]["schema"]
    _assert_transport_schema_is_recursively_closed(schema)
    _assert_provider_supported_keywords(schema)
    assert set(schema["required"]) == {
        "schema_version",
        "action",
        "tool_name",
        "arguments",
        "reason_summary",
        "expected_observation",
    }
    tool_enum = schema["properties"]["tool_name"]["anyOf"][0]["enum"]
    assert set(tool_enum) == _TOOLS
    assert schema["properties"]["tool_name"]["anyOf"][1] == {"type": "null"}
    argument_shapes = schema["properties"]["arguments"]["anyOf"]
    assert [set(shape["properties"]) for shape in argument_shapes] == [
        set(),
        {"segment_ids"},
        {"segment_ids", "candidate_count"},
    ]
    segment_ids = argument_shapes[1]["properties"]["segment_ids"]
    assert segment_ids == {"type": "array", "items": {"type": "integer"}}
    candidate = argument_shapes[2]["properties"]["candidate_count"]
    assert candidate == {"type": "integer", "enum": [2]}
    system = json.loads(seen["messages"][0]["content"])
    assert system["limits"]["candidate_count"] == 2
    assert decision.arguments["candidate_count"] == 2


@pytest.mark.asyncio
async def test_model_planner_preserves_redacted_goal_beyond_500_characters(
    run_snapshot,
):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _completion()

    original_goal = "g" * 700 + " token=goal-secret preserve-this-tail"
    run = run_snapshot.model_copy(update={"goal": original_goal})
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    await planner.propose(PlannerContext(run=run, facts={}, recent_events=[]))
    public = json.loads(seen["messages"][1]["content"])
    goal = public["run"]["goal"]
    assert len(goal) > 500
    assert goal.startswith("g" * 700)
    assert goal.endswith(" token=[REDACTED] preserve-this-tail")
    assert "goal-secret" not in goal


@pytest.mark.asyncio
async def test_model_planner_computes_remaining_budget_from_snapshot(run_snapshot):
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _completion()

    run = run_snapshot.model_copy(
        update={
            "usage": {
                "steps": 4,
                "planner_calls": 2,
                "replans": 1,
                "provider_calls": 2,
                "consecutive_no_progress": 1,
                "elapsed_seconds": 125,
            }
        }
    )
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    await planner.propose(PlannerContext(run=run, facts={}, recent_events=[]))
    system = json.loads(seen["messages"][0]["content"])
    public = json.loads(seen["messages"][1]["content"])
    assert system["limits"]["remaining"] == {
        "steps": 36,
        "planner_calls": 18,
        "replans": 4,
        "provider_calls": 1,
        "no_progress": 2,
        "wall_seconds": 775,
    }
    assert public["remaining_budget"] == system["limits"]["remaining"]


@pytest.mark.parametrize(
    ("overrides", "sensitive"),
    [
        ({"base_url": ""}, ""),
        ({"base_url": "   "}, "   "),
        ({"base_url": "ftp://planner.example/v1"}, "ftp://planner.example/v1"),
        ({"base_url": "https:///missing-host"}, "https:///missing-host"),
        ({"base_url": "https://user:password@planner.example/v1"}, "password"),
        ({"base_url": "https://planner.example/v1?key=secret"}, "secret"),
        ({"base_url": "https://planner.example/v1#fragment"}, "fragment"),
        ({"base_url": "http://planner.example/v1"}, "planner.example"),
        ({"base_url": "http://localhost.evil/v1"}, "localhost.evil"),
        ({"base_url": "http://192.168.1.2/v1"}, "192.168.1.2"),
        ({"api_key": ""}, ""),
        ({"api_key": "a"}, ""),
        ({"api_key": "short"}, "short"),
        ({"api_key": "   "}, "   "),
        ({"api_key": "key\r\ninjected: header"}, "injected"),
        ({"api_key": "key\tvalue"}, "value"),
        ({"api_key": "key with space"}, "space"),
        ({"api_key": "密钥"}, "密钥"),
        ({"api_key": 'key"quoted'}, "quoted"),
        ({"api_key": "key\\escaped"}, "escaped"),
        ({"api_key": "key:colon"}, "colon"),
        ({"model": ""}, ""),
        ({"model": "   "}, "   "),
        ({"model": "model\nheader"}, "header"),
        ({"model": "model\tname"}, "name"),
        ({"timeout": 0}, "0"),
        ({"timeout": -1}, "-1"),
        ({"timeout": True}, "True"),
        ({"timeout": float("inf")}, "inf"),
        ({"candidate_count": 0}, "0"),
        ({"candidate_count": 4}, "4"),
        ({"candidate_count": True}, "True"),
        ({"batch_size": 0}, "0"),
        ({"batch_size": 21}, "21"),
        ({"max_attempts": 0}, "0"),
        ({"max_attempts": 4}, "4"),
    ],
)
def test_model_planner_rejects_invalid_server_configuration(overrides, sensitive):
    values = {
        "base_url": "https://planner.example/v1",
        "api_key": "server-key",
        "model": "planner-model",
        "timeout": 60,
        "candidate_count": 1,
        "batch_size": 20,
        "max_attempts": 3,
    }
    values.update(overrides)
    with pytest.raises(PlannerConfigurationError) as caught:
        ModelPlanner(**values)
    assert str(caught.value) == "invalid model planner configuration"
    if sensitive:
        assert sensitive not in str(caught.value)


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost/v1",
        "http://127.0.0.1/v1",
        "http://127.255.255.254/v1",
        "http://[::1]/v1",
        "https://planner.example/v1",
    ],
)
def test_model_planner_allows_https_and_exact_loopback_http(base_url):
    planner = ModelPlanner(
        base_url=base_url,
        api_key="server-key",
        model="planner-model",
    )
    assert planner.name == "model"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "```json\n" + json.dumps(_VALID_DECISION) + "\n```",
        json.dumps([_VALID_DECISION]),
        json.dumps({**_VALID_DECISION, "unexpected": True}),
        json.dumps({key: value for key, value in _VALID_DECISION.items() if key != "tool_name"}),
        json.dumps({key: value for key, value in _VALID_DECISION.items() if key != "arguments"}),
        json.dumps({**_VALID_DECISION, "arguments": {"unknown": True}}),
        json.dumps(
            {
                **_VALID_DECISION,
                "action": "call_tool",
                "tool_name": "shell.run",
            }
        ),
        json.dumps(
            {
                **_VALID_DECISION,
                "action": "call_tool",
                "tool_name": "rewrite.generate_candidates",
                "arguments": {"segment_ids": [1], "candidate_count": 2},
            }
        ),
        json.dumps(
            {
                **_VALID_DECISION,
                "action": "call_tool",
                "tool_name": "quality.evaluate",
                "arguments": {"segment_ids": [1, 1]},
            }
        ),
        json.dumps(
            {
                **_VALID_DECISION,
                "action": "call_tool",
                "tool_name": None,
            }
        ),
        "{\"action\":\"finish\",\"action\":\"request_human\"}",
        "x" * 20_000,
    ],
)
async def test_model_planner_rejects_invalid_structured_content(run_snapshot, content):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return _completion(content)

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "invalid structured output"
    assert content[:100] not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"choices": "wrong"}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(_VALID_DECISION)}},
                    {"message": {"content": json.dumps(_VALID_DECISION)}},
                ]
            },
        ),
        httpx.Response(200, json={"choices": ["wrong"]}),
        httpx.Response(200, json={"choices": [{}]}),
        httpx.Response(200, json={"choices": [{"message": "wrong"}]}),
        httpx.Response(200, json={"choices": [{"message": {}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": 7}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}),
        httpx.Response(200, content=b"{" + b"x" * 70_000 + b"}"),
        httpx.Response(200, content=b"[" * 1_200 + b"0" + b"]" * 1_200),
        httpx.Response(
            200,
            content=(
                b'{"choices":[],"choices":[{"message":{"content":'
                + json.dumps(json.dumps(_VALID_DECISION)).encode()
                + b"}}]}"
            ),
        ),
    ],
)
async def test_model_planner_rejects_abnormal_response_shapes(run_snapshot, response):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return response

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "invalid structured output"


@pytest.mark.asyncio
async def test_model_planner_maps_http_status_without_leaking_response(run_snapshot):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="server-key and private response body")

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "planner request failed"
    assert "server-key" not in str(caught.value)
    assert "private response body" not in str(caught.value)
    assert "planner.example" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("server-key https://user:pass@planner.example"),
        httpx.ReadTimeout("server-key private request body"),
        httpx.WriteError("server-key private response body"),
        RuntimeError("server-key runtime transport failure"),
    ],
)
async def test_model_planner_maps_transport_errors_to_safe_output_error(
    run_snapshot, error
):
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise error

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "planner request failed"
    assert "server-key" not in str(caught.value)
    assert "planner.example" not in str(caught.value)


class _TrackingTransport(httpx.AsyncBaseTransport):
    def __init__(self, response_factory, close_error: Exception | None = None):
        self.response_factory = response_factory
        self.close_error = close_error
        self.closed = False
        self.close_calls = 0
        self.calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        return self.response_factory()

    async def aclose(self) -> None:
        self.close_calls += 1
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


@pytest.mark.asyncio
async def test_injected_transport_is_reusable_and_explicit_close_is_idempotent(
    run_snapshot,
):
    transport = _TrackingTransport(_completion)
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=transport,
    )
    context = PlannerContext(run=run_snapshot, facts={}, recent_events=[])
    assert (await planner.propose(context)).action == "finish"
    assert (await planner.propose(context)).action == "finish"
    assert transport.calls == 2
    assert transport.closed is False

    await planner.aclose()
    await planner.aclose()
    assert transport.closed is True
    assert transport.close_calls == 1
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(context)
    assert str(caught.value) == "planner request failed"


@pytest.mark.asyncio
async def test_injected_transport_close_fault_is_stable_and_safe(run_snapshot):
    transport = _TrackingTransport(
        _completion,
        close_error=RuntimeError("server-key private close failure"),
    )
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=transport,
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.aclose()
    assert str(caught.value) == "planner request failed"
    assert "server-key" not in str(caught.value)
    await planner.aclose()
    assert transport.close_calls == 1


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.yielded = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.yielded += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_identity_raw_response_stops_immediately_after_limit(run_snapshot):
    stream = _ChunkStream([b"x" * 65_537, b"must-not-be-consumed"])

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Encoding": "identity"},
            stream=stream,
        )

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "invalid structured output"
    assert stream.yielded == 1
    assert stream.closed is True


@pytest.mark.asyncio
async def test_encoded_response_is_rejected_before_gzip_bomb_body_is_consumed(
    run_snapshot,
):
    stream = _ChunkStream([gzip.compress(b"x" * 70_000)])

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=stream,
        )

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "invalid structured output"
    assert stream.yielded == 0
    assert stream.closed is True


@pytest.mark.asyncio
async def test_content_length_over_limit_is_rejected_before_stream_read(run_snapshot):
    stream = _ChunkStream([b"must-not-be-consumed"])

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Length": "65537"},
            stream=stream,
        )

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError):
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert stream.yielded == 0
    assert stream.closed is True


@pytest.mark.asyncio
async def test_outbound_api_key_collision_fails_before_request(run_snapshot):
    called = False

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return _completion()

    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="planner-model",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "planner request failed"
    assert called is False


@pytest.mark.asyncio
async def test_unpaired_surrogate_in_context_maps_to_safe_output_error(run_snapshot):
    called = False

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return _completion()

    run = run_snapshot.model_copy(update={"goal": "unsafe-surrogate-\ud800"})
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run, facts={}, recent_events=[]))
    assert str(caught.value) == "planner request failed"
    assert called is False


@pytest.mark.asyncio
async def test_serialization_runtime_fault_maps_to_safe_output_error(
    run_snapshot, monkeypatch
):
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=httpx.MockTransport(lambda _request: _completion()),
    )

    def fail_serialization(*_args, **_kwargs):
        raise RuntimeError("server-key private serialization value")

    monkeypatch.setattr("app.agent.planners.model.json.dumps", fail_serialization)
    with pytest.raises(PlannerOutputError) as caught:
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert str(caught.value) == "planner request failed"
    assert "server-key" not in str(caught.value)


def test_get_planner_selects_exact_server_configured_implementation():
    deterministic = get_planner(Settings(AGENT_PLANNER="deterministic"))
    assert type(deterministic) is DeterministicPlanner

    model = get_planner(
        Settings(
            AGENT_PLANNER="model",
            AGENT_PLANNER_BASE_URL="https://planner.example/v1",
            AGENT_PLANNER_API_KEY="server-key",
            AGENT_PLANNER_MODEL="server-model",
            REWRITE_TIMEOUT=29,
        )
    )
    assert type(model) is ModelPlanner
    assert model.model == "server-model"
    assert model.timeout == 29


@pytest.mark.parametrize("configured", ["", "MODEL", "deterministic ", "other"])
def test_get_planner_rejects_unsupported_server_selection(configured):
    with pytest.raises(PlannerConfigurationError) as caught:
        get_planner(Settings(AGENT_PLANNER=configured))
    assert str(caught.value) == "unsupported agent planner"
