"""Characterization tests for the v1.1 segment state rules module.

These lock the segment-level semantics that v1.0 acceptance established:
- rejected (accepted=False) segments export original text;
- protected/skipped segments always export original text;
- starting a segment rewrite clears every field owned by the previous result;
- skipping resets to original text and clears decisions;
- accept stores cleaned rewritten text, reject restores original text and
  keeps the segment operable (status stays "done").
"""

import pytest
from pydantic import ValidationError

from app.models.document import Segment


def test_export_text_uses_original_for_rejected_segment():
    from app.services.segment_state import export_text

    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="原文",
        rewritten="改写",
        status="done",
        accepted=False,
    )

    assert export_text(segment) == "原文"


def test_export_text_uses_original_for_protected_segment_even_with_rewritten():
    from app.services.segment_state import export_text

    segment = Segment(
        seg_id=1,
        type="heading",
        text="标题",
        protected=True,
        rewritten="被污染标题",
        status="skipped",
        accepted=True,
    )

    assert export_text(segment) == "标题"


def test_mark_rewrite_started_invalidates_previous_result_and_decision():
    from app.models.document import QualityReport
    from app.services.segment_state import mark_rewrite_started

    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="原文",
        rewritten="旧改写",
        status="failed",
        error="old error",
        failure_code="provider_call_rejected",
        accepted=True,
        quality_report=QualityReport(
            action="pass",
            overall_score=99,
            changed_ratio=0.2,
            attempts=1,
            issues=[],
            retry_hint=None,
        ),
    )

    mark_rewrite_started(segment)

    assert segment.status == "pending"
    assert segment.error is None
    assert segment.failure_code is None
    assert segment.accepted is None
    assert segment.rewritten is None
    assert segment.quality_report is None


def test_mark_skipped_resets_to_original_and_clears_decision():
    from app.models.document import QualityReport
    from app.services.segment_state import mark_skipped

    segment = Segment(
        seg_id=1,
        type="heading",
        text="标题",
        protected=True,
        rewritten="旧改写",
        status="done",
        accepted=True,
        quality_report=QualityReport(
            action="pass",
            overall_score=98,
            changed_ratio=0.1,
            attempts=1,
            issues=[],
            retry_hint=None,
        ),
    )

    mark_skipped(segment)

    assert segment.status == "skipped"
    assert segment.rewritten == "标题"
    assert segment.error is None
    assert segment.accepted is None
    assert segment.quality_report is None


def test_failed_rewrite_after_prepare_does_not_keep_stale_quality_report():
    from app.models.document import QualityReport
    from app.services.segment_state import export_text, mark_rewrite_failed, mark_rewrite_started

    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="原文",
        rewritten="旧改写",
        status="done",
        accepted=True,
        quality_report=QualityReport(
            action="pass",
            overall_score=99,
            changed_ratio=0.2,
            attempts=1,
            issues=[],
            retry_hint=None,
        ),
    )

    mark_rewrite_started(segment)
    mark_rewrite_failed(
        segment,
        "provider timeout",
        failure_code="segment_execution_failed",
    )

    assert segment.status == "failed"
    assert segment.error == "provider timeout"
    assert segment.failure_code == "segment_execution_failed"
    assert segment.accepted is None
    assert segment.quality_report is None
    assert segment.rewritten is None
    assert export_text(segment) == "原文"


def test_mark_rewrite_done_always_requires_a_new_acceptance_decision():
    from app.services.segment_state import mark_rewrite_done

    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="原文",
        rewritten="旧改写",
        status="pending",
        accepted=True,
        failure_code="quality_retry_exhausted",
    )

    mark_rewrite_done(segment, "新改写")

    assert segment.status == "done"
    assert segment.rewritten == "新改写"
    assert segment.accepted is None
    assert segment.failure_code is None


def test_segment_failure_code_is_strict_and_backward_compatible():
    legacy = Segment.model_validate(
        {"seg_id": 1, "type": "paragraph", "text": "legacy"}
    )
    coded = Segment(
        seg_id=2,
        type="paragraph",
        text="failed",
        failure_code="provider_budget_exhausted",
    )

    assert legacy.failure_code is None
    assert coded.failure_code == "provider_budget_exhausted"
    with pytest.raises(ValidationError):
        Segment(
            seg_id=3,
            type="paragraph",
            text="invalid",
            failure_code="provider secret body",
        )


def test_segment_public_serialization_omits_internal_failure_code():
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="failed",
        status="failed",
        failure_code="provider_call_rejected",
    )

    assert "failure_code" not in segment.model_dump()
    assert "failure_code" not in segment.model_dump_json()
    assert "failure_code" not in Segment.model_json_schema()["properties"]


def test_skipped_segment_is_not_editable_even_when_protected_flag_missing():
    from app.services.segment_state import ProtectedSegmentError, accept_segment, ensure_editable, reject_segment

    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="原文",
        protected=False,
        rewritten="原文",
        status="skipped",
        accepted=None,
    )

    with pytest.raises(ProtectedSegmentError):
        ensure_editable(segment)

    with pytest.raises(ProtectedSegmentError):
        accept_segment(segment, "新文本")

    with pytest.raises(ProtectedSegmentError):
        reject_segment(segment)


def test_accept_and_reject_segment_decisions():
    from app.services.segment_state import accept_segment, reject_segment

    segment = Segment(seg_id=1, type="paragraph", text="原文", rewritten="机器改写", status="done")

    accept_segment(segment, "人工确认文本")
    assert segment.status == "done"
    assert segment.accepted is True
    assert segment.rewritten == "人工确认文本"

    reject_segment(segment)
    assert segment.status == "done"
    assert segment.accepted is False
    assert segment.rewritten == "原文"
