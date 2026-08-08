"""User-facing document operations (v1.1).

The HTTP router translates requests into these calls and maps the domain
errors (``ProtectedSegmentError``, ``SegmentNotFoundError``) to status codes.
All segment-level semantics live in ``segment_state``.
"""

from __future__ import annotations

from app.models.document import Document, Segment
from app.services.segment_state import (
    ProtectedSegmentError,
    accept_segment,
    can_bulk_accept,
    reject_segment,
)

__all__ = [
    "ProtectedSegmentError",
    "SegmentNotFoundError",
    "accept_all_document_segments",
    "bulk_update_document_segments",
    "find_segment",
    "update_document_segment",
]


class SegmentNotFoundError(LookupError):
    """Raised when a segment ID does not exist in a document."""


def find_segment(document: Document, seg_id: int) -> Segment:
    for segment in document.segments:
        if segment.seg_id == seg_id:
            return segment
    raise SegmentNotFoundError(f"Segment not found: {seg_id}")


def accept_all_document_segments(document: Document) -> int:
    """One-click accept: only unreviewed, successful rewrites are accepted.

    Protected/skipped, failed/pending, already-accepted, and manually rejected
    segments are skipped (the user's explicit decisions are never overridden).
    """
    updated = 0
    for segment in document.segments:
        if not can_bulk_accept(segment):
            continue
        accept_segment(segment, segment.rewritten or segment.text)
        updated += 1
    return updated


def update_document_segment(
    document: Document,
    seg_id: int,
    rewritten: str,
    accepted: bool,
) -> Segment:
    segment = find_segment(document, seg_id)
    if accepted:
        accept_segment(segment, rewritten)
    else:
        reject_segment(segment)
    return segment


def bulk_update_document_segments(
    document: Document, seg_ids: list[int], action: str
) -> dict:
    """Accept or reject many segments at once (v1.3).

    Protected/skipped segments are never mutated (they are reported in
    ``skipped`` with a reason). Accept only applies to review-ready segments
    (``can_bulk_accept``); reject follows the same per-segment rules as the
    single-segment reject. The decision logic stays in ``segment_state``.
    """
    updated = 0
    skipped: list[dict] = []
    for seg_id in seg_ids:
        try:
            segment = find_segment(document, seg_id)
        except SegmentNotFoundError:
            skipped.append({"seg_id": seg_id, "reason": "not_found"})
            continue
        try:
            if action == "accept":
                if not can_bulk_accept(segment):
                    skipped.append({"seg_id": seg_id, "reason": "not_accept_ready"})
                    continue
                accept_segment(segment, segment.rewritten or segment.text)
            elif action == "reject":
                reject_segment(segment)
            else:
                skipped.append({"seg_id": seg_id, "reason": "unsupported_action"})
                continue
        except ProtectedSegmentError:
            skipped.append({"seg_id": seg_id, "reason": "protected"})
            continue
        updated += 1
    return {"updated": updated, "skipped": skipped}
