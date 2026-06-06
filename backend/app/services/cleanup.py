"""Retention cleanup for the in-memory document/task stores.

``RETENTION_HOURS`` controls how long a finished task (and its document) is kept
after completion. Cleanup is opportunistic: it runs at the start of ``/api/upload``
so the next user activity reclaims memory for items whose retention window has
passed. A fresh ``Settings()`` is read each call so the value can be changed via
environment without depending on the process-wide settings cache.
"""

import time

from app.config import Settings
from app.services.store import DOCUMENTS, TASKS

TERMINAL_STATUSES = {"completed", "completed_with_errors", "failed"}


def cleanup_expired_items(now: float | None = None) -> None:
    settings = Settings()
    current = time.time() if now is None else now
    retention_seconds = max(settings.retention_hours, 0) * 3600

    expired_doc_ids: set[str] = set()
    for task_id, task in list(TASKS.items()):
        if task.get("status") not in TERMINAL_STATUSES:
            continue
        finished_at = task.get("finished_at")
        if finished_at is None:
            continue
        if retention_seconds == 0 or current - finished_at >= retention_seconds:
            doc_id = task.get("doc_id")
            if doc_id is not None:
                expired_doc_ids.add(doc_id)
            TASKS.pop(task_id, None)

    # Only drop a document if no remaining task still references it.
    referenced = {task.get("doc_id") for task in TASKS.values()}
    for doc_id in expired_doc_ids:
        if doc_id not in referenced:
            DOCUMENTS.pop(doc_id, None)
