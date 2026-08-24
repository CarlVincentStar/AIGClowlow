from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.agent.dependencies import get_agent_repository
from app.agent.domain import AgentRunSnapshot
from app.config import update_runtime_settings
from app.main import app
from app.services.store import get_document


DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def _enable_runtime():
    update_runtime_settings(agent_runtime_enabled=True)


def _upload(client, paragraphs=("因此该方法具有重要作用。", "后续研究仍需复核数据。")):
    return client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(paragraphs), DOCX_MEDIA)},
    ).json()


def _create_body(doc_id, **overrides):
    payload = {
        "doc_id": doc_id,
        "goal": "在保持事实与术语的前提下优化表达",
        "language": "zh",
        "strength": "standard",
        "preset": "scientific_paper",
        "protected_seg_ids": [],
        "protected_terms": ["DID"],
        "style_profile": "academic_natural",
        "change_density": "balanced",
    }
    payload.update(overrides)
    return payload


def test_agent_create_read_and_controls(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    _enable_runtime()
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]

    created = client.post("/api/agent/runs", json=_create_body(doc_id, protected_seg_ids=[0]))
    assert created.status_code == 202
    run_id = created.json()["run_id"]
    assert client.get(f"/api/agent/runs/{run_id}").status_code == 200
    assert client.post(f"/api/agent/runs/{run_id}/pause").status_code == 200
    assert client.post(f"/api/agent/runs/{run_id}/resume").status_code == 202
    assert client.post(f"/api/agent/runs/{run_id}/cancel").status_code == 200


def test_agent_create_returns_404_for_missing_document():
    _enable_runtime()
    client = TestClient(app)
    response = client.post("/api/agent/runs", json=_create_body("missing-doc"))
    assert response.status_code == 404


def test_agent_create_returns_409_for_active_legacy_task(monkeypatch):
    from app.services.store import save_task
    from app.services.task_state import create_task_record, mark_task_processing

    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    _enable_runtime()
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    record = create_task_record("legacy-1", doc_id, 2)
    mark_task_processing(record)
    save_task("legacy-1", record)

    response = client.post("/api/agent/runs", json=_create_body(doc_id))
    assert response.status_code == 409
    assert response.json()["detail"]["active_kind"] == "legacy_task"
    assert response.json()["detail"]["active_task_id"] == "legacy-1"


def test_agent_create_returns_409_for_active_agent_run(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    _enable_runtime()
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    repo = get_agent_repository()
    repo.create_run(
        AgentRunSnapshot(
            run_id="existing-run",
            doc_id=doc_id,
            goal="already running",
            status="executing",
            constraints={
                "language": "zh",
                "strength": "standard",
                "authorized_editable_ids": [0],
            },
            budget={"max_provider_calls": 3},
            planner="deterministic",
        )
    )

    response = client.post("/api/agent/runs", json=_create_body(doc_id))
    assert response.status_code == 409
    assert response.json()["detail"]["active_kind"] == "agent_run"
    assert response.json()["detail"]["active_task_id"] == "existing-run"


def test_agent_create_returns_422_for_unknown_protected_ids(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    _enable_runtime()
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    document = get_document(doc_id)
    unknown_id = max(segment.seg_id for segment in document.segments) + 9

    response = client.post(
        "/api/agent/runs",
        json=_create_body(doc_id, protected_seg_ids=[unknown_id]),
    )
    assert response.status_code == 422


def test_agent_routes_return_503_when_runtime_disabled(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    response = client.post("/api/agent/runs", json=_create_body(doc_id))
    assert response.status_code == 503


def test_settings_json_never_contains_planner_api_key(monkeypatch):
    update_runtime_settings(
        agent_runtime_enabled=True,
        agent_planner="deterministic",
        agent_planner_api_key="planner-secret-should-never-leak",
        agent_planner_model="planner-model",
    )
    client = TestClient(app)
    payload = client.get("/api/settings").json()
    text = client.get("/api/settings").text
    assert payload["agent_runtime_enabled"] is True
    assert payload["agent_planner"] == "deterministic"
    assert payload["agent_planner_model"] == "planner-model"
    assert payload["agent_planner_api_key_configured"] is True
    assert "agent_planner_api_key" not in payload
    assert "planner-secret-should-never-leak" not in text
