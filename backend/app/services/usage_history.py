"""v1.7 in-memory recent-task list + provider usage counters.

This is a deliberately lightweight, process-local snapshot (no database, no
accounts, no billing). It lets the UI show "what did I recently work on" and a
coarse "how much provider work happened" line. Everything here is metadata:
filenames, languages, segment counts, timestamps, and integer counters. It must
never store raw segment text, API keys, request bodies, or Authorization
headers.

Recent documents are capped to the last ``_MAX_HISTORY`` so memory stays bounded
on a long-running local session.
"""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.store import document_expires_at

_MAX_HISTORY = 20

# doc_id -> metadata dict (insertion order = recency, most recent last).
_DOCUMENTS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()

_USAGE: dict[str, int] = {
    "documents_uploaded": 0,
    "rewrite_tasks_started": 0,
    "provider_calls": 0,
    "candidate_calls": 0,
    "input_chars": 0,
    "output_chars": 0,
}


@dataclass
class TaskStartMetadataSnapshot:
    documents: OrderedDict[str, dict[str, Any]]
    rewrite_tasks_started: int


def snapshot_task_start_metadata() -> TaskStartMetadataSnapshot:
    """Capture the metadata touched by synchronous task-start registration."""
    return TaskStartMetadataSnapshot(
        documents=deepcopy(_DOCUMENTS),
        rewrite_tasks_started=_USAGE["rewrite_tasks_started"],
    )


def restore_task_start_metadata(snapshot: TaskStartMetadataSnapshot) -> None:
    """Roll back a task start whose enqueue setup did not complete."""
    _DOCUMENTS.clear()
    _DOCUMENTS.update(deepcopy(snapshot.documents))
    _USAGE["rewrite_tasks_started"] = snapshot.rewrite_tasks_started


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("history timestamps must include timezone information")
    return value.astimezone(timezone.utc)


def _estimate_words(chars: int) -> int:
    """Coarse word estimate from a character count.

    A blended factor (~1.6 chars/word) approximates mixed CJK + Latin academic
    text. This is a usage hint, not a precise tokenizer; it is never billed
    against and is always at least 1 when there was any input.
    """
    if chars <= 0:
        return 0
    return max(1, round(chars / 1.6))


def clear_usage_history() -> None:
    """Reset all counters and the recent-document list (used by tests)."""
    _DOCUMENTS.clear()
    for key in _USAGE:
        _USAGE[key] = 0


def record_document_uploaded(
    doc_id: str,
    filename: str,
    language: str,
    segment_count: int,
    editable_count: int,
    uploaded_at: datetime | None = None,
) -> None:
    now = _as_utc(uploaded_at) if uploaded_at is not None else _now_utc()
    entry = _DOCUMENTS.get(doc_id)
    if entry is None:
        entry = {"doc_id": doc_id, "created_at": now, "task_status": None}
        _DOCUMENTS[doc_id] = entry
    entry.update(
        {
            "filename": filename,
            "language": language,
            "segment_count": int(segment_count),
            "editable_count": int(editable_count),
            "updated_at": now,
        }
    )
    _DOCUMENTS.move_to_end(doc_id)
    while len(_DOCUMENTS) > _MAX_HISTORY:
        _DOCUMENTS.popitem(last=False)
    _USAGE["documents_uploaded"] += 1


def record_task_started(doc_id: str, task_id: str) -> None:
    entry = _DOCUMENTS.get(doc_id)
    if entry is not None:
        entry["task_status"] = "queued"
        entry["updated_at"] = _now_utc()
        _DOCUMENTS.move_to_end(doc_id)
    _USAGE["rewrite_tasks_started"] += 1


def record_task_status(doc_id: str, status: str | None) -> None:
    entry = _DOCUMENTS.get(doc_id)
    if entry is not None:
        entry["task_status"] = status
        entry["updated_at"] = _now_utc()
        _DOCUMENTS.move_to_end(doc_id)


def remove_history_item(doc_id: str) -> None:
    """Remove one document from the recent-task list after explicit/retention deletion.

    Usage counters are intentionally not decremented: they describe work already
    performed in the current backend process. The recent-task list is user-facing
    metadata and must follow document deletion.
    """
    _DOCUMENTS.pop(doc_id, None)


def record_provider_call(input_chars: int, output_chars: int, candidate_call: bool) -> None:
    """Record one actual provider invocation (one candidate call, not a segment)."""
    _USAGE["provider_calls"] += 1
    if candidate_call:
        _USAGE["candidate_calls"] += 1
    _USAGE["input_chars"] += max(0, int(input_chars))
    _USAGE["output_chars"] += max(0, int(output_chars))


def history_items(retention_hours: int) -> list[dict[str, Any]]:
    """Recent documents, most recent first, each annotated with its retention."""
    effective_retention_hours = max(int(retention_hours), 0)
    items: list[dict[str, Any]] = []
    for entry in reversed(_DOCUMENTS.values()):
        created_at = entry.get("created_at")
        expires_at = document_expires_at(entry["doc_id"], effective_retention_hours)
        if expires_at is None and isinstance(created_at, datetime):
            expires_at = created_at + timedelta(hours=effective_retention_hours)
        items.append(
            {
                "doc_id": entry["doc_id"],
                "filename": entry.get("filename", ""),
                "language": entry.get("language", "zh"),
                "segment_count": entry.get("segment_count", 0),
                "editable_count": entry.get("editable_count", 0),
                "task_status": entry.get("task_status"),
                "created_at": created_at,
                "updated_at": entry.get("updated_at", created_at),
                "expires_after_hours": effective_retention_hours,
                "expires_at": expires_at,
            }
        )
    return items


def usage_snapshot() -> dict[str, int]:
    return {
        "documents_uploaded": _USAGE["documents_uploaded"],
        "rewrite_tasks_started": _USAGE["rewrite_tasks_started"],
        "provider_calls": _USAGE["provider_calls"],
        "candidate_calls": _USAGE["candidate_calls"],
        "input_chars": _USAGE["input_chars"],
        "output_chars": _USAGE["output_chars"],
        "estimated_input_words": _estimate_words(_USAGE["input_chars"]),
    }
