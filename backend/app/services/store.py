from datetime import datetime, timedelta, timezone
from typing import Callable

from app.models.document import Document


DOCUMENTS: dict[str, Document] = {}
TASKS: dict[str, dict] = {}
# Original uploaded DOCX bytes, keyed by doc_id. Used to rebuild exports from the
# source Word package instead of synthesizing an empty document (which would lose
# styles, formulas, images, headers/footers, and table formatting).
DOCUMENT_SOURCES: dict[str, bytes] = {}
_DOCUMENT_DELETE_HOOKS: list[Callable[[str], None]] = []
_ACTIVE_AGENT_RUN_LOOKUP: Callable[[str], str | None] | None = None


class DocumentDeleteHookError(Exception):
    """Bounded failure raised after all document deletion hooks were attempted."""

    def __init__(self, error_count: int, error_types: tuple[str, ...]):
        self.error_count = error_count
        self.error_types = error_types
        super().__init__(f"document deletion hooks failed ({error_count} hook(s))")

# Task lifecycle: a task is "active" until it reaches a terminal status.
ACTIVE_TASK_STATUSES = frozenset({"queued", "processing"})
TERMINAL_TASK_STATUSES = frozenset({"completed", "completed_with_errors", "failed"})


def get_document(doc_id: str) -> Document | None:
    return DOCUMENTS.get(doc_id)


def list_documents() -> list[Document]:
    """Return a stable snapshot of the documents currently in memory."""
    return list(DOCUMENTS.values())


def save_document(document: Document, source_bytes: bytes | None = None) -> None:
    DOCUMENTS[document.doc_id] = document
    if source_bytes is not None:
        DOCUMENT_SOURCES[document.doc_id] = source_bytes


def get_source_bytes(doc_id: str) -> bytes | None:
    return DOCUMENT_SOURCES.get(doc_id)


def get_task(task_id: str) -> dict | None:
    return TASKS.get(task_id)


def list_tasks() -> list[dict]:
    """Return a stable snapshot of the task records currently in memory."""
    return list(TASKS.values())


def list_task_items() -> list[tuple[str, dict]]:
    """Return task storage keys with records as a stable deletion snapshot."""
    return list(TASKS.items())


def save_task(task_id: str, task: dict) -> None:
    TASKS[task_id] = task


def delete_task(task_id: str) -> bool:
    return TASKS.pop(task_id, None) is not None


def delete_document(doc_id: str) -> bool:
    """Delete a document and its source bytes, leaving task policy to callers."""
    existed = doc_id in DOCUMENTS
    error_count = 0
    error_types: list[str] = []
    for hook in tuple(_DOCUMENT_DELETE_HOOKS):
        try:
            hook(doc_id)
        except Exception as exc:
            error_count += 1
            error_type = type(exc).__name__
            if error_type not in error_types and len(error_types) < 8:
                error_types.append(error_type)
    if error_count:
        raise DocumentDeleteHookError(error_count, tuple(error_types))
    DOCUMENTS.pop(doc_id, None)
    DOCUMENT_SOURCES.pop(doc_id, None)
    return existed


def register_document_delete_hook(hook: Callable[[str], None]) -> None:
    """Register one idempotent deletion coordinator for a document.

    Task9 must register a single coordinator that records durable intent and
    performs artifact plus repository cleanup transactionally at its own layer;
    generic independent destructive hooks are only a compatibility seam.
    """
    if not callable(hook):
        raise TypeError("document delete hook must be callable")
    if hook not in _DOCUMENT_DELETE_HOOKS:
        _DOCUMENT_DELETE_HOOKS.append(hook)


def clear_document_delete_hooks() -> None:
    _DOCUMENT_DELETE_HOOKS.clear()


def register_active_agent_lookup(lookup: Callable[[str], str | None]) -> None:
    """Register the agent-runtime lookup used by the shared active-work guard."""
    global _ACTIVE_AGENT_RUN_LOOKUP
    if not callable(lookup):
        raise TypeError("active agent lookup must be callable")
    _ACTIVE_AGENT_RUN_LOOKUP = lookup


def clear_active_agent_lookup() -> None:
    global _ACTIVE_AGENT_RUN_LOOKUP
    _ACTIVE_AGENT_RUN_LOOKUP = None


def clear_store() -> None:
    """Clear all in-memory persistence collections (used by test isolation)."""
    DOCUMENTS.clear()
    DOCUMENT_SOURCES.clear()
    TASKS.clear()


def document_expires_at(doc_id: str, retention_hours: int) -> datetime | None:
    """Return the document's absolute UTC expiry using the cleanup clock source.

    A terminal rewrite extends retention from the most recent valid
    ``finished_at`` timestamp. Documents that never started a task expire from
    their upload timestamp.
    """
    document = get_document(doc_id)
    if document is None:
        return None

    terminal_finished_at = [
        float(task["finished_at"])
        for task in list_tasks()
        if task.get("doc_id") == doc_id
        and task.get("status") in TERMINAL_TASK_STATUSES
        and isinstance(task.get("finished_at"), (int, float))
    ]
    anchor = document.uploaded_at
    if terminal_finished_at:
        anchor = datetime.fromtimestamp(max(terminal_finished_at), tz=timezone.utc)
    return anchor + timedelta(hours=max(int(retention_hours), 0))


def get_active_work_for_document(doc_id: str) -> tuple[str, str] | None:
    """Return ``(kind, id)`` for an active legacy task or agent run."""
    task_id = get_active_task_for_document(doc_id)
    if task_id is not None:
        return "legacy_task", task_id
    lookup = _ACTIVE_AGENT_RUN_LOOKUP
    if lookup is None:
        from app.agent.dependencies import get_agent_repository

        run = get_agent_repository().find_active_run_for_document(doc_id)
        return ("agent_run", run.run_id) if run is not None else None
    run_id = lookup(doc_id)
    return ("agent_run", run_id) if run_id else None


def get_active_task_for_document(doc_id: str) -> str | None:
    """Return the id of an active (queued/processing) task for this document.

    Two background tasks must never run against the same in-memory ``Document``
    at once: they would both mutate the same segment objects and the same
    ``document.meta["rewrite"]``, so the last writer would silently clobber the
    other and the final document might not reflect the user's last action.
    Callers that start a rewrite/retry use this to reject a second task while one
    is still active. Returns the first active task id found, or ``None``.
    """
    for task_id, task in TASKS.items():
        if (
            task.get("doc_id") == doc_id
            and task.get("status") in ACTIVE_TASK_STATUSES
        ):
            return task_id
    return None


def has_active_tasks(doc_id: str) -> bool:
    """Return True if the document has any non-terminal (queued/processing) task.

    Deleting a document while a rewrite task is still running would let the
    background ``task_runner`` keep mutating a document that no longer exists,
    so callers must refuse deletion while any task is active.
    """
    return get_active_task_for_document(doc_id) is not None


def delete_document_and_tasks(doc_id: str) -> tuple[bool, int]:
    """Delete one document and every task that references it."""
    existed = delete_document(doc_id)
    linked_task_ids = [
        task_id
        for task_id, task in list_task_items()
        if task.get("doc_id") == doc_id
    ]
    for task_id in linked_task_ids:
        delete_task(task_id)
    return existed, len(linked_task_ids)
