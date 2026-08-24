from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.agent.dependencies import get_agent_repository
from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.config import update_runtime_settings
from app.main import app


UTC = timezone.utc


def _enable_runtime():
    update_runtime_settings(agent_runtime_enabled=True)


def _seed_run():
    repo = get_agent_repository()
    base = datetime.now(UTC) - timedelta(seconds=30)
    repo.create_run(
        AgentRunSnapshot(
            run_id="seeded-run",
            doc_id="doc-1",
            goal="stream events",
            status="queued",
            constraints={
                "language": "zh",
                "strength": "standard",
                "authorized_editable_ids": [1],
            },
            budget={"max_provider_calls": 3},
            planner="deterministic",
            created_at=base,
            updated_at=base,
        )
    )
    events = [
        ("run.created", 1, {}),
        ("policy.approved", 2, {}),
        ("tool.completed", 3, {"provider_calls": 0, "progress": True}),
    ]
    version = 0
    for event_type, sequence, payload in events:
        repo.append_event(
            AgentEvent(
                run_id="seeded-run",
                sequence=sequence,
                step_id=f"step-{sequence}",
                event_type=event_type,
                summary=event_type,
                payload=payload,
                created_at=base + timedelta(seconds=sequence),
            ),
            version,
        )
        version += 1
    return "seeded-run"


def test_sse_resumes_after_last_event_id():
    _enable_runtime()
    seeded_run = _seed_run()
    client = TestClient(app)
    response = client.get(
        f"/api/agent/runs/{seeded_run}/stream",
        headers={"Last-Event-ID": "2"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "id: 1\n" not in body
    assert "id: 2\n" not in body
    assert "id: 3\n" in body
    assert "event: tool.completed\n" in body


def test_events_endpoint_supports_after_cursor():
    _enable_runtime()
    seeded_run = _seed_run()
    client = TestClient(app)
    page = client.get(f"/api/agent/runs/{seeded_run}/events", params={"after": 2})
    assert page.status_code == 200
    events = page.json()["events"]
    assert [item["sequence"] for item in events] == [3]
    assert events[0]["event_type"] == "tool.completed"
