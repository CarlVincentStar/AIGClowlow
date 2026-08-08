from fastapi.testclient import TestClient

from app.main import app


def test_result_evaluation_endpoint_returns_local_disclaimer(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.txt", "首先，该研究具有重要意义。".encode("utf-8"), "text/plain")},
    ).json()
    task = client.post(
        "/api/rewrite",
        json={
            "doc_id": upload["doc_id"],
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
        },
    ).json()
    assert client.get(f"/api/tasks/{task['task_id']}").json()["status"] == "completed"

    response = client.get(f"/api/result/{upload['doc_id']}/evaluation")

    assert response.status_code == 200
    body = response.json()
    assert body["doc_id"] == upload["doc_id"]
    assert body["disclaimer"] == "演示数据，不提供质量结论。"
    assert "segments" in body


def test_history_and_usage_endpoints_do_not_expose_text_or_secrets(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.txt", "第一段。第二段。".encode("utf-8"), "text/plain")},
    ).json()

    history = client.get("/api/history").json()
    usage = client.get("/api/usage").json()

    assert any(item["doc_id"] == upload["doc_id"] for item in history["items"])
    serialized = str(history) + str(usage)
    assert "第一段" not in serialized
    assert "Authorization" not in serialized
    assert "Bearer" not in serialized


def test_delete_document_removes_recent_history_entry(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("secret-thesis-title.txt", "第一段。".encode("utf-8"), "text/plain")},
    ).json()

    before = client.get("/api/history").json()
    assert any(item["doc_id"] == upload["doc_id"] for item in before["items"])

    response = client.delete(f"/api/documents/{upload['doc_id']}")

    assert response.status_code == 200
    after = client.get("/api/history").json()
    assert all(item["doc_id"] != upload["doc_id"] for item in after["items"])
    assert "secret-thesis-title.txt" not in str(after)
