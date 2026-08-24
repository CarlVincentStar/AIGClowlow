"""Active-task guard (P1-1).

Only one rewrite/retry task may be active (queued/processing) per document at a
time. A second /api/rewrite, single-segment retry, or batch retry while one is
active must return 409 (with the active task id) instead of starting a second
background task that would race on the same in-memory Document.

The TestClient runs FastAPI BackgroundTasks synchronously *after* the response,
so a real task is never still "processing" when the next request arrives. To
test the guard deterministically we inject an active task into the store
directly, exactly as two overlapping clients would leave it.
"""

from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult
from app.services.store import get_task, save_task
from app.services.task_state import create_task_record, mark_task_processing


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _upload(client, paragraphs=("第一段", "第二段", "第三段")):
    return client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(paragraphs), DOCX_MEDIA)},
    ).json()


def _inject_active_task(doc_id, task_id="active-task-1", total=3):
    record = create_task_record(task_id, doc_id, total)
    mark_task_processing(record)  # status -> "processing" (active)
    save_task(task_id, record)
    return task_id


def _assert_active_task_conflict(response, task_id="active-task-1"):
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "active_task",
        "message": "Document has an active rewrite task.",
        "active_task_id": task_id,
        "active_kind": "legacy_task",
    }


def test_rewrite_returns_409_when_active_task_exists(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    active_id = _inject_active_task(doc_id)

    res = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )

    _assert_active_task_conflict(res, active_id)


def test_single_retry_returns_409_when_active_task_exists(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    _inject_active_task(doc_id)

    res = client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard"},
    )
    _assert_active_task_conflict(res)


def test_batch_retry_returns_409_when_active_task_exists(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    _inject_active_task(doc_id)

    res = client.post(
        f"/api/segments/{doc_id}/retry-batch",
        json={"seg_ids": [0, 1], "language": "zh", "strength": "standard"},
    )
    _assert_active_task_conflict(res)


def test_active_task_read_endpoint_returns_active_task_id(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    task_id = _inject_active_task(doc_id)

    response = client.get(f"/api/documents/{doc_id}/active-task")

    assert response.status_code == 200
    assert response.json() == {"active_task_id": task_id}


def test_active_task_read_endpoint_returns_null_for_idle_document(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]

    response = client.get(f"/api/documents/{doc_id}/active-task")

    assert response.status_code == 200
    assert response.json() == {"active_task_id": None}


def test_active_task_read_endpoint_returns_404_for_missing_document():
    client = TestClient(app)

    response = client.get("/api/documents/missing/active-task")

    assert response.status_code == 404
    assert response.json()["detail"] == "Document not found."


def test_active_task_blocks_all_document_writes_and_exports_but_not_reads(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    task_id = _inject_active_task(doc_id)

    blocked_requests = [
        ("post", f"/api/segments/{doc_id}/0", {"rewritten": "edited", "accepted": True}),
        ("post", f"/api/segments/{doc_id}/accept-all", None),
        ("post", f"/api/segments/{doc_id}/bulk", {"action": "accept", "seg_ids": [0]}),
        ("post", f"/api/segments/{doc_id}/bulk", {"action": "reject", "seg_ids": [0]}),
        (
            "post",
            f"/api/segments/{doc_id}/0/retry",
            {"language": "zh", "strength": "standard"},
        ),
        (
            "post",
            f"/api/segments/{doc_id}/retry-batch",
            {"seg_ids": [0], "language": "zh", "strength": "standard"},
        ),
        (
            "post",
            "/api/rewrite",
            {
                "doc_id": doc_id,
                "language": "zh",
                "strength": "standard",
                "protected_seg_ids": [],
            },
        ),
        ("post", "/api/export", {"doc_id": doc_id, "format": "docx"}),
        ("post", "/api/export", {"doc_id": doc_id, "format": "txt"}),
        ("post", "/api/export-package", {"doc_id": doc_id, "format": "docx"}),
        ("delete", f"/api/documents/{doc_id}", None),
    ]

    for method, path, body in blocked_requests:
        response = client.request(method, path, json=body)
        _assert_active_task_conflict(response, task_id)

    read_paths = [
        f"/api/tasks/{task_id}",
        f"/api/result/{doc_id}",
        f"/api/result/{doc_id}/summary",
        f"/api/result/{doc_id}/evaluation",
        f"/api/documents/{doc_id}/diagnostics",
    ]
    for path in read_paths:
        assert client.get(path).status_code == 200


def test_rewrite_allowed_after_active_task_reaches_terminal(monkeypatch):
    """A terminal (completed) task must NOT block a new rewrite."""

    class Provider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=f"ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]

    # First real rewrite runs to completion (background task synchronous in tests).
    first = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert first.status_code == 200
    first_task = get_task(first.json()["task_id"])
    assert first_task["status"] in {"completed", "completed_with_errors"}

    # No active task remains -> a second rewrite is allowed.
    second = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert second.status_code == 200
    assert second.json()["task_id"] != first.json()["task_id"]


def test_active_task_on_one_doc_does_not_block_another_doc(monkeypatch):
    class Provider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=f"ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)
    doc_a = _upload(client)["doc_id"]
    doc_b = _upload(client)["doc_id"]

    _inject_active_task(doc_a, task_id="active-on-a")

    # doc_a is blocked...
    blocked = client.post(
        "/api/rewrite",
        json={"doc_id": doc_a, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert blocked.status_code == 409

    # ...but doc_b is independent and can start.
    allowed = client.post(
        "/api/rewrite",
        json={"doc_id": doc_b, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert allowed.status_code == 200


def test_active_agent_run_blocks_document_writes_and_exports(monkeypatch):
    from app.agent.dependencies import get_agent_repository
    from app.agent.domain import AgentRunSnapshot

    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    doc_id = _upload(client)["doc_id"]
    get_agent_repository().create_run(
        AgentRunSnapshot(
            run_id="active-agent-1",
            doc_id=doc_id,
            goal="block mutations",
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

    blocked = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["active_kind"] == "agent_run"
    assert blocked.json()["detail"]["active_task_id"] == "active-agent-1"
    assert client.get(f"/api/result/{doc_id}").status_code == 200
