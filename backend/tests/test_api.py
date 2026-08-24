import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import quote

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models.document import Document, QualityReport, Segment
from app.models.provider import RewriteResult
from app.services.store import save_document, save_task

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_internal_segment_failure_code_is_absent_from_legacy_api_and_openapi():
    document = Document(
        doc_id="internal-failure-code",
        filename="paper.txt",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="original",
                status="failed",
                error="safe legacy message",
                failure_code="provider_call_rejected",
            )
        ],
    )
    save_document(document)
    save_task(
        "task-internal-failure-code",
        {
            "task_id": "task-internal-failure-code",
            "doc_id": document.doc_id,
            "status": "failed",
            "processed": 1,
            "total": 1,
            "error": "safe legacy message",
        },
    )
    client = TestClient(app)

    result_segment = client.get(f"/api/result/{document.doc_id}").json()[
        "segments"
    ][0]
    preview_segment = client.get(
        "/api/tasks/task-internal-failure-code"
    ).json()["segments_preview"][0]
    bulk_segment = client.post(
        f"/api/segments/{document.doc_id}/bulk",
        json={"action": "reject", "seg_ids": [0]},
    ).json()["segments"][0]
    document.segments[0].status = "failed"
    document.segments[0].failure_code = "provider_budget_exhausted"
    updated_segment = client.post(
        f"/api/segments/{document.doc_id}/0",
        json={"rewritten": "manual", "accepted": True},
    ).json()["segment"]
    openapi = client.get("/openapi.json").json()

    assert "failure_code" not in result_segment
    assert "failure_code" not in preview_segment
    assert "failure_code" not in bulk_segment
    assert "failure_code" not in updated_segment
    assert "failure_code" not in openapi["components"]["schemas"]["Segment"][
        "properties"
    ]


def test_manual_fact_edit_removes_stale_quality_from_api_summary_and_export():
    document = Document(
        doc_id="manual-stale-evidence",
        filename="paper.txt",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="基线为2020年，比例10%。",
                rewritten="改写后仍为2020年，比例10%。",
                status="done",
                quality_report=QualityReport(
                    action="pass",
                    evidence_level="external_detector",
                    meaning_check_status="passed",
                    overall_score=92,
                    changed_ratio=0.5,
                ),
            )
        ],
    )
    save_document(document)
    client = TestClient(app)

    edited = client.post(
        f"/api/segments/{document.doc_id}/0",
        json={"rewritten": "人工改成2024年，比例90%。", "accepted": True},
    )
    summary = client.get(f"/api/result/{document.doc_id}/summary")
    package = client.post(
        "/api/export-package",
        json={"doc_id": document.doc_id, "format": "docx"},
    )

    assert edited.status_code == 200
    assert edited.json()["segment"]["quality_report"] is None
    assert summary.status_code == 200
    assert summary.json()["evidence_counts"] == {}
    assert summary.json()["average_changed_ratio"] == 0.0
    with zipfile.ZipFile(BytesIO(package.content)) as archive:
        decisions = json.loads(archive.read("decisions.json"))
        markdown = archive.read("quality_report.md").decode("utf-8")
    assert decisions["segments"][0]["quality_action"] is None
    assert decisions["segments"][0]["overall_score"] is None
    assert decisions["summary"]["evidence_counts"] == {}
    assert "92" not in markdown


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


def _invalid_docx_zip(files: dict[str, bytes]) -> bytes:
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return stream.getvalue()


def test_upload_and_history_expose_the_same_absolute_retention_window(monkeypatch):
    monkeypatch.setenv("RETENTION_HOURS", "1")
    client = TestClient(app)

    response = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), _DOCX_MIME)},
    )

    assert response.status_code == 200
    uploaded = response.json()
    assert uploaded["retention_hours"] == 1
    uploaded_at = datetime.fromisoformat(uploaded["uploaded_at"].replace("Z", "+00:00"))
    expires_at = datetime.fromisoformat(uploaded["expires_at"].replace("Z", "+00:00"))
    assert uploaded_at.utcoffset() == timezone.utc.utcoffset(uploaded_at)
    assert expires_at == uploaded_at + timedelta(hours=1)

    history = client.get("/api/history")
    assert history.status_code == 200
    item = next(item for item in history.json()["items"] if item["doc_id"] == uploaded["doc_id"])
    assert item["created_at"] == uploaded["uploaded_at"]
    assert item["expires_at"] == uploaded["expires_at"]


def test_upload_and_history_cleanup_share_cached_retention_settings(monkeypatch):
    monkeypatch.setenv("RETENTION_HOURS", "1")
    assert get_settings().retention_hours == 1
    # Simulate an environment change after the application's authoritative
    # settings snapshot has already been cached.
    monkeypatch.setenv("RETENTION_HOURS", "0")
    client = TestClient(app)

    uploaded = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), _DOCX_MIME)},
    ).json()
    assert uploaded["retention_hours"] == 1

    history = client.get("/api/history")

    assert history.status_code == 200
    assert any(item["doc_id"] == uploaded["doc_id"] for item in history.json()["items"])


def _docx_without_table_grid() -> bytes:
    document = DocxDocument()
    document.add_table(rows=1, cols=1).cell(0, 0).text = "正文"
    source = BytesIO()
    document.save(source)

    output = BytesIO()
    with zipfile.ZipFile(BytesIO(source.getvalue())) as source_archive:
        with zipfile.ZipFile(output, "w") as output_archive:
            for item in source_archive.infolist():
                content = source_archive.read(item.filename)
                if item.filename == "word/document.xml":
                    content, replacements = re.subn(
                        rb"<w:tblGrid>.*?</w:tblGrid>",
                        b"",
                        content,
                        count=1,
                        flags=re.DOTALL,
                    )
                    assert replacements == 1
                output_archive.writestr(item, content)
    return output.getvalue()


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


class RewriteEverythingProvider:
    async def rewrite(self, text, language, strength, options):
        return RewriteResult(
            rewritten_text=f"改写:{text}",
            raw={},
            tokens_used=None,
            provider="test",
        )


def test_heading_is_protected_even_without_frontend_protected_ids(monkeypatch):
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: RewriteEverythingProvider())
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
    ).json()

    task_id = client.post(
        "/api/rewrite",
        json={
            "doc_id": upload["doc_id"],
            "language": "zh",
            "strength": "strong",
            "protected_seg_ids": [],
        },
    ).json()["task_id"]

    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"
    result = client.get(f"/api/result/{upload['doc_id']}").json()

    heading = result["segments"][0]
    body = result["segments"][1]
    assert heading["type"] == "heading"
    assert heading["protected"] is True
    assert heading["status"] == "skipped"
    assert heading["rewritten"] == heading["text"]
    assert body["rewritten"].startswith("改写:")


def test_accept_all_segments_marks_done_rewrites_accepted_and_keeps_protected(monkeypatch):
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
    ).json()
    doc_id = upload["doc_id"]

    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"

    accepted = client.post(f"/api/segments/{doc_id}/accept-all")

    assert accepted.status_code == 200
    body = accepted.json()
    assert body["updated"] == 2
    heading = body["segments"][0]
    bodies = body["segments"][1:]
    assert heading["type"] == "heading"
    assert heading["accepted"] is None
    assert all(segment["accepted"] is True for segment in bodies)
    assert all("[Mock rewritten]" not in (segment["rewritten"] or "") for segment in bodies)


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
    assert segments[1]["rewritten"] != segments[1]["text"]
    assert "[Mock rewritten]" not in segments[1]["rewritten"]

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


@pytest.mark.parametrize(
    ("endpoint", "request_body", "export_name", "fallback_name"),
    [
        ("/api/export", {"format": "docx"}, "中文论文_rewritten.docx", "download.docx"),
        ("/api/export", {"format": "txt"}, "中文论文.txt", "download.txt"),
        (
            "/api/export-package",
            {"format": "docx"},
            "中文论文_review_package.zip",
            "download.zip",
        ),
    ],
)
def test_unicode_upload_filename_has_safe_export_headers(
    monkeypatch, endpoint, request_body, export_name, fallback_name
):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("中文论文.docx", _sample_upload(), _DOCX_MIME)},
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
    assert client.get(f"/api/tasks/{rewrite.json()['task_id']}").json()["status"] == "completed"

    response = client.post(endpoint, json={"doc_id": doc_id, **request_body})

    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert f'filename="{fallback_name}"' in disposition
    assert f"filename*=UTF-8''{quote(export_name)}" in disposition
    assert "\r" not in disposition
    assert "\n" not in disposition


@pytest.mark.parametrize(
    ("filename", "content", "expected_status", "detail_fragment"),
    [
        ("broken.docx", b"not a docx package", 400, "DOCX"),
        ("broken.pdf", b"not a pdf document", 400, "PDF"),
        ("empty.txt", b"", 400, "为空"),
        ("paper.fake", b"plain text", 415, "不支持"),
    ],
)
def test_upload_rejects_malformed_empty_and_unsupported_files(
    filename, content, expected_status, detail_fragment
):
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/api/upload",
        files={"file": (filename, BytesIO(content), "application/octet-stream")},
    )

    assert response.status_code == expected_status
    detail = response.json()["detail"]
    assert detail_fragment in detail
    assert "Traceback" not in detail
    assert "/Users/" not in detail


@pytest.mark.parametrize(
    "content",
    [
        _invalid_docx_zip({"[Content_Types].xml": b"<Types><broken"}),
        _invalid_docx_zip(
            {
                "[Content_Types].xml": (
                    b'<?xml version="1.0" encoding="UTF-8"?>'
                    b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    b'<Default Extension="xml" ContentType="application/xml"/>'
                    b"</Types>"
                )
            }
        ),
    ],
)
def test_upload_rejects_structurally_malformed_docx_packages(content):
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/api/upload",
        files={"file": ("broken.docx", BytesIO(content), _DOCX_MIME)},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "无法读取 DOCX 文件，请确认文件未损坏。"


def test_upload_rejects_docx_with_invalid_table_xml():
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/api/upload",
        files={"file": ("broken-table.docx", BytesIO(_docx_without_table_grid()), _DOCX_MIME)},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "无法读取 DOCX 文件，请确认文件未损坏。"


def test_segment_accept_strips_legacy_mock_marker(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert upload.status_code == 200
    doc_id = upload.json()["doc_id"]

    edit = client.post(
        f"/api/segments/{doc_id}/1",
        json={"rewritten": "[Mock rewritten][standard][zh] 去掉演示前缀后的文本", "accepted": True},
    )

    assert edit.status_code == 200
    assert edit.json()["segment"]["rewritten"] == "去掉演示前缀后的文本"


def test_export_docx_preserves_heading_and_source_package_after_accept_all(monkeypatch):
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
    ).json()
    doc_id = upload["doc_id"]

    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"
    assert client.post(f"/api/segments/{doc_id}/accept-all").status_code == 200

    export = client.post("/api/export", json={"doc_id": doc_id, "format": "docx"})
    assert export.status_code == 200

    exported_doc = DocxDocument(BytesIO(export.content))
    paragraphs = [paragraph.text for paragraph in exported_doc.paragraphs if paragraph.text]
    assert paragraphs[0] == "标题"
    assert paragraphs[1] != "第一段。"
    assert paragraphs[2] != "第二段。"


def test_runtime_api_settings_are_configurable_and_redacted():
    client = TestClient(app)

    update = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": "https://vendor.example/api",
            "rewrite_api_key": "secret-key",
            "rewrite_quality_check": True,
        },
    )

    assert update.status_code == 200
    data = update.json()
    assert data["rewrite_provider"] == "provider_a"
    assert data["rewrite_api_base_url"] == "https://vendor.example/api"
    assert data["rewrite_api_key_configured"] is True
    assert data["rewrite_model"] == "deepseek-chat"
    assert data["rewrite_quality_check"] is True
    assert data["agent_runtime_enabled"] is False
    assert "rewrite_api_key" not in data
    assert "agent_planner_api_key" not in data
    assert "secret-key" not in update.text

    current = client.get("/api/settings")
    assert current.status_code == 200
    assert current.json() == update.json()
    assert "secret-key" not in current.text


def test_settings_persist_model_without_echoing_key():
    client = TestClient(app)

    update = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": "https://vendor.example/v1",
            "rewrite_api_key": "secret-key",
            "rewrite_model": "gpt-4o-mini",
            "rewrite_quality_check": False,
        },
    )

    assert update.status_code == 200
    body = update.json()
    assert body["rewrite_model"] == "gpt-4o-mini"
    assert body["rewrite_api_key_configured"] is True
    assert "secret-key" not in update.text
    assert "secret-key" not in client.get("/api/settings").text


def test_settings_test_mock_is_ok():
    client = TestClient(app)
    res = client.post("/api/settings/test", json={"rewrite_provider": "mock"})
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert res.json()["provider"] == "mock"


def test_settings_test_provider_a_requires_base_url_and_key():
    client = TestClient(app)

    missing_base = client.post(
        "/api/settings/test",
        json={"rewrite_provider": "provider_a", "rewrite_api_base_url": "", "rewrite_api_key": ""},
    )
    assert missing_base.status_code == 200
    assert missing_base.json()["ok"] is False
    assert missing_base.json()["error_code"] == "missing_base_url"

    missing_key = client.post(
        "/api/settings/test",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": "https://vendor.example/v1",
            "rewrite_api_key": "",
        },
    )
    assert missing_key.status_code == 200
    assert missing_key.json()["ok"] is False
    assert missing_key.json()["error_code"] == "missing_api_key"


def test_result_carries_skill_applied_metadata(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = upload.json()["doc_id"]

    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "strong", "protected_seg_ids": []},
    ).json()["task_id"]

    task = client.get(f"/api/tasks/{task_id}").json()
    assert task["meta"]["provider"] == "mock"
    assert task["meta"]["prompt_profile"] == "zh_strong_academic_rewrite"

    result = client.get(f"/api/result/{doc_id}").json()
    rewrite_meta = result["meta"]["rewrite"]
    assert rewrite_meta["strength"] == "strong"
    assert rewrite_meta["strategy_strength"] == "aggressive"
    assert "prompts_zh.md" in rewrite_meta["system_prompt_source"]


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


def test_delete_document_rejects_active_tasks(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    from app.services.store import TASKS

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

    # Simulate a rewrite task that is still running (TestClient would otherwise
    # run background tasks to completion synchronously).
    active_task_id = "active-task-for-delete-test"
    TASKS[active_task_id] = {
        "task_id": active_task_id,
        "doc_id": doc_id,
        "status": "processing",
        "processed": 0,
        "total": 3,
        "logs": [],
    }

    conflict = client.delete(f"/api/documents/{doc_id}")
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {
        "code": "active_task",
        "message": "Document has an active rewrite task.",
        "active_task_id": active_task_id,
        "active_kind": "legacy_task",
    }
    # Document and task must still exist after a rejected delete.
    assert client.get(f"/api/result/{doc_id}").status_code == 200
    assert active_task_id in TASKS

    # Once the task reaches a terminal status, deletion is allowed.
    TASKS[active_task_id]["status"] = "completed"
    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "doc_id": doc_id, "tasks_deleted": 1}
    assert client.get(f"/api/result/{doc_id}").status_code == 404
    assert active_task_id not in TASKS


def test_task_reaches_failed_state_when_runner_setup_crashes(monkeypatch):
    """v1.0 F-1: an orchestration-level crash (e.g. provider construction)
    must leave the task in a terminal `failed` state instead of `processing`
    forever (which also blocks document deletion via the 409 guard)."""

    def broken_provider():
        raise ValueError("Unsupported REWRITE_PROVIDER: broken")

    monkeypatch.setattr("app.services.task_runner.get_provider", broken_provider)
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = upload.json()["doc_id"]

    rewrite = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )
    assert rewrite.status_code == 200
    task_id = rewrite.json()["task_id"]

    task = client.get(f"/api/tasks/{task_id}")
    assert task.status_code == 200
    assert task.json()["status"] == "failed"
    assert "Unsupported REWRITE_PROVIDER" in task.json()["error"]

    # Terminal state means the document is deletable again.
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200


def test_reject_keeps_segment_operable_and_not_skipped(monkeypatch):
    """v1.0 F-2: manual reject must NOT mark the segment `skipped` (the UI
    renders `skipped` as a protected region with no actions)."""
    monkeypatch.setattr(
        "app.services.task_runner.get_provider", lambda: RewriteEverythingProvider()
    )
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = upload.json()["doc_id"]
    client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )

    rejected = client.post(
        f"/api/segments/{doc_id}/1",
        json={"rewritten": "无所谓的内容", "accepted": False},
    )
    assert rejected.status_code == 200
    segment = rejected.json()["segment"]
    assert segment["status"] == "done"
    assert segment["accepted"] is False
    assert segment["rewritten"] == segment["text"]

    # The rejected segment can still be re-accepted afterwards.
    reaccepted = client.post(
        f"/api/segments/{doc_id}/1",
        json={"rewritten": "重新接受的改写文本", "accepted": True},
    )
    assert reaccepted.status_code == 200
    assert reaccepted.json()["segment"]["accepted"] is True
    assert reaccepted.json()["segment"]["rewritten"] == "重新接受的改写文本"


def test_update_protected_segment_returns_409_and_keeps_text(monkeypatch):
    """v1.0 F-3: protected segments must not be mutable via manual update."""
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = upload.json()["doc_id"]

    result = client.get(f"/api/result/{doc_id}").json()
    heading = result["segments"][0]
    assert heading["protected"] is True

    edit = client.post(
        f"/api/segments/{doc_id}/{heading['seg_id']}",
        json={"rewritten": "被篡改的标题", "accepted": True},
    )
    assert edit.status_code == 409

    after = client.get(f"/api/result/{doc_id}").json()["segments"][0]
    assert after["rewritten"] in (None, after["text"])
    assert after["text"] == heading["text"]

    # TXT export must contain the original heading, never the tampered text.
    export = client.post("/api/export", json={"doc_id": doc_id, "format": "txt"})
    assert export.status_code == 200
    assert "被篡改的标题" not in export.content.decode("utf-8")
    assert heading["text"] in export.content.decode("utf-8")


def test_accept_all_does_not_override_manual_reject(monkeypatch):
    """v1.0 F-5: bulk accept skips segments the user explicitly rejected."""
    monkeypatch.setattr(
        "app.services.task_runner.get_provider", lambda: RewriteEverythingProvider()
    )
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    doc_id = upload.json()["doc_id"]
    client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )

    assert client.post(
        f"/api/segments/{doc_id}/1",
        json={"rewritten": "", "accepted": False},
    ).status_code == 200

    accepted = client.post(f"/api/segments/{doc_id}/accept-all")
    assert accepted.status_code == 200
    segments = {seg["seg_id"]: seg for seg in accepted.json()["segments"]}
    assert segments[1]["accepted"] is False
    assert segments[1]["rewritten"] == segments[1]["text"]
    assert segments[2]["accepted"] is True


def test_settings_response_never_returns_api_key():
    client = TestClient(app)
    response = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": "https://example.test/v1",
            "rewrite_api_key": "sk-test-dummy",
            "rewrite_model": "dummy-model",
            "rewrite_quality_check": False,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert "rewrite_api_key" not in data
    assert data["rewrite_api_key_configured"] is True
    assert "sk-test-dummy" not in response.text

    fetched = client.get("/api/settings")
    assert "sk-test-dummy" not in fetched.text


# ---------------------------------------------------------------------------
# v1.3 contract: preset + protected_terms
# ---------------------------------------------------------------------------


def test_rewrite_accepts_v13_preset_and_terms(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["摘要", "本文采用DID模型检验政策冲击。"]), _DOCX_MIME)},
    ).json()

    rewrite = client.post(
        "/api/rewrite",
        json={
            "doc_id": upload["doc_id"],
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "preset": "scientific_paper",
            "protected_terms": ["DID模型", "政策冲击", "DID模型"],
        },
    )

    assert rewrite.status_code == 200
    task = client.get(f"/api/tasks/{rewrite.json()['task_id']}").json()
    assert task["status"] == "completed"
    result = client.get(f"/api/result/{upload['doc_id']}").json()
    meta = result["meta"]["rewrite"]
    assert meta["preset"] == "scientific_paper"
    assert meta["protected_terms"] == ["DID模型", "政策冲击"]


def test_rewrite_rejects_too_many_or_empty_terms(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["正文段落。"]), _DOCX_MIME)},
    ).json()

    too_many = [f"术语{i}" for i in range(51)]
    response = client.post(
        "/api/rewrite",
        json={
            "doc_id": upload["doc_id"],
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "preset": "scientific_paper",
            "protected_terms": too_many,
        },
    )

    assert response.status_code == 422


def test_rewrite_splits_dunhao_separated_protected_terms(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["本文采用DID模型估计政策冲击，并观察全要素生产率变化。"]),
                _DOCX_MIME,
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
            "preset": "scientific_paper",
            "protected_terms": ["DID模型、全要素生产率、政策冲击"],
        },
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"

    meta = client.get(f"/api/result/{upload['doc_id']}").json()["meta"]["rewrite"]
    assert meta["protected_terms"] == ["DID模型", "全要素生产率", "政策冲击"]


def test_single_retry_without_controls_reuses_previous_preset_and_terms(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["本文采用DID模型估计政策冲击的影响。"]),
                _DOCX_MIME,
            )
        },
    ).json()
    doc_id = upload["doc_id"]

    first_task_id = client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "preset": "literature_review",
            "protected_terms": ["DID模型", "政策冲击"],
        },
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{first_task_id}").json()["status"] == "completed"

    retry_task_id = client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard"},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{retry_task_id}").json()["status"] == "completed"

    meta = client.get(f"/api/result/{doc_id}").json()["meta"]["rewrite"]
    assert meta["preset"] == "literature_review"
    assert meta["protected_terms"] == ["DID模型", "政策冲击"]


def test_single_retry_can_explicitly_override_controls(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["本文采用DID模型估计政策冲击的影响。"]),
                _DOCX_MIME,
            )
        },
    ).json()
    doc_id = upload["doc_id"]

    first_task_id = client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
            "preset": "literature_review",
            "protected_terms": ["DID模型"],
        },
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{first_task_id}").json()["status"] == "completed"

    retry_task_id = client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={
            "language": "zh",
            "strength": "standard",
            "preset": "general_academic",
            "protected_terms": [],
        },
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{retry_task_id}").json()["status"] == "completed"

    meta = client.get(f"/api/result/{doc_id}").json()["meta"]["rewrite"]
    assert meta["preset"] == "general_academic"
    assert meta["protected_terms"] == []


def test_bulk_reject_endpoint_and_batch_retry(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _sample_upload(), _DOCX_MIME)},
    ).json()
    doc_id = upload["doc_id"]
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"

    rejected = client.post(f"/api/segments/{doc_id}/bulk", json={"action": "reject", "seg_ids": [0, 1]})
    assert rejected.status_code == 200
    assert rejected.json()["updated"] == 1
    assert rejected.json()["segments"][1]["accepted"] is False

    retry = client.post(
        f"/api/segments/{doc_id}/retry-batch",
        json={
            "seg_ids": [1],
            "language": "zh",
            "strength": "standard",
            "preset": "scientific_paper",
            "protected_terms": [],
        },
    )
    assert retry.status_code == 200
    assert client.get(f"/api/tasks/{retry.json()['task_id']}").json()["status"] == "completed"


def test_document_diagnostics_endpoint_after_upload(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["摘要", "综上所述，该机制具有重要意义。"]), _DOCX_MIME)},
    ).json()

    response = client.get(f"/api/documents/{upload['doc_id']}/diagnostics")

    assert response.status_code == 200
    body = response.json()
    assert body["doc_id"] == upload["doc_id"]
    assert body["segment_count"] == upload["segment_count"]
    assert "recommended_strength" in body
