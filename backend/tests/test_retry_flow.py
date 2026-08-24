import asyncio
from collections import Counter
from io import BytesIO

import pytest
from docx import Document as DocxDocument
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from app.main import app
from app.models.document import QualityReport
from app.models.provider import RewriteResult
from app.services.store import get_active_task_for_document, get_document, list_tasks
from app.services.usage_history import history_items, usage_snapshot


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def _prime_accepted_segment(doc_id: str, seg_id: int = 0):
    document = get_document(doc_id)
    assert document is not None
    segment = next(item for item in document.segments if item.seg_id == seg_id)
    segment.rewritten = f"旧改写:{segment.text}"
    segment.status = "done"
    segment.error = None
    segment.accepted = True
    segment.quality_report = QualityReport(
        action="pass",
        overall_score=95,
        changed_ratio=0.2,
        attempts=1,
        issues=[],
    )
    return document


def _assert_enqueue_failure_rolled_back(doc_id: str, before_segments, before_history, before_usage):
    document = get_document(doc_id)
    assert document is not None
    assert [segment.model_dump() for segment in document.segments] == before_segments
    assert get_active_task_for_document(doc_id) is None
    assert list_tasks() == []
    assert history_items(1) == before_history
    assert usage_snapshot() == before_usage


def test_full_rewrite_save_failure_restores_accepted_result_and_leaves_no_task(monkeypatch):
    client = TestClient(app)
    doc_id = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["甲段", "乙段"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()["doc_id"]
    document = _prime_accepted_segment(doc_id)
    before_segments = [segment.model_dump() for segment in document.segments]
    before_history = history_items(1)
    before_usage = usage_snapshot()

    def fail_save_task(task_id, task):
        raise RuntimeError("save task failed")

    monkeypatch.setattr("app.routers.api.save_task", fail_save_task)
    with pytest.raises(RuntimeError, match="save task failed"):
        client.post(
            "/api/rewrite",
            json={
                "doc_id": doc_id,
                "language": "zh",
                "strength": "standard",
                "protected_seg_ids": [],
            },
        )

    _assert_enqueue_failure_rolled_back(doc_id, before_segments, before_history, before_usage)


def test_single_retry_save_failure_restores_accepted_result_and_leaves_no_task(monkeypatch):
    client = TestClient(app)
    doc_id = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["甲段", "乙段"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()["doc_id"]
    document = _prime_accepted_segment(doc_id)
    before_segments = [segment.model_dump() for segment in document.segments]
    before_history = history_items(1)
    before_usage = usage_snapshot()

    def fail_save_task(task_id, task):
        raise RuntimeError("save task failed")

    monkeypatch.setattr("app.routers.api.save_task", fail_save_task)
    with pytest.raises(RuntimeError, match="save task failed"):
        client.post(
            f"/api/segments/{doc_id}/0/retry",
            json={"language": "zh", "strength": "standard"},
        )

    _assert_enqueue_failure_rolled_back(doc_id, before_segments, before_history, before_usage)


def test_enqueue_background_registration_failure_removes_partial_task_and_history(monkeypatch):
    client = TestClient(app)
    doc_id = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["甲段", "乙段"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()["doc_id"]
    document = _prime_accepted_segment(doc_id)
    before_segments = [segment.model_dump() for segment in document.segments]
    before_history = history_items(1)
    before_usage = usage_snapshot()

    def fail_add_task(self, func, *args, **kwargs):
        raise RuntimeError("background registration failed")

    monkeypatch.setattr(BackgroundTasks, "add_task", fail_add_task)
    with pytest.raises(RuntimeError, match="background registration failed"):
        client.post(
            f"/api/segments/{doc_id}/retry-batch",
            json={"seg_ids": [0], "language": "zh", "strength": "standard"},
        )

    _assert_enqueue_failure_rolled_back(doc_id, before_segments, before_history, before_usage)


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


def test_retry_batch_deduplicates_segment_ids_and_ignores_unknown_ids(monkeypatch):
    calls = []

    class Provider:
        async def rewrite(self, text, language, strength, options):
            calls.append(options["seg_id"])
            return RewriteResult(rewritten_text=f"batch-ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["第一段", "第二段", "第三段"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()
    doc_id = upload["doc_id"]

    retry = client.post(
        f"/api/segments/{doc_id}/retry-batch",
        json={
            "seg_ids": [1, 1, 999, 2, 2],
            "language": "zh",
            "strength": "standard",
            "preset": "scientific_paper",
            "protected_terms": [],
        },
    )

    assert retry.status_code == 200
    task = client.get(f"/api/tasks/{retry.json()['task_id']}").json()
    result = client.get(f"/api/result/{doc_id}").json()
    by_id = {segment["seg_id"]: segment for segment in result["segments"]}

    assert task["status"] == "completed"
    assert task["total"] == 2
    assert task["processed"] == 2
    assert Counter(calls) == Counter({1: 1, 2: 1})
    assert by_id[1]["rewritten"] == "batch-ok:第二段"
    assert by_id[2]["rewritten"] == "batch-ok:第三段"


def test_retry_clears_stale_accepted_flag(monkeypatch):
    """v1.0 F-14: a retried segment must drop its previous accepted/rejected
    mark — the new rewrite has not been reviewed yet. A stale accepted=True
    falsely shows "已接受" for unreviewed text; a stale accepted=False (after
    the F-5 fix) permanently excludes the segment from accept-all AND exports
    the new rewrite while the UI claims the original was kept."""

    class Provider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=f"新改写:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["甲段", "乙段"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    ).json()
    doc_id = upload["doc_id"]
    client.post(
        "/api/rewrite",
        json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
    )

    # Case 1: accepted=True then retry -> accepted must reset to None.
    assert client.post(
        f"/api/segments/{doc_id}/0",
        json={"rewritten": "用户接受的文本", "accepted": True},
    ).status_code == 200
    client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard"},
    )
    seg0 = client.get(f"/api/result/{doc_id}").json()["segments"][0]
    assert seg0["status"] == "done"
    assert seg0["accepted"] is None, "retry must clear stale accepted=True"
    assert seg0["rewritten"] == "新改写:甲段"

    # Case 2: rejected then retry -> accepted resets, accept-all can include it again.
    assert client.post(
        f"/api/segments/{doc_id}/1",
        json={"rewritten": "", "accepted": False},
    ).status_code == 200
    client.post(
        f"/api/segments/{doc_id}/1/retry",
        json={"language": "zh", "strength": "standard"},
    )
    seg1 = client.get(f"/api/result/{doc_id}").json()["segments"][1]
    assert seg1["accepted"] is None, "retry must clear stale accepted=False"
    assert seg1["rewritten"] == "新改写:乙段"

    accepted = client.post(f"/api/segments/{doc_id}/accept-all").json()
    by_id = {s["seg_id"]: s for s in accepted["segments"]}
    assert by_id[1]["accepted"] is True, "retried segment must be bulk-acceptable again"


def test_queued_retry_invalidates_old_acceptance_and_blocks_every_write_until_new_result(monkeypatch):
    class Provider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=f"新改写:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "paper.docx",
                _docx_bytes(["甲段", "乙段", "保护段"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    ).json()
    doc_id = upload["doc_id"]

    initial = client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [2],
        },
    )
    assert initial.status_code == 200
    before = client.get(f"/api/result/{doc_id}").json()
    target_before = before["segments"][0]
    untouched_before = before["segments"][1]
    protected_before = before["segments"][2]
    assert target_before["quality_report"] is not None

    accepted = client.post(
        f"/api/segments/{doc_id}/0",
        json={"rewritten": target_before["rewritten"], "accepted": True},
    )
    assert accepted.status_code == 200

    captured_background_tasks = []

    def capture_background_task(self, func, *args, **kwargs):
        captured_background_tasks.append((func, args, kwargs))

    monkeypatch.setattr(BackgroundTasks, "add_task", capture_background_task)
    retry = client.post(
        f"/api/segments/{doc_id}/0/retry",
        json={"language": "zh", "strength": "standard"},
    )
    assert retry.status_code == 200
    task_id = retry.json()["task_id"]

    queued_task = client.get(f"/api/tasks/{task_id}").json()
    queued_result = client.get(f"/api/result/{doc_id}").json()
    target_queued = queued_result["segments"][0]
    assert queued_task["status"] == "queued"
    assert target_queued["status"] == "pending"
    assert target_queued["rewritten"] is None
    assert target_queued["quality_report"] is None
    assert target_queued["error"] is None
    assert target_queued["accepted"] is None
    assert queued_result["segments"][1] == untouched_before
    assert queued_result["segments"][2] == protected_before

    blocked_requests = [
        ("post", f"/api/segments/{doc_id}/0", {"rewritten": "stale edit", "accepted": True}),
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
    expected_detail = {
        "code": "active_task",
        "message": "Document has an active rewrite task.",
        "active_task_id": task_id,
        "active_kind": "legacy_task",
    }
    for method, path, body in blocked_requests:
        response = client.request(method, path, json=body)
        assert response.status_code == 409
        assert response.json()["detail"] == expected_detail

    read_paths = [
        f"/api/tasks/{task_id}",
        f"/api/result/{doc_id}",
        f"/api/result/{doc_id}/summary",
        f"/api/result/{doc_id}/evaluation",
        f"/api/documents/{doc_id}/diagnostics",
        f"/api/documents/{doc_id}/active-task",
    ]
    for path in read_paths:
        assert client.get(path).status_code == 200

    assert len(captured_background_tasks) == 1
    func, args, kwargs = captured_background_tasks[0]
    asyncio.run(func(*args, **kwargs))

    completed = client.get(f"/api/result/{doc_id}").json()["segments"][0]
    assert completed["status"] == "done"
    assert completed["rewritten"] == "新改写:甲段"
    assert completed["accepted"] is None
