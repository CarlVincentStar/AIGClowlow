import asyncio
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.agent.artifacts import AgentArtifactStore
from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.agent.repository import AgentRepository
from app.services.store import DocumentDeleteHookError
from app.config import update_runtime_settings
from app.main import _retention_cleanup_loop, app
from app.models.document import Document, Segment
from app.services.cleanup import cleanup_expired_items
from app.services.store import (
    DOCUMENT_SOURCES,
    DOCUMENTS,
    TASKS,
    delete_document_and_tasks,
    get_document,
    get_source_bytes,
    get_task,
    save_document,
    save_task,
)
from app.services.store import (
    clear_document_delete_hooks,
    register_document_delete_hook,
)
from app.services.usage_history import history_items, record_document_uploaded


def _seed_completed(finished_offset: float = -1.0):
    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-1"] = Document(
        doc_id="doc-1",
        filename="paper.txt",
        segments=[Segment(seg_id=0, type="paragraph", text="A")],
    )
    TASKS["task-1"] = {
        "task_id": "task-1",
        "doc_id": "doc-1",
        "status": "completed",
        "processed": 1,
        "total": 1,
        "finished_at": time.time() + finished_offset,
    }


def test_cleanup_removes_completed_documents_when_retention_zero(monkeypatch):
    _seed_completed()
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items()

    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS


def test_cleanup_removes_history_for_expired_documents(monkeypatch):
    _seed_completed()
    record_document_uploaded(
        doc_id="doc-1",
        filename="secret-expired.txt",
        language="zh",
        segment_count=1,
        editable_count=1,
    )
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items()

    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS
    assert all(item["doc_id"] != "doc-1" for item in history_items(retention_hours=0))


def test_cleanup_keeps_recent_documents_within_retention(monkeypatch):
    _seed_completed(finished_offset=-1.0)
    monkeypatch.setenv("RETENTION_HOURS", "1")

    cleanup_expired_items()

    # Finished one second ago, retention 1h -> still kept.
    assert "doc-1" in DOCUMENTS
    assert "task-1" in TASKS


def test_cleanup_removes_documents_past_retention(monkeypatch):
    _seed_completed(finished_offset=-2 * 3600)  # finished 2h ago
    monkeypatch.setenv("RETENTION_HOURS", "1")

    cleanup_expired_items()

    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS


def test_cleanup_removes_expired_source_docx_bytes(monkeypatch):
    """P2-5: source DOCX bytes (the original upload) must also be reclaimed."""
    _seed_completed()
    DOCUMENT_SOURCES["doc-1"] = b"PK\x03\x04 fake docx bytes"
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items()

    assert "doc-1" not in DOCUMENTS
    assert "doc-1" not in DOCUMENT_SOURCES


def test_history_read_endpoint_triggers_cleanup_without_upload(monkeypatch):
    """P2-5: reading /api/history reclaims expired data — no new upload needed."""
    _seed_completed()
    record_document_uploaded(
        doc_id="doc-1",
        filename="secret-expired.txt",
        language="zh",
        segment_count=1,
        editable_count=1,
    )
    monkeypatch.setenv("RETENTION_HOURS", "0")

    client = TestClient(app)
    resp = client.get("/api/history")

    assert resp.status_code == 200
    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS
    assert all(item["doc_id"] != "doc-1" for item in resp.json()["items"])


def test_usage_read_endpoint_triggers_cleanup_without_upload(monkeypatch):
    _seed_completed()
    monkeypatch.setenv("RETENTION_HOURS", "0")

    client = TestClient(app)
    assert client.get("/api/usage").status_code == 200
    assert "doc-1" not in DOCUMENTS


def test_periodic_cleanup_loop_runs_without_upload(monkeypatch):
    """P2-5: the lifespan loop sweeps expired items even when fully idle."""
    _seed_completed()  # finished ~1s ago
    monkeypatch.setenv("RETENTION_HOURS", "0")

    async def drive():
        task = asyncio.create_task(_retention_cleanup_loop(0.01))
        # Let a few iterations run, then stop the loop.
        for _ in range(50):
            await asyncio.sleep(0.01)
            if "doc-1" not in DOCUMENTS:
                break
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(drive())
    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS


def test_cleanup_keeps_unfinished_tasks(monkeypatch):
    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-2"] = Document(doc_id="doc-2", filename="p.txt", segments=[])
    TASKS["task-2"] = {
        "task_id": "task-2",
        "doc_id": "doc-2",
        "status": "processing",
        "processed": 0,
        "total": 1,
    }
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items()

    assert "doc-2" in DOCUMENTS
    assert "task-2" in TASKS


def test_cleanup_removes_orphan_upload_source_and_history_when_retention_zero(
    monkeypatch,
):
    monkeypatch.setenv("RETENTION_HOURS", "0")
    source = BytesIO()
    source_document = DocxDocument()
    source_document.add_paragraph("Sensitive orphan upload")
    source_document.save(source)
    source.seek(0)
    client = TestClient(app)
    upload = client.post(
        "/api/upload",
        files={
            "file": (
                "orphan.docx",
                source,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload.status_code == 200
    doc_id = upload.json()["doc_id"]
    assert get_document(doc_id) is not None
    assert get_source_bytes(doc_id) is not None

    cleanup_expired_items(now=time.time() + 1)

    assert get_document(doc_id) is None
    assert get_source_bytes(doc_id) is None
    assert all(
        item["doc_id"] != doc_id
        for item in history_items(retention_hours=0)
    )


def test_cleanup_skips_document_and_linked_terminal_task_when_task_is_active(
    monkeypatch,
):
    uploaded_at = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    document = Document(
        doc_id="active-doc",
        filename="active.docx",
        uploaded_at=uploaded_at,
    )
    save_document(document, source_bytes=b"sensitive source bytes")
    save_task(
        "finished-task",
        {
            "task_id": "finished-task",
            "doc_id": document.doc_id,
            "status": "completed",
            "finished_at": uploaded_at.timestamp(),
        },
    )
    save_task(
        "queued-task",
        {
            "task_id": "queued-task",
            "doc_id": document.doc_id,
            "status": "queued",
        },
    )
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items(now=uploaded_at.timestamp())

    assert get_document(document.doc_id) is document
    assert get_source_bytes(document.doc_id) == b"sensitive source bytes"
    assert get_task("queued-task") is not None
    assert get_task("finished-task") is not None


def test_cleanup_uses_uploaded_at_at_nonzero_retention_boundary(monkeypatch):
    uploaded_at = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    document = Document(
        doc_id="boundary-doc",
        filename="boundary.txt",
        uploaded_at=uploaded_at,
    )
    save_document(document)
    monkeypatch.setenv("RETENTION_HOURS", "1")

    cleanup_expired_items(now=(uploaded_at + timedelta(hours=1, microseconds=-1)).timestamp())
    assert get_document(document.doc_id) is document

    cleanup_expired_items(now=(uploaded_at + timedelta(hours=1)).timestamp())
    assert get_document(document.doc_id) is None


def test_cleanup_uses_runtime_retention_override(monkeypatch):
    monkeypatch.setenv("RETENTION_HOURS", "1")
    update_runtime_settings(retention_hours=0)
    uploaded_at = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    document = Document(
        doc_id="runtime-override-doc",
        filename="runtime-override.txt",
        uploaded_at=uploaded_at,
    )
    save_document(document)

    cleanup_expired_items(now=uploaded_at.timestamp())

    assert get_document(document.doc_id) is None


def test_cleanup_deletes_terminal_task_by_authoritative_storage_key(monkeypatch):
    uploaded_at = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    document = Document(
        doc_id="storage-key-cleanup-doc",
        filename="storage-key.txt",
        uploaded_at=uploaded_at,
    )
    save_document(document)
    save_task(
        "storage-key",
        {
            "task_id": "payload-id",
            "doc_id": document.doc_id,
            "status": "completed",
            "finished_at": uploaded_at.timestamp(),
        },
    )
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items(now=uploaded_at.timestamp())

    assert get_task("storage-key") is None


def test_delete_document_and_tasks_uses_authoritative_task_storage_key():
    document = Document(doc_id="storage-key-delete-doc", filename="storage-key.txt")
    save_document(document)
    save_task(
        "storage-key",
        {
            "task_id": "payload-id",
            "doc_id": document.doc_id,
            "status": "completed",
        },
    )

    deleted, tasks_deleted = delete_document_and_tasks(document.doc_id)

    assert deleted is True
    assert tasks_deleted == 1
    assert get_task("storage-key") is None


def test_cleanup_invokes_artifact_delete_hook_for_expired_document(tmp_path, monkeypatch):
    uploaded_at = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    document = Document(doc_id="artifact-cleanup-doc", filename="paper.txt", uploaded_at=uploaded_at)
    artifact_store = AgentArtifactStore(tmp_path / "artifacts")
    artifact_store.save(document, source_bytes=b"private")
    register_document_delete_hook(artifact_store.delete)
    save_document(document)
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items(now=uploaded_at.timestamp())

    assert not artifact_store.document_dir(document.doc_id).exists()


def test_document_delete_hooks_dedupe_and_notify_repository_and_artifacts(tmp_path):
    document = Document(doc_id="hook-doc", filename="paper.txt")
    artifact_store = AgentArtifactStore(tmp_path / "artifacts")
    artifact_store.save(document)
    repository = AgentRepository(tmp_path / "agent.sqlite3")
    repository.initialize()
    base_time = datetime.now(timezone.utc)
    repository.create_run(
        AgentRunSnapshot(
            run_id="hook-run",
            doc_id=document.doc_id,
            goal="persist safely",
            constraints={"language": "zh", "strength": "standard", "authorized_editable_ids": [1]},
            budget={"max_provider_calls": 3},
            planner="deterministic",
            created_at=base_time,
            updated_at=base_time,
        )
    )
    repository.append_event(
        AgentEvent(
            run_id="hook-run",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="run created",
            created_at=base_time,
        ),
        expected_version=0,
    )
    repository.append_event(
        AgentEvent(
            run_id="hook-run",
            sequence=2,
            step_id="step-2",
            event_type="checkpoint.requested",
            summary="checkpoint requested",
            payload={
                "checkpoint_id": "cp-hook",
                "kind": "review",
                "reason": "Need review",
                "allowed_resolutions": ["approve"],
            },
            created_at=base_time + timedelta(seconds=1),
        ),
        expected_version=1,
    )
    callbacks = []

    def deletion_coordinator(doc_id):
        artifact_deleted = artifact_store.delete(doc_id)
        repository_deleted = repository.delete_run_links_for_document(doc_id)
        callbacks.append((doc_id, artifact_deleted, repository_deleted))

    register_document_delete_hook(deletion_coordinator)
    register_document_delete_hook(deletion_coordinator)
    save_document(document)

    assert delete_document_and_tasks(document.doc_id) == (True, 0)
    assert callbacks == [(document.doc_id, True, 1)]
    assert repository.get_run("hook-run") is None
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        assert connection.execute("select count(*) from agent_runs").fetchone()[0] == 0
        assert connection.execute("select count(*) from agent_events").fetchone()[0] == 0
        assert connection.execute("select count(*) from agent_checkpoints").fetchone()[0] == 0
    assert not artifact_store.document_dir(document.doc_id).exists()
    clear_document_delete_hooks()


def test_delete_document_runs_all_hooks_and_retains_memory_on_failure():
    document = Document(doc_id="failing-hook-doc", filename="paper.txt")
    save_document(document, source_bytes=b"source")
    called = []

    def first_hook(doc_id):
        called.append(("first", doc_id))
        raise RuntimeError("secret hook failure")

    def second_hook(doc_id):
        called.append(("second", doc_id))

    register_document_delete_hook(first_hook)
    register_document_delete_hook(second_hook)

    with pytest.raises(DocumentDeleteHookError) as error:
        delete_document_and_tasks(document.doc_id)

    assert called == [("first", document.doc_id), ("second", document.doc_id)]
    assert error.value.error_count == 1
    assert "secret hook failure" not in str(error.value)
    assert get_document(document.doc_id) is document
    assert get_source_bytes(document.doc_id) == b"source"


def test_delete_document_reports_second_hook_failure_after_all_hooks_run():
    document = Document(doc_id="second-failing-hook-doc", filename="paper.txt")
    save_document(document)
    called = []

    def first_hook(doc_id):
        called.append("first")

    def second_hook(doc_id):
        called.append("second")
        raise ValueError("another hidden failure")

    def third_hook(doc_id):
        called.append("third")

    register_document_delete_hook(first_hook)
    register_document_delete_hook(second_hook)
    register_document_delete_hook(third_hook)
    with pytest.raises(DocumentDeleteHookError) as error:
        delete_document_and_tasks(document.doc_id)

    assert called == ["first", "second", "third"]
    assert error.value.error_count == 1
    assert "another hidden failure" not in str(error.value)
    assert get_document(document.doc_id) is document


def test_cleanup_continues_after_hook_failure_and_retry_succeeds(monkeypatch):
    failed = Document(doc_id="cleanup-failed-hook", filename="failed.txt")
    other = Document(doc_id="cleanup-other", filename="other.txt")
    save_document(failed)
    save_document(other)
    save_task("failed-task", {"task_id": "failed-task", "doc_id": failed.doc_id, "status": "completed", "finished_at": time.time() - 2})
    save_task("other-task", {"task_id": "other-task", "doc_id": other.doc_id, "status": "completed", "finished_at": time.time() - 2})

    def failing_hook(doc_id):
        if doc_id == failed.doc_id:
            raise RuntimeError("hidden failure")

    register_document_delete_hook(failing_hook)
    monkeypatch.setenv("RETENTION_HOURS", "0")
    cleanup_expired_items()

    assert get_document(failed.doc_id) is failed
    assert get_task("failed-task") is not None
    assert get_document(other.doc_id) is None
    assert get_task("other-task") is None

    clear_document_delete_hooks()
    cleanup_expired_items()
    assert get_document(failed.doc_id) is None
