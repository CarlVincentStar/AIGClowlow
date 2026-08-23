"""Retention cleanup for the in-memory document/task stores.

``RETENTION_HOURS`` controls how long an upload, its source DOCX bytes, linked
terminal tasks, and recent-history entry are kept. A finished rewrite extends
the window from its completion time; an upload with no task expires from its
``uploaded_at`` time. Cleanup runs from three places so expired sensitive data
is reclaimed without depending on a new upload: at the start of ``/api/upload``,
on the ``/api/history`` and ``/api/usage`` read endpoints, and from a periodic
lifespan loop (``CLEANUP_INTERVAL_SECONDS``) so even a fully idle server
eventually purges expired items. Active (queued/processing) tasks are never
cleaned. Cleanup uses the same cached/runtime-overridable ``get_settings()``
source as upload and history, so one request cannot observe two conflicting
retention policies.
"""

import time
from datetime import datetime, timezone

from app.config import get_settings
from app.services.store import (
    TERMINAL_TASK_STATUSES,
    DocumentDeleteHookError,
    delete_document,
    delete_task,
    document_expires_at,
    has_active_tasks,
    list_documents,
    list_task_items,
)
from app.services.usage_history import remove_history_item


def cleanup_expired_items(now: float | None = None) -> None:
    settings = get_settings()
    current = time.time() if now is None else now
    current_utc = datetime.fromtimestamp(current, tz=timezone.utc)

    # Iterate over snapshots so deleting a document and its terminal tasks never
    # mutates the collection currently being traversed.
    for document in list_documents():
        doc_id = document.doc_id
        if has_active_tasks(doc_id):
            continue
        expires_at = document_expires_at(doc_id, settings.retention_hours)
        if expires_at is None or current_utc < expires_at:
            continue

        try:
            # Keep document deletion centralized so registered durable-artifact
            # and repository hooks run for every retention-driven deletion.
            delete_document(doc_id)
        except DocumentDeleteHookError:
            # Leave tasks/history and the document intact so a later sweep can
            # retry failed durable cleanup hooks.
            continue
        linked_terminal_task_ids = [
            task_id
            for task_id, task in list_task_items()
            if task.get("doc_id") == doc_id
            and task.get("status") in TERMINAL_TASK_STATUSES
        ]
        for task_id in linked_terminal_task_ids:
            delete_task(task_id)
        remove_history_item(doc_id)
