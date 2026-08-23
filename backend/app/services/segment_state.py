"""Pure segment state rules (v1.1).

Single home for the protected/editable, rewrite lifecycle, accept/reject, and
export-text semantics that v1.0 established. All mutators operate on a
``Segment`` in place; none of them touch the store, the task dict, or HTTP.
"""

from __future__ import annotations

from app.models.document import Segment, SegmentFailureCode
from app.services.text_cleanup import strip_legacy_mock_prefix


class ProtectedSegmentError(ValueError):
    """Raised when a caller tries to edit a protected segment."""


def is_protected(segment: Segment) -> bool:
    return bool(segment.protected or segment.status == "skipped")


def ensure_editable(segment: Segment) -> None:
    # v1.1 contract: protected AND skipped are both non-editable, even if a
    # dirty/legacy state left status="skipped" with protected=False.
    if is_protected(segment):
        raise ProtectedSegmentError("Protected segments cannot be edited.")


def mark_rewrite_started(segment: Segment) -> None:
    """Invalidate every field owned by the previous rewrite result.

    This transition happens synchronously when a rewrite task is queued. The
    old text must not remain available for acceptance or export while the new
    provider result is pending; if the new attempt fails, exports safely fall
    back to the immutable original text.
    """
    segment.status = "pending"
    segment.rewritten = None
    segment.error = None
    segment.failure_code = None
    segment.accepted = None
    segment.quality_report = None


def prepare_for_rewrite(segment: Segment) -> None:
    """Backward-compatible name for the centralized rewrite-start transition."""
    mark_rewrite_started(segment)


def mark_skipped(segment: Segment) -> None:
    segment.protected = True
    segment.rewritten = segment.text
    segment.status = "skipped"
    segment.error = None
    segment.failure_code = None
    segment.accepted = None
    segment.quality_report = None


def mark_rewrite_done(segment: Segment, rewritten: str) -> None:
    segment.rewritten = rewritten
    segment.status = "done"
    segment.error = None
    segment.failure_code = None
    # Every provider result requires a fresh human decision, even if a dirty or
    # legacy caller skipped the normal mark_rewrite_started transition.
    segment.accepted = None


def mark_rewrite_failed(
    segment: Segment,
    error: str,
    failure_code: SegmentFailureCode | None = None,
) -> None:
    segment.status = "failed"
    segment.error = error
    segment.failure_code = failure_code


def accept_segment(segment: Segment, rewritten: str) -> None:
    ensure_editable(segment)
    cleaned_rewrite = strip_legacy_mock_prefix(rewritten)
    # Provider/local quality evidence describes the exact text that was
    # audited. A human edit creates a new, unchecked artifact; retaining the
    # previous pass/score would misattribute stale evidence to different facts.
    # A pure accept-toggle on the unchanged provider result keeps its evidence.
    if cleaned_rewrite != segment.rewritten:
        segment.quality_report = None
    segment.rewritten = cleaned_rewrite
    segment.status = "done"
    segment.accepted = True
    segment.error = None
    segment.failure_code = None


def reject_segment(segment: Segment) -> None:
    ensure_editable(segment)
    if segment.text != segment.rewritten:
        segment.quality_report = None
    segment.rewritten = segment.text
    segment.status = "done"
    segment.accepted = False
    segment.error = None
    segment.failure_code = None


def can_bulk_accept(segment: Segment) -> bool:
    if segment.protected or segment.status == "skipped":
        return False
    if segment.status != "done" or segment.rewritten is None:
        return False
    if segment.accepted is True or segment.accepted is False:
        return False
    return True


def export_text(segment: Segment) -> str:
    """Text that should appear in exported artifacts."""
    if segment.protected or segment.status == "skipped" or segment.accepted is False:
        return segment.text
    return segment.rewritten if segment.rewritten is not None else segment.text
