from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult


def _sample_upload() -> BytesIO:
    doc = DocxDocument()
    doc.add_heading("标题", level=1)
    doc.add_paragraph("第一段。")
    doc.add_paragraph("第二段。")
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def _docx_bytes(paragraphs: list[str]) -> BytesIO:
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


class OneFailureProvider:
    """Test provider that fails exactly the segment with seg_id == 1."""

    async def rewrite(self, text, language, strength, options):
        if options["seg_id"] == 1:
            raise RuntimeError("provider failed for test")
        return RewriteResult(
            rewritten_text=f"ok:{text}",
            raw={},
            tokens_used=None,
            provider="test",
        )


def test_task_status_contract_allows_partial_success(monkeypatch):
    monkeypatch.setattr(
        "app.services.task_runner.get_provider", lambda: OneFailureProvider()
    )
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["第一段。", "第二段。", "第三段。"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()

    task_id = client.post(
        "/api/rewrite",
        json={
            "doc_id": upload["doc_id"],
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
        },
    ).json()["task_id"]

    task = client.get(f"/api/tasks/{task_id}").json()

    assert task["status"] == "completed_with_errors"
    assert task["processed"] == task["total"]
    assert any(seg["status"] == "failed" for seg in task["segments_preview"])


def test_upload_rewrite_result_segment_edit_and_export_flow(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert upload.status_code == 200
    uploaded = upload.json()
    assert uploaded["filename"] == "paper.docx"
    assert uploaded["segment_count"] == 3

    rewrite = client.post(
        "/api/rewrite",
        json={"doc_id": uploaded["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": [0]},
    )
    assert rewrite.status_code == 200
    task_id = rewrite.json()["task_id"]

    task = client.get(f"/api/tasks/{task_id}")
    assert task.status_code == 200
    assert task.json()["status"] == "completed"
    assert task.json()["processed"] == 3
    assert task.json()["total"] == 3

    result = client.get(f"/api/result/{uploaded['doc_id']}")
    assert result.status_code == 200
    segments = result.json()["segments"]
    assert segments[0]["status"] == "skipped"
    assert segments[1]["rewritten"].startswith("[Mock rewritten][standard][zh]")

    edit = client.post(
        f"/api/segments/{uploaded['doc_id']}/1",
        json={"rewritten": "用户手动编辑后的文本", "accepted": True},
    )
    assert edit.status_code == 200
    assert edit.json()["segment"]["rewritten"] == "用户手动编辑后的文本"

    export = client.post("/api/export", json={"doc_id": uploaded["doc_id"], "format": "docx"})
    assert export.status_code == 200
    assert export.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    exported_doc = DocxDocument(BytesIO(export.content))
    assert "用户手动编辑后的文本" in [paragraph.text for paragraph in exported_doc.paragraphs]


def test_delete_document_removes_document_and_related_tasks(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _sample_upload(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload.status_code == 200
    doc_id = upload.json()["doc_id"]

    rewrite = client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
        },
    )
    assert rewrite.status_code == 200
    task_id = rewrite.json()["task_id"]
    assert client.get(f"/api/result/{doc_id}").status_code == 200
    assert client.get(f"/api/tasks/{task_id}").status_code == 200

    deleted = client.delete(f"/api/documents/{doc_id}")

    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "doc_id": doc_id, "tasks_deleted": 1}
    assert client.get(f"/api/result/{doc_id}").status_code == 404
    assert client.get(f"/api/tasks/{task_id}").status_code == 404
