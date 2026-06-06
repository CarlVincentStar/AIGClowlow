import uuid
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.config import get_settings
from app.models.document import Document
from app.services.cleanup import cleanup_expired_items
from app.services.parser import parse_document
from app.services.rebuilder import DOCX_MEDIA_TYPE, build_docx, build_txt
from app.services.segmenter import split_document_segments
from app.services.store import DOCUMENTS, TASKS, delete_document_and_tasks
from app.services.task_runner import run_rewrite_task

router = APIRouter(prefix="/api")


class RewriteRequest(BaseModel):
    doc_id: str
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
    protected_seg_ids: list[int] = Field(default_factory=list)


class SegmentUpdateRequest(BaseModel):
    rewritten: str
    accepted: bool = True


class SegmentRetryRequest(BaseModel):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]


class ExportRequest(BaseModel):
    doc_id: str
    format: Literal["docx", "txt"] = "docx"


@router.post("/upload")
async def upload_document(file: UploadFile):
    # Opportunistic retention cleanup: reclaim memory from documents/tasks whose
    # RETENTION_HOURS window has elapsed before accepting a new upload.
    cleanup_expired_items()

    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File must be 20MB or smaller.")

    try:
        document = parse_document(content, file.filename or "upload")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    settings = get_settings()
    split_document_segments(document, settings.rewrite_max_chars)
    document.language = _guess_language_from_segments(document)
    DOCUMENTS[document.doc_id] = document

    return {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "language_guess": document.language,
        "segment_count": len(document.segments),
    }


@router.post("/rewrite")
async def rewrite_document(request: RewriteRequest, background_tasks: BackgroundTasks):
    if request.doc_id not in DOCUMENTS:
        raise HTTPException(status_code=404, detail="Document not found.")

    task_id = str(uuid.uuid4())
    total = len(DOCUMENTS[request.doc_id].segments)
    TASKS[task_id] = {
        "task_id": task_id,
        "doc_id": request.doc_id,
        "status": "queued",
        "processed": 0,
        "total": total,
        "logs": [],
    }
    background_tasks.add_task(
        run_rewrite_task,
        task_id,
        request.doc_id,
        request.language,
        request.strength,
        request.protected_seg_ids,
    )
    return {"task_id": task_id}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    task = TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    document = DOCUMENTS.get(task["doc_id"])
    segments_preview = []
    if document:
        segments_preview = [
            segment.model_dump()
            for segment in document.segments[:10]
        ]
    return {**task, "segments_preview": segments_preview}


@router.get("/result/{doc_id}", response_model=Document)
async def get_result(doc_id: str):
    document = DOCUMENTS.get(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str):
    deleted, tasks_deleted = delete_document_and_tasks(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"deleted": True, "doc_id": doc_id, "tasks_deleted": tasks_deleted}


@router.post("/segments/{doc_id}/{seg_id}")
async def update_segment(doc_id: str, seg_id: int, request: SegmentUpdateRequest):
    document = DOCUMENTS.get(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    for segment in document.segments:
        if segment.seg_id == seg_id:
            segment.rewritten = request.rewritten if request.accepted else segment.text
            segment.status = "done" if request.accepted else "skipped"
            segment.error = None
            return {"segment": segment.model_dump()}
    raise HTTPException(status_code=404, detail="Segment not found.")


@router.post("/segments/{doc_id}/{seg_id}/retry")
async def retry_segment(
    doc_id: str,
    seg_id: int,
    request: SegmentRetryRequest,
    background_tasks: BackgroundTasks,
):
    document = DOCUMENTS.get(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not any(segment.seg_id == seg_id for segment in document.segments):
        raise HTTPException(status_code=404, detail="Segment not found.")

    task_id = str(uuid.uuid4())
    TASKS[task_id] = {
        "task_id": task_id,
        "doc_id": doc_id,
        "status": "queued",
        "processed": 0,
        "total": 1,
        "logs": [],
    }
    background_tasks.add_task(
        run_rewrite_task,
        task_id,
        doc_id,
        request.language,
        request.strength,
        [],
        [seg_id],
    )
    return {"task_id": task_id}


@router.post("/export")
async def export_document(request: ExportRequest):
    document = DOCUMENTS.get(request.doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    if request.format == "txt":
        payload = build_txt(document)
        return Response(
            content=payload,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{_stem(document.filename)}.txt"'},
        )

    payload = build_docx(document)
    return Response(
        content=payload,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{_stem(document.filename)}_rewritten.docx"'},
    )


def _guess_language_from_segments(document: Document) -> Literal["zh", "en"]:
    joined = "\n".join(segment.text for segment in document.segments[:20])
    return "zh" if any("\u4e00" <= char <= "\u9fff" for char in joined) else "en"


def _stem(filename: str) -> str:
    return filename.rsplit(".", 1)[0] if "." in filename else filename
