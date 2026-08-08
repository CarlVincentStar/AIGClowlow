"""Task lifecycle mutators (v1.1).

Single home for the task-dict shape and status transitions. Tasks stay plain
dicts in the in-memory ``TASKS`` store (no new persistence); these helpers just
stop API/runner code from hand-writing lifecycle strings.

Lifecycle: ``queued`` -> ``processing`` -> ``completed`` /
``completed_with_errors`` / ``failed`` (terminal; see store.TERMINAL_TASK_STATUSES).
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from app.models.document import Segment


def create_task_record(task_id: str, doc_id: str, total: int) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "doc_id": doc_id,
        "status": "queued",
        "processed": 0,
        "total": total,
        "logs": [],
    }


def mark_task_processing(task: dict[str, Any]) -> None:
    task["status"] = "processing"
    task["started_at"] = time.time()


def mark_task_failed(task: dict[str, Any], exc: Exception | str) -> None:
    task["status"] = "failed"
    task["error"] = str(exc)
    task["finished_at"] = time.time()


def set_task_totals(task: dict[str, Any], skipped_count: int, target_count: int) -> None:
    task["total"] = skipped_count + target_count
    task["processed"] = skipped_count


def append_task_log(task: dict[str, Any], log: dict[str, Any]) -> None:
    task.setdefault("logs", []).append(log)


def increment_processed(task: dict[str, Any]) -> None:
    task["processed"] = int(task.get("processed", 0)) + 1


def mark_task_completed(task: dict[str, Any], run_segments: Iterable[Segment]) -> None:
    task["status"] = (
        "completed"
        if all(segment.status != "failed" for segment in run_segments)
        else "completed_with_errors"
    )
    task["finished_at"] = time.time()
