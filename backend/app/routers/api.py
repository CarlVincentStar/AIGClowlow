import uuid
from datetime import datetime, timedelta
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings, update_runtime_settings
from app.models.diagnostics import DocumentDiagnosticsResponse
from app.models.document import Document, Segment
from app.models.evaluation import DocumentEvaluationResponse
from app.models.history import HistoryResponse, UsageSnapshot
from app.models.rewrite import (
    BatchRetryRequest,
    BulkSegmentActionRequest,
    BulkSegmentActionResponse,
    RetryControlsPayload,
    RewriteOptionsPayload,
)
from app.services.cleanup import cleanup_expired_items
from app.services.document_actions import (
    ProtectedSegmentError,
    SegmentNotFoundError,
    accept_all_document_segments,
    bulk_update_document_segments,
    update_document_segment,
)
from app.services.document_diagnostics import build_document_diagnostics
from app.services.document_quality import build_document_quality_summary
from app.services.evaluation import build_document_evaluation
from app.services.export_package import build_export_package
from app.services.http_headers import attachment_content_disposition
from app.services.parser import UnsupportedFileTypeError, parse_document
from app.services.rebuilder import DOCX_MEDIA_TYPE, build_docx, build_txt
from app.services.rewrite_plan import prepare_rewrite_run
from app.services.segmenter import split_document_segments
from app.services.store import (
    delete_task,
    delete_document_and_tasks,
    get_active_task_for_document,
    get_active_work_for_document,
    get_document,
    get_source_bytes,
    get_task,
    save_document,
    save_task,
)
from app.services.task_runner import run_rewrite_task
from app.services.task_state import create_task_record
from app.services.usage_history import (
    history_items,
    record_document_uploaded,
    record_task_started,
    remove_history_item,
    restore_task_start_metadata,
    snapshot_task_start_metadata,
    usage_snapshot,
)

router = APIRouter(prefix="/api")


class RewriteRequest(RewriteOptionsPayload):
    doc_id: str
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    protected_seg_ids: list[int] = Field(default_factory=list)


class SegmentUpdateRequest(BaseModel):
    rewritten: str
    accepted: bool = True


class BulkAcceptResponse(BaseModel):
    updated: int
    segments: list[dict]


class SegmentRetryRequest(RetryControlsPayload):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]


class ExportRequest(BaseModel):
    doc_id: str
    format: Literal["docx", "txt"] = "docx"


class SettingsUpdateRequest(BaseModel):
    rewrite_provider: Literal["mock", "provider_a"] = "mock"
    rewrite_api_base_url: str = ""
    rewrite_api_key: str | None = None
    rewrite_model: str = ""
    rewrite_quality_check: bool = False
    # When true, wipe the in-memory API key instead of keeping the previously
    # saved one. A blank ``rewrite_api_key`` alone means "leave the saved key as
    # is" (so the UI never has to re-enter it); this explicit flag is the only
    # way to actually clear the secret from backend memory.
    clear_rewrite_api_key: bool = False


class SettingsResponse(BaseModel):
    rewrite_provider: str
    rewrite_api_base_url: str
    rewrite_api_key_configured: bool
    rewrite_model: str
    rewrite_quality_check: bool
    agent_runtime_enabled: bool = False
    agent_planner: str = "deterministic"
    agent_planner_model: str = ""
    agent_planner_api_key_configured: bool = False


class SettingsTestRequest(BaseModel):
    rewrite_provider: Literal["mock", "provider_a"] | None = None
    rewrite_api_base_url: str | None = None
    rewrite_api_key: str | None = None
    rewrite_model: str | None = None


class SettingsTestResponse(BaseModel):
    ok: bool
    provider: str
    message: str
    error_code: str | None = None


class UploadResponse(BaseModel):
    doc_id: str
    filename: str
    language_guess: Literal["zh", "en"]
    segment_count: int
    uploaded_at: datetime
    expires_at: datetime
    retention_hours: int


class RewriteResponse(BaseModel):
    task_id: str


class TaskStatusResponse(BaseModel):
    # The task dict carries runtime-only extras (task_id, doc_id, meta, logs,
    # timestamps) that some callers/tests read; ``extra="allow"`` documents the
    # stable contract fields in OpenAPI while passing the rest through unchanged
    # (a strict model would silently strip them).
    model_config = ConfigDict(extra="allow")

    status: str
    processed: int
    total: int
    error: str | None = None
    segments_preview: list[Segment] = Field(default_factory=list)


class DeleteDocumentResponse(BaseModel):
    deleted: bool
    doc_id: str
    tasks_deleted: int


class ActiveTaskResponse(BaseModel):
    active_task_id: str | None


class SegmentUpdateResponse(BaseModel):
    segment: Segment


@router.get("/settings", response_model=SettingsResponse)
async def get_runtime_settings():
    return _settings_response(get_settings())


@router.post("/settings", response_model=SettingsResponse)
async def update_runtime_api_settings(request: SettingsUpdateRequest):
    current = get_settings()
    next_base_url = request.rewrite_api_base_url.strip()
    submitted_key = request.rewrite_api_key.strip() if request.rewrite_api_key else ""

    # Resolve the effective key: explicit clear wins, then a newly submitted key,
    # otherwise the previously saved key is preserved (blank submit = keep).
    if request.clear_rewrite_api_key:
        next_api_key = ""
    elif submitted_key:
        next_api_key = submitted_key
    else:
        next_api_key = current.rewrite_api_key

    if request.rewrite_provider == "provider_a":
        if not next_base_url:
            raise HTTPException(status_code=400, detail="API Base URL is required for provider_a.")
        if not next_api_key:
            raise HTTPException(status_code=400, detail="API Key is required for provider_a.")

    values = {
        "rewrite_provider": request.rewrite_provider,
        "rewrite_api_base_url": next_base_url,
        "rewrite_quality_check": request.rewrite_quality_check,
    }
    if request.rewrite_model.strip():
        values["rewrite_model"] = request.rewrite_model.strip()
    # Only write the key override when there is an intentional change: a clear
    # (empty string wipes the in-memory key) or a freshly submitted key. A blank
    # submit leaves the existing override untouched and never echoes it back.
    if request.clear_rewrite_api_key:
        values["rewrite_api_key"] = ""
    elif submitted_key:
        values["rewrite_api_key"] = submitted_key

    settings = update_runtime_settings(**values)
    return _settings_response(settings)


@router.post("/settings/test", response_model=SettingsTestResponse)
async def test_runtime_api_settings(request: SettingsTestRequest):
    """Validate the configured (or supplied) provider connection.

    Mock mode always succeeds. provider_a mode checks that Base URL and API Key
    are present, then makes one lightweight request and maps failures to clear,
    user-readable messages. The API key is never echoed back.
    """
    current = get_settings()
    provider = request.rewrite_provider or (
        "provider_a"
        if current.rewrite_provider.lower() in {"provider_a", "providera"}
        else "mock"
    )

    if provider == "mock":
        return SettingsTestResponse(
            ok=True, provider="mock", message="Mock 演示模式无需外部连接，可直接使用。"
        )

    base_url = (
        request.rewrite_api_base_url
        if request.rewrite_api_base_url is not None
        else current.rewrite_api_base_url
    ).strip()
    api_key = (
        request.rewrite_api_key.strip()
        if request.rewrite_api_key and request.rewrite_api_key.strip()
        else current.rewrite_api_key
    )
    model = (
        request.rewrite_model.strip()
        if request.rewrite_model and request.rewrite_model.strip()
        else current.rewrite_model
    )

    if not base_url:
        return SettingsTestResponse(
            ok=False,
            provider="provider_a",
            error_code="missing_base_url",
            message="请先填写 API Base URL。",
        )
    if not api_key:
        return SettingsTestResponse(
            ok=False,
            provider="provider_a",
            error_code="missing_api_key",
            message="请先填写 API Key。",
        )

    from app.providers.provider_a import probe_provider_a

    result = await probe_provider_a(base_url, api_key, model)
    return SettingsTestResponse(provider="provider_a", **result)


@router.post("/upload", response_model=UploadResponse)
async def upload_document(file: UploadFile):
    # Opportunistic retention cleanup: reclaim memory from documents/tasks whose
    # RETENTION_HOURS window has elapsed before accepting a new upload.
    cleanup_expired_items()

    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File must be 20MB or smaller.")

    try:
        document = parse_document(content, file.filename or "upload")
    except UnsupportedFileTypeError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    settings = get_settings()
    split_document_segments(document, settings.rewrite_max_chars)
    document.language = _guess_language_from_segments(document)
    # Keep the original DOCX package so export can refill text into it instead of
    # rebuilding an empty document (which loses formulas, images, and styling).
    is_docx = (file.filename or "").lower().endswith(".docx")
    save_document(document, source_bytes=content if is_docx else None)

    # Lightweight recent-task history (metadata only; never raw segment text).
    record_document_uploaded(
        doc_id=document.doc_id,
        filename=document.filename,
        language=document.language,
        segment_count=len(document.segments),
        editable_count=sum(1 for segment in document.segments if not segment.protected),
        uploaded_at=document.uploaded_at,
    )

    retention_hours = max(settings.retention_hours, 0)

    return {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "language_guess": document.language,
        "segment_count": len(document.segments),
        "uploaded_at": document.uploaded_at,
        "expires_at": document.uploaded_at + timedelta(hours=retention_hours),
        "retention_hours": retention_hours,
    }


@router.post("/rewrite", response_model=RewriteResponse)
async def rewrite_document(request: RewriteRequest, background_tasks: BackgroundTasks):
    document = get_document(request.doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    _ensure_no_active_task(request.doc_id)

    task_id = _enqueue_rewrite_task(
        background_tasks=background_tasks,
        document=document,
        protected_seg_ids=request.protected_seg_ids,
        target_seg_ids=None,
        language=request.language,
        strength=request.strength,
        preset=request.preset,
        protected_terms=request.protected_terms,
        style_profile=request.style_profile,
        change_density=request.change_density,
        style_sample=request.style_sample,
    )
    return {"task_id": task_id}


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse)
async def get_task_status(task_id: str):
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    document = get_document(task["doc_id"])
    segments_preview = []
    if document:
        segments_preview = [
            segment.model_dump()
            for segment in document.segments[:10]
        ]
    return {**task, "segments_preview": segments_preview}


@router.get("/result/{doc_id}", response_model=Document)
async def get_result(doc_id: str):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


@router.get("/documents/{doc_id}/diagnostics", response_model=DocumentDiagnosticsResponse)
async def get_document_diagnostics(doc_id: str):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    return build_document_diagnostics(document)


@router.get("/documents/{doc_id}/active-task", response_model=ActiveTaskResponse)
async def get_document_active_task(doc_id: str):
    if get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"active_task_id": get_active_task_for_document(doc_id)}


@router.delete("/documents/{doc_id}", response_model=DeleteDocumentResponse)
async def delete_document(doc_id: str):
    if get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(doc_id)
    deleted, tasks_deleted = delete_document_and_tasks(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")
    remove_history_item(doc_id)
    return {"deleted": True, "doc_id": doc_id, "tasks_deleted": tasks_deleted}


@router.post("/segments/{doc_id}/accept-all", response_model=BulkAcceptResponse)
async def accept_all_segments(doc_id: str):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(doc_id)

    updated = accept_all_document_segments(document)
    return {
        "updated": updated,
        "segments": [segment.model_dump() for segment in document.segments],
    }


@router.post("/segments/{doc_id}/bulk", response_model=BulkSegmentActionResponse)
async def bulk_update_segments(doc_id: str, request: BulkSegmentActionRequest):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(doc_id)
    result = bulk_update_document_segments(document, request.seg_ids, request.action)
    return {
        "updated": result["updated"],
        "skipped": result["skipped"],
        "segments": [segment.model_dump() for segment in document.segments],
    }


@router.post("/segments/{doc_id}/retry-batch", response_model=RewriteResponse)
async def retry_segments_batch(
    doc_id: str, request: BatchRetryRequest, background_tasks: BackgroundTasks
):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    target_ids = _valid_unique_segment_ids(document, request.seg_ids)
    if not target_ids:
        raise HTTPException(status_code=400, detail="No valid segment IDs to retry.")
    _ensure_no_active_task(doc_id)
    preset, protected_terms, style_profile, change_density, style_sample = _resolve_retry_controls(
        document, request
    )
    task_id = _enqueue_rewrite_task(
        background_tasks=background_tasks,
        document=document,
        protected_seg_ids=[],
        target_seg_ids=target_ids,
        language=request.language,
        strength=request.strength,
        preset=preset,
        protected_terms=protected_terms,
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
    )
    return {"task_id": task_id}


@router.post("/segments/{doc_id}/{seg_id}", response_model=SegmentUpdateResponse)
async def update_segment(doc_id: str, seg_id: int, request: SegmentUpdateRequest):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(doc_id)
    try:
        segment = update_document_segment(
            document,
            seg_id,
            request.rewritten,
            request.accepted,
        )
    except ProtectedSegmentError as exc:
        # Protected regions are promised to stay byte-identical to the
        # original; they must not be mutable through manual edits either.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SegmentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Segment not found.") from exc
    return {"segment": segment.model_dump()}


@router.post("/segments/{doc_id}/{seg_id}/retry", response_model=RewriteResponse)
async def retry_segment(
    doc_id: str,
    seg_id: int,
    request: SegmentRetryRequest,
    background_tasks: BackgroundTasks,
):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not any(segment.seg_id == seg_id for segment in document.segments):
        raise HTTPException(status_code=404, detail="Segment not found.")

    _ensure_no_active_task(doc_id)

    preset, protected_terms, style_profile, change_density, style_sample = _resolve_retry_controls(
        document, request
    )

    task_id = _enqueue_rewrite_task(
        background_tasks=background_tasks,
        document=document,
        protected_seg_ids=[],
        target_seg_ids=[seg_id],
        language=request.language,
        strength=request.strength,
        preset=preset,
        protected_terms=protected_terms,
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
    )
    return {"task_id": task_id}


@router.post("/export")
async def export_document(request: ExportRequest):
    document = get_document(request.doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(request.doc_id)

    if request.format == "txt":
        payload = build_txt(document)
        return Response(
            content=payload,
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": attachment_content_disposition(
                    f"{_stem(document.filename)}.txt"
                )
            },
        )

    payload = build_docx(document, source_bytes=get_source_bytes(document.doc_id))
    return Response(
        content=payload,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": attachment_content_disposition(
                f"{_stem(document.filename)}_rewritten.docx"
            )
        },
    )


@router.get("/result/{doc_id}/summary")
async def get_result_summary(doc_id: str):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    return build_document_quality_summary(document)


@router.get("/result/{doc_id}/evaluation", response_model=DocumentEvaluationResponse)
async def get_result_evaluation(doc_id: str):
    document = get_document(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    return build_document_evaluation(document)


@router.get("/history", response_model=HistoryResponse)
async def get_history():
    # Reclaim expired documents/tasks on read so sensitive data does not linger
    # until the next upload (also handled by the lifespan loop for idle servers).
    cleanup_expired_items()
    settings = get_settings()
    return HistoryResponse(items=history_items(settings.retention_hours))


@router.get("/usage", response_model=UsageSnapshot)
async def get_usage():
    cleanup_expired_items()
    return UsageSnapshot(**usage_snapshot())


@router.post("/export-package")
async def export_document_package(request: ExportRequest):
    # The ``format`` field is ignored for the review package; the same request
    # body shape is reused to avoid extra frontend model churn.
    document = get_document(request.doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    _ensure_no_active_task(request.doc_id)
    payload = build_export_package(document, source_bytes=get_source_bytes(document.doc_id))
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": attachment_content_disposition(
                f"{_stem(document.filename)}_review_package.zip"
            )
        },
    )


def _ensure_no_active_task(doc_id: str) -> None:
    """Reject a write or export while a rewrite is queued/processing.

    Concurrent background tasks on the same document race on the shared in-memory
    segments and ``document.meta["rewrite"]``; whichever finishes last would
    overwrite the other's results, so the final document might not match the
    user's last action. Every guarded endpoint returns the same structured 409
    so clients can branch on ``code`` without parsing English prose.
    """
    active = get_active_work_for_document(doc_id)
    if active is not None:
        kind, active_id = active
        raise HTTPException(
            status_code=409,
            detail={
                "code": "active_task",
                "message": "Document has an active rewrite task.",
                "active_task_id": active_id,
                "active_kind": kind,
            },
        )


def _enqueue_rewrite_task(
    *,
    background_tasks: BackgroundTasks,
    document: Document,
    protected_seg_ids: list[int],
    target_seg_ids: list[int] | None,
    language: str,
    strength: str,
    preset: str,
    protected_terms: list[str],
    style_profile: str,
    change_density: str,
    style_sample: str | None,
) -> str:
    """Atomically prepare and register one rewrite task.

    Only synchronous enqueue setup is inside this transaction. Once FastAPI
    starts the registered background callable, task_runner owns its terminal
    state and failures must not resurrect the previous segment snapshot.
    """
    task_id = str(uuid.uuid4())
    segment_snapshot = [segment.model_copy(deep=True) for segment in document.segments]
    history_snapshot = snapshot_task_start_metadata()
    background_task_count = len(background_tasks.tasks)
    total = len(document.segments) if target_seg_ids is None else len(target_seg_ids)

    try:
        # Invalidate old results before the task becomes visible in the store.
        prepare_rewrite_run(
            document,
            protected_seg_ids=protected_seg_ids,
            target_seg_ids=target_seg_ids,
        )
        save_task(task_id, create_task_record(task_id, document.doc_id, total))
        record_task_started(document.doc_id, task_id)
        background_tasks.add_task(
            run_rewrite_task,
            task_id,
            document.doc_id,
            language,
            strength,
            protected_seg_ids,
            target_seg_ids,
            preset,
            protected_terms,
            style_profile,
            change_density,
            style_sample,
        )
    except Exception:
        document.segments = segment_snapshot
        delete_task(task_id)
        del background_tasks.tasks[background_task_count:]
        restore_task_start_metadata(history_snapshot)
        raise

    return task_id


def _valid_unique_segment_ids(document: Document, seg_ids: list[int]) -> list[int]:
    """Return existing segment IDs once, preserving request order.

    Batch retry is a task over segments, not over request list positions. Duplicate
    IDs would otherwise run the same segment through the provider more than once
    in one task and make processed/total misleading.
    """
    existing = {segment.seg_id for segment in document.segments}
    seen: set[int] = set()
    target_ids: list[int] = []
    for seg_id in seg_ids:
        if seg_id in seen or seg_id not in existing:
            continue
        seen.add(seg_id)
        target_ids.append(seg_id)
    return target_ids


def _resolve_retry_controls(
    document: Document, request: RetryControlsPayload
) -> tuple[str, list[str], str, str, str | None]:
    """Carry the last run's preset/terms/style into a retry when the request omits them.

    Retry controls are optional (``None`` = omitted). An omitted field reuses the
    value recorded on the document's last rewrite so a single-segment retry stays
    consistent with the rest of the document; an explicit value — including an
    empty term list — is an override. (``None`` vs ``[]`` must stay distinct, so a
    falsy check would wrongly treat an intentional clear-terms as "omitted".)

    ``style_sample`` is special: the raw sample is never stored in meta (only a
    boolean flag), so it cannot be reused from the last run. An omitted sample on
    retry simply means "no custom sample this time"; style_profile/change_density
    still carry over from meta.
    """
    last_meta = document.meta.get("rewrite", {}) if isinstance(document.meta, dict) else {}
    preset = request.preset if request.preset is not None else last_meta.get("preset", "scientific_paper")
    protected_terms = (
        request.protected_terms
        if request.protected_terms is not None
        else list(last_meta.get("protected_terms", []))
    )
    style_profile = (
        request.style_profile
        if request.style_profile is not None
        else last_meta.get("style_profile", "academic_natural")
    )
    change_density = (
        request.change_density
        if request.change_density is not None
        else last_meta.get("change_density", "balanced")
    )
    style_sample = request.style_sample
    return preset, protected_terms, style_profile, change_density, style_sample


def _guess_language_from_segments(document: Document) -> Literal["zh", "en"]:
    joined = "\n".join(segment.text for segment in document.segments[:20])
    return "zh" if any("\u4e00" <= char <= "\u9fff" for char in joined) else "en"


def _stem(filename: str) -> str:
    return filename.rsplit(".", 1)[0] if "." in filename else filename


def _settings_response(settings) -> SettingsResponse:
    provider = "provider_a" if settings.rewrite_provider.lower() in {"provider_a", "providera"} else "mock"
    return SettingsResponse(
        rewrite_provider=provider,
        rewrite_api_base_url=settings.rewrite_api_base_url,
        rewrite_api_key_configured=bool(settings.rewrite_api_key),
        rewrite_model=settings.rewrite_model,
        rewrite_quality_check=settings.rewrite_quality_check,
        agent_runtime_enabled=bool(settings.agent_runtime_enabled),
        agent_planner=settings.agent_planner,
        agent_planner_model=settings.agent_planner_model,
        agent_planner_api_key_configured=bool(settings.agent_planner_api_key),
    )
