from __future__ import annotations

import json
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
        seen["url"] = str(request.url)
        seen["json"] = json.loads(request.content)
        return _completion()

    secret = "server-key-do-not-send"
    event = AgentEvent(
        run_id=run_snapshot.run_id,
        sequence=1,
        step_id="step-1",
        event_type="tool.completed",
        summary=f"Public summary with {secret} removed.",
        payload={
            "segment_text": "private paragraph",
            "provider_raw_data": "private provider output",
            "safe_count": 2,
        },
        evidence_refs=("evidence/report.json",),
        redaction_status="redacted",
    )
    facts = {
        "document.inspect": {
            "safe_count": 2,
            "nested": {
                "api_key": secret,
                "segment_text": "private fact paragraph",
                "safe_note": secret,
                f"leak-{secret}": "safe value",
            },
        }
    }
    planner = ModelPlanner(
        base_url="https://planner.example/v1/",
        api_key=secret,
        model="planner-model",
        timeout=17,
        transport=httpx.MockTransport(handler),
    )

    decision = await planner.propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[event])
    )

    assert decision.action == "finish"
    assert seen["authorization"] == f"Bearer {secret}"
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
    assert public_context["run"]["budget"]["max_provider_calls"] == 3
    assert public_context["facts"]["document.inspect"]["safe_count"] == 2
    assert public_context["facts"]["document.inspect"]["nested"] == {
        "api_key": "[REDACTED]",
        "segment_text": "[REDACTED]",
        "safe_note": "[REDACTED]",
        "leak-[REDACTED]": "safe value",
    }
    assert public_context["recent_event_summaries"] == [
        {
            "sequence": 1,
            "event_type": "tool.completed",
            "summary": "Public summary with [REDACTED] removed.",
            "evidence_refs": ["evidence/report.json"],
            "redaction_status": "redacted",
        }
    ]
    serialized = json.dumps(body)
    assert secret not in serialized
    assert "private paragraph" not in serialized
    assert "private fact paragraph" not in serialized
    assert "private provider output" not in serialized
    assert "payload" not in public_context["recent_event_summaries"][0]
    assert "authorization" not in serialized.casefold()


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
        ({"api_key": ""}, ""),
        ({"api_key": "   "}, "   "),
        ({"api_key": "key\r\ninjected: header"}, "injected"),
        ({"api_key": "key\tvalue"}, "value"),
        ({"model": ""}, ""),
        ({"model": "   "}, "   "),
        ({"model": "model\nheader"}, "header"),
        ({"model": "model\tname"}, "name"),
        ({"timeout": 0}, "0"),
        ({"timeout": -1}, "-1"),
        ({"timeout": True}, "True"),
        ({"timeout": float("inf")}, "inf"),
    ],
)
def test_model_planner_rejects_invalid_server_configuration(overrides, sensitive):
    values = {
        "base_url": "https://planner.example/v1",
        "api_key": "server-key",
        "model": "planner-model",
        "timeout": 60,
    }
    values.update(overrides)
    with pytest.raises(PlannerConfigurationError) as caught:
        ModelPlanner(**values)
    assert str(caught.value) == "invalid model planner configuration"
    if sensitive:
        assert sensitive not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "```json\n" + json.dumps(_VALID_DECISION) + "\n```",
        json.dumps([_VALID_DECISION]),
        json.dumps({**_VALID_DECISION, "unexpected": True}),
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
    def __init__(self, response: httpx.Response):
        self.response = response
        self.closed = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return self.response

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_model_planner_closes_client_resources_on_output_failure(run_snapshot):
    transport = _TrackingTransport(httpx.Response(200, json={"choices": []}))
    planner = ModelPlanner(
        base_url="https://planner.example/v1",
        api_key="server-key",
        model="planner-model",
        transport=transport,
    )
    with pytest.raises(PlannerOutputError):
        await planner.propose(PlannerContext(run=run_snapshot, facts={}, recent_events=[]))
    assert transport.closed is True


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
