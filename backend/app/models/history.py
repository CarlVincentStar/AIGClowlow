"""v1.7 lightweight recent-task and usage response models.

These are an in-memory, non-secret snapshot: which documents were recently
worked on and a coarse count of provider activity for the current backend
process. They never carry raw segment text, API keys, request bodies, or
Authorization headers.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class HistoryItem(BaseModel):
    doc_id: str
    filename: str
    language: str
    segment_count: int
    editable_count: int
    task_status: str | None = None
    created_at: datetime
    updated_at: datetime
    expires_after_hours: int
    expires_at: datetime | None = None


class HistoryResponse(BaseModel):
    items: list[HistoryItem] = Field(default_factory=list)


class UsageSnapshot(BaseModel):
    documents_uploaded: int
    rewrite_tasks_started: int
    provider_calls: int
    candidate_calls: int
    input_chars: int
    output_chars: int
    estimated_input_words: int
