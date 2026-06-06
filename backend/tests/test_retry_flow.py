from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def test_retry_segment_rewrites_only_failed_segment(monkeypatch):
    calls = []

    class Provider:
        async def rewrite(self, text, language, strength, options):
            calls.append(options["seg_id"])
            # seg_id 1 fails for the whole first task (exhausting all tenacity
            # attempts) so the task ends as completed_with_errors. The later
            # single-segment retry call (4th+ call for seg 1) succeeds.
            if options["seg_id"] == 1 and calls.count(1) <= 3:
                raise RuntimeError("initial attempts fail")
            return RewriteResult(rewritten_text=f"retry-ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["A", "B", "C"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    ).json()

    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed_with_errors"

    # Other segments must already be rewritten before retry.
    pre = client.get(f"/api/result/{upload['doc_id']}").json()
    assert pre["segments"][0]["status"] == "done"
    assert pre["segments"][1]["status"] == "failed"

    retry_task_id = client.post(
        f"/api/segments/{upload['doc_id']}/1/retry",
        json={"language": "zh", "strength": "standard"},
    ).json()["task_id"]

    retry_task = client.get(f"/api/tasks/{retry_task_id}").json()
    result = client.get(f"/api/result/{upload['doc_id']}").json()

    assert retry_task["status"] == "completed"
    assert retry_task["total"] == 1
    assert calls[-1] == 1
    assert result["segments"][1]["status"] == "done"
    assert result["segments"][1]["rewritten"] == "retry-ok:B"
    # Untouched segments keep their original rewrite.
    assert result["segments"][0]["rewritten"] == "retry-ok:A"


def test_retry_protected_segment_is_skipped(monkeypatch):
    class Provider:
        async def rewrite(self, text, language, strength, options):
            raise AssertionError("protected segment must not call provider")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["A", "B"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    ).json()

    # Mark both protected so the initial task does not call the provider.
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": [0, 1]},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"

    retry_task_id = client.post(
        f"/api/segments/{upload['doc_id']}/1/retry",
        json={"language": "zh", "strength": "standard"},
    ).json()["task_id"]
    retry_task = client.get(f"/api/tasks/{retry_task_id}").json()
    result = client.get(f"/api/result/{upload['doc_id']}").json()

    assert retry_task["status"] == "completed"
    assert result["segments"][1]["status"] == "skipped"


def test_retry_unknown_segment_returns_404(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["A"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    ).json()
    res = client.post(
        f"/api/segments/{upload['doc_id']}/999/retry",
        json={"language": "zh", "strength": "standard"},
    )
    assert res.status_code == 404
