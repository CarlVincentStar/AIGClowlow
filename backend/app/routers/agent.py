"""Recoverable document-level agent run API."""

from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.dependencies import (
    get_agent_repository,
    get_agent_runner,
    get_artifact_store,
)
from app.agent.domain import AgentEvent, AgentRunSnapshot, RunBudget, RunConstraints
from app.agent.redaction import redact_event_payload
from app.agent.repository import ActiveRunConflict
from app.agent.runner import CHECKPOINT_RESOLUTIONS, TERMINAL_STATUSES
from app.config import get_settings
from app.models.document import Document
from app.models.rewrite import RewriteOptionsPayload
from app.services.store import (
    get_active_work_for_document,
    get_document,
    get_source_bytes,
)
from app.services.style_controls import build_style_prompt


router = APIRouter(prefix="/api/agent", tags=["agent"])

_TERMINAL_EVENTS = frozenset(
    {
        "run.cancelled",
        "run.completed",
        "run.completed_with_errors",
        "run.failed",
    }
)


class AgentRunCreateRequest(RewriteOptionsPayload):
    doc_id: str
    goal: str = Field(min_length=1, max_length=1000)
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    protected_seg_ids: list[int] = Field(default_factory=list)


class AgentRunResponse(BaseModel):
    run_id: str
    doc_id: str
    goal: str
    status: str
    planner: str
    planner_model: str | None = None
    version: int
    last_sequence: int
    plan_revision: int
    current_step_id: str | None = None
    terminal_reason: str | None = None
    pause_requested: bool
    cancel_requested: bool
    budget: dict[str, Any]
    usage: dict[str, Any]
    constraints: dict[str, Any]
    open_checkpoint: dict[str, Any] | None = None
    created_at: str
    updated_at: str

    @classmethod
    def from_snapshot(cls, snapshot: AgentRunSnapshot) -> "AgentRunResponse":
        return cls(
            run_id=snapshot.run_id,
            doc_id=snapshot.doc_id,
            goal=snapshot.goal,
            status=snapshot.status,
            planner=snapshot.planner,
            planner_model=snapshot.planner_model,
            version=snapshot.version,
            last_sequence=snapshot.last_sequence,
            plan_revision=snapshot.plan_revision,
            current_step_id=snapshot.current_step_id,
            terminal_reason=snapshot.terminal_reason,
            pause_requested=snapshot.pause_requested,
            cancel_requested=snapshot.cancel_requested,
            budget=snapshot.budget.model_dump(mode="json"),
            usage=snapshot.usage.model_dump(mode="json"),
            constraints=snapshot.constraints.model_dump(mode="json"),
            open_checkpoint=(
                snapshot.open_checkpoint.model_dump(mode="json")
                if snapshot.open_checkpoint is not None
                else None
            ),
            created_at=snapshot.created_at.isoformat(),
            updated_at=snapshot.updated_at.isoformat(),
        )


class AgentEventPage(BaseModel):
    events: list[dict[str, Any]]
    next_cursor: int


class CheckpointResolutionRequest(BaseModel):
    resolution: str


class CheckpointResolutionResponse(AgentRunResponse):
    pass


def _require_runtime() -> None:
    if not get_settings().agent_runtime_enabled:
        raise HTTPException(status_code=503, detail="Agent runtime is disabled.")


def _require_document(doc_id: str) -> Document:
    document = get_document(doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


def _require_run(run_id: str) -> AgentRunSnapshot:
    run = get_agent_repository().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found.")
    return run


def _ensure_idle_document(doc_id: str) -> None:
    from app.routers.api import _ensure_no_active_task

    _ensure_no_active_task(doc_id)


def _frozen_candidate_count(language: str, strength: str) -> int:
    settings = get_settings()
    if language != "zh" or strength == "light":
        return 1
    if strength == "strong":
        return settings.rewrite_candidates_strong
    return settings.rewrite_candidates_standard


def _frozen_scope(document: Document, protected_seg_ids: list[int]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    known_ids = {segment.seg_id for segment in document.segments}
    unknown = [seg_id for seg_id in protected_seg_ids if seg_id not in known_ids]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail="protected_seg_ids must refer to parsed document segments.",
        )
    requested = set(protected_seg_ids)
    protected = tuple(
        segment.seg_id
        for segment in document.segments
        if segment.protected or segment.seg_id in requested
    )
    editable = tuple(
        segment.seg_id
        for segment in document.segments
        if segment.seg_id not in set(protected)
    )
    return protected, editable


def _public_event(event: AgentEvent) -> dict[str, Any]:
    payload, status = redact_event_payload(event.payload)
    data = event.model_dump(mode="json")
    data["payload"] = payload
    data["redaction_status"] = status
    return data


def _create_frozen_run(document: Document, request: AgentRunCreateRequest) -> AgentRunSnapshot:
    settings = get_settings()
    protected, editable = _frozen_scope(document, request.protected_seg_ids)
    candidate_count = _frozen_candidate_count(request.language, request.strength)
    max_provider_calls = min(5000, max(1, len(editable) * candidate_count * 2))
    return AgentRunSnapshot(
        run_id=uuid.uuid4().hex,
        doc_id=document.doc_id,
        goal=request.goal,
        status="queued",
        planner=settings.agent_planner,
        planner_model=settings.agent_planner_model or None,
        constraints=RunConstraints(
            language=request.language,
            strength=request.strength,
            candidate_count=candidate_count,
            preset=request.preset,
            protected_terms=tuple(request.protected_terms),
            protected_seg_ids=protected,
            authorized_editable_ids=editable,
            style_profile=request.style_profile,
            change_density=request.change_density,
            style_sample_configured=bool(request.style_sample),
        ),
        budget=RunBudget(
            max_steps=settings.agent_max_steps,
            max_planner_calls=settings.agent_max_planner_calls,
            max_replans=settings.agent_max_replans,
            max_no_progress=settings.agent_max_no_progress,
            max_wall_seconds=settings.agent_max_wall_seconds,
            max_provider_calls=max_provider_calls,
        ),
    )


async def _run_until_blocked(run_id: str) -> None:
    try:
        await get_agent_runner().run_until_blocked(run_id)
    except Exception:
        return


@router.post("/runs", response_model=AgentRunResponse, status_code=202)
async def create_agent_run(
    request: AgentRunCreateRequest,
    background_tasks: BackgroundTasks,
):
    _require_runtime()
    document = _require_document(request.doc_id)
    _ensure_idle_document(request.doc_id)
    run = _create_frozen_run(document, request)
    get_artifact_store().save(document, get_source_bytes(document.doc_id))
    style_prompt = build_style_prompt(
        request.style_profile, request.change_density, request.style_sample
    )
    get_artifact_store().save_run_controls(
        document.doc_id, run.run_id, {"style_prompt": style_prompt}
    )
    repository = get_agent_repository()
    try:
        repository.create_run(run)
    except ActiveRunConflict:
        existing = get_active_work_for_document(document.doc_id)
        active_id = existing[1] if existing is not None else run.run_id
        raise HTTPException(
            status_code=409,
            detail={
                "code": "active_task",
                "message": "Document has an active rewrite task.",
                "active_task_id": active_id,
                "active_kind": "agent_run",
            },
        ) from None
    created = repository.append_event(
        AgentEvent(
            run_id=run.run_id,
            sequence=1,
            step_id="create-1",
            event_type="run.created",
            summary="Run created.",
            payload={"reason": "user_requested"},
        ),
        expected_version=run.version,
    )
    background_tasks.add_task(_run_until_blocked, created.run_id)
    return AgentRunResponse.from_snapshot(created)


@router.get("/runs/{run_id}", response_model=AgentRunResponse)
async def get_agent_run(run_id: str):
    _require_runtime()
    return AgentRunResponse.from_snapshot(_require_run(run_id))


@router.get("/runs/{run_id}/events", response_model=AgentEventPage)
async def list_agent_events(run_id: str, after: int = 0):
    _require_runtime()
    _require_run(run_id)
    events = get_agent_repository().list_events(run_id, after=max(after, 0), limit=200)
    public = [_public_event(event) for event in events]
    next_cursor = public[-1]["sequence"] if public else max(after, 0)
    return AgentEventPage(events=public, next_cursor=next_cursor)


@router.get("/runs/{run_id}/stream")
async def stream_agent_events(run_id: str, request: Request):
    _require_runtime()
    _require_run(run_id)
    raw_last = request.query_params.get("after") or request.headers.get("last-event-id") or "0"
    try:
        after = max(int(raw_last), 0)
    except ValueError:
        after = 0

    def _sse_frame(event: AgentEvent) -> str:
        payload = json.dumps(_public_event(event), ensure_ascii=False, separators=(",", ":"))
        return f"id: {event.sequence}\nevent: {event.event_type}\ndata: {payload}\n\n"

    async def _generate():
        last = after
        events = get_agent_repository().list_events(run_id, after=last, limit=200)
        for event in events:
            if await request.is_disconnected():
                return
            yield _sse_frame(event)
            last = event.sequence
            if event.event_type in _TERMINAL_EVENTS:
                return

    return StreamingResponse(_generate(), media_type="text/event-stream")


@router.post("/runs/{run_id}/pause", response_model=AgentRunResponse)
async def pause_agent_run(run_id: str):
    _require_runtime()
    _require_run(run_id)
    return AgentRunResponse.from_snapshot(get_agent_runner().request_pause(run_id))


@router.post("/runs/{run_id}/resume", response_model=AgentRunResponse, status_code=202)
async def resume_agent_run(run_id: str, background_tasks: BackgroundTasks):
    _require_runtime()
    run = _require_run(run_id)
    if run.status in TERMINAL_STATUSES:
        return AgentRunResponse.from_snapshot(run)
    resumed = await get_agent_runner().resume(run_id)
    if resumed.status not in TERMINAL_STATUSES | {"paused", "awaiting_human"}:
        background_tasks.add_task(_run_until_blocked, resumed.run_id)
    return AgentRunResponse.from_snapshot(resumed)


@router.post("/runs/{run_id}/cancel", response_model=AgentRunResponse)
async def cancel_agent_run(run_id: str):
    _require_runtime()
    _require_run(run_id)
    return AgentRunResponse.from_snapshot(get_agent_runner().request_cancel(run_id))


@router.post(
    "/runs/{run_id}/checkpoints/{checkpoint_id}/resolve",
    response_model=CheckpointResolutionResponse,
)
async def resolve_agent_checkpoint(
    run_id: str,
    checkpoint_id: str,
    request: CheckpointResolutionRequest,
    background_tasks: BackgroundTasks,
):
    _require_runtime()
    _require_run(run_id)
    if request.resolution not in CHECKPOINT_RESOLUTIONS:
        raise HTTPException(status_code=422, detail="checkpoint resolution is not allowed")
    try:
        resolved = get_agent_runner().resolve_checkpoint(
            run_id, checkpoint_id, request.resolution
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if resolved.status not in TERMINAL_STATUSES | {"paused", "awaiting_human"}:
        background_tasks.add_task(_run_until_blocked, resolved.run_id)
    return CheckpointResolutionResponse.from_snapshot(resolved)
