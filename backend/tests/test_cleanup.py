import time

from app.models.document import Document, Segment
from app.services.cleanup import cleanup_expired_items
from app.services.store import DOCUMENTS, TASKS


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
