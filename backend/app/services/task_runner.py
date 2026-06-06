import asyncio
import time
from typing import Any

from tenacity import (
    AsyncRetrying,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings
from app.models.document import Segment
from app.providers import get_provider
from app.services.store import DOCUMENTS, TASKS
from app.services.strategy import build_rewrite_options, check_quality


class QualityCheckFailed(Exception):
    """Quality checker returned a hard fail; not retryable."""


class QualityCheckRetry(Exception):
    """Quality checker asked for another attempt; retryable."""


def _quality_enabled() -> bool:
    return get_settings().rewrite_quality_check


async def run_rewrite_task(
    task_id: str,
    doc_id: str,
    language: str,
    strength: str,
    protected_seg_ids: list[int],
    target_seg_ids: list[int] | None = None,
) -> None:
    """Run a rewrite task.

    Full rewrite (``target_seg_ids is None``): process every non-protected
    segment. Single-segment retry (``target_seg_ids`` given): process only the
    requested segment IDs, resetting them to ``pending`` first and leaving all
    other segments untouched. A requested protected segment is marked
    ``skipped`` and never sent to the provider.
    """
    settings = get_settings()
    document = DOCUMENTS[doc_id]
    protected_ids = set(protected_seg_ids)
    target_id_set = set(target_seg_ids) if target_seg_ids is not None else None
    task = TASKS[task_id]
    task["status"] = "processing"
    task["started_at"] = time.time()

    skipped: list[Segment] = []
    targets: list[Segment] = []
    for segment in document.segments:
        if target_id_set is not None and segment.seg_id not in target_id_set:
            continue
        # Protection flags are only (re)derived on a full run; a targeted retry
        # respects whatever protection was already decided for the document.
        if target_id_set is None:
            segment.protected = segment.protected or segment.seg_id in protected_ids
        if segment.protected:
            segment.rewritten = segment.text
            segment.status = "skipped"
            segment.error = None
            skipped.append(segment)
        else:
            # Reset before (re)processing so a retried failed segment is clean.
            segment.status = "pending"
            segment.error = None
            targets.append(segment)

    task["total"] = len(skipped) + len(targets)
    task["processed"] = len(skipped)

    provider = get_provider()
    semaphore = asyncio.Semaphore(settings.rewrite_concurrency)

    async def worker(segment: Segment) -> None:
        async with semaphore:
            started = time.perf_counter()
            try:
                result = await _rewrite_with_retry(provider, segment, language, strength)
                segment.rewritten = result.rewritten_text
                segment.status = "done"
                segment.error = None
                task["logs"].append(
                    {
                        "seg_id": segment.seg_id,
                        "status": "done",
                        "provider": result.provider,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - failures must be isolated per segment.
                segment.status = "failed"
                segment.error = str(exc)
                task["logs"].append(
                    {
                        "seg_id": segment.seg_id,
                        "status": "failed",
                        "error": str(exc),
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    }
                )
            finally:
                task["processed"] += 1

    await asyncio.gather(*(worker(segment) for segment in targets))
    # Terminal status reflects the segments processed in THIS run, so a retry of
    # a single segment reports its own success/failure rather than the whole doc.
    run_segments = skipped + targets
    task["status"] = (
        "completed"
        if all(segment.status != "failed" for segment in run_segments)
        else "completed_with_errors"
    )
    task["finished_at"] = time.time()


async def _rewrite_with_retry(provider: Any, segment: Segment, language: str, strength: str):
    options = build_rewrite_options(
        seg_id=segment.seg_id,
        segment_type=segment.type,
        language=language,
        strength=strength,
    )
    quality_on = _quality_enabled()
    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.1, min=0.1, max=2),
        # Retry on provider errors and quality "retry"; never retry a hard fail.
        retry=retry_if_not_exception_type(QualityCheckFailed),
        reraise=True,
    ):
        with attempt:
            result = await provider.rewrite(
                segment.text,
                language=language,
                strength=strength,
                options=options,
            )
            if quality_on:
                outcome = check_quality(
                    segment.text,
                    result.rewritten_text,
                    language=language,
                    strength=strength,
                )
                if outcome.action == "fail":
                    raise QualityCheckFailed(_quality_message(outcome))
                if outcome.action == "retry":
                    raise QualityCheckRetry(_quality_message(outcome))
            return result


def _quality_message(outcome: Any) -> str:
    hint = getattr(outcome, "retry_hint", "") or "原意保持或可读性未达标"
    return f"质量检查未通过：{hint}"
