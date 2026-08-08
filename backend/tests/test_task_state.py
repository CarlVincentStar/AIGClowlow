"""Tests for the v1.1 task lifecycle helpers."""


def test_create_task_record_shape():
    from app.services.task_state import create_task_record

    task = create_task_record("task-1", "doc-1", total=3)

    assert task == {
        "task_id": "task-1",
        "doc_id": "doc-1",
        "status": "queued",
        "processed": 0,
        "total": 3,
        "logs": [],
    }


def test_mark_task_failed_sets_terminal_error():
    from app.services.task_state import create_task_record, mark_task_failed

    task = create_task_record("task-1", "doc-1", total=3)
    mark_task_failed(task, RuntimeError("boom"))

    assert task["status"] == "failed"
    assert task["error"] == "boom"
    assert "finished_at" in task


def test_mark_task_completed_uses_run_segments_only():
    from app.models.document import Segment
    from app.services.task_state import create_task_record, mark_task_completed

    task = create_task_record("task-1", "doc-1", total=1)
    done = Segment(seg_id=1, type="paragraph", text="a", status="done")
    failed = Segment(seg_id=2, type="paragraph", text="b", status="failed")

    mark_task_completed(task, [done])
    assert task["status"] == "completed"

    mark_task_completed(task, [done, failed])
    assert task["status"] == "completed_with_errors"
