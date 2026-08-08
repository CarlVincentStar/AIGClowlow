"""Tests for the v1.1 document actions module."""

import pytest

from app.models.document import Document, QualityReport, Segment


def _document():
    return Document(
        doc_id="doc",
        filename="paper.docx",
        segments=[
            Segment(seg_id=0, type="heading", text="标题", protected=True, status="skipped", rewritten="标题"),
            Segment(seg_id=1, type="paragraph", text="原文", status="done", rewritten="改写"),
            Segment(seg_id=2, type="paragraph", text="原文二", status="done", rewritten="改写二", accepted=False),
            Segment(seg_id=3, type="paragraph", text="失败段", status="failed", rewritten=None),
        ],
    )


def test_accept_all_document_segments_only_accepts_eligible_segments():
    from app.services.document_actions import accept_all_document_segments

    document = _document()
    updated = accept_all_document_segments(document)

    assert updated == 1
    assert document.segments[1].accepted is True
    assert document.segments[2].accepted is False
    assert document.segments[0].accepted is None
    assert document.segments[3].accepted is None


def test_update_document_segment_rejects_protected():
    from app.services.document_actions import ProtectedSegmentError, update_document_segment

    document = _document()

    with pytest.raises(ProtectedSegmentError):
        update_document_segment(document, 0, "新标题", accepted=True)


def test_update_document_segment_accept_and_reject():
    from app.services.document_actions import update_document_segment

    document = _document()

    accepted = update_document_segment(document, 1, "人工改写", accepted=True)
    assert accepted.accepted is True
    assert accepted.rewritten == "人工改写"

    rejected = update_document_segment(document, 1, "ignored", accepted=False)
    assert rejected.accepted is False
    assert rejected.rewritten == "原文"


def test_manual_edit_clears_stale_quality_evidence_but_accept_toggle_preserves_it():
    from app.services.document_actions import update_document_segment

    report = QualityReport(
        action="pass",
        evidence_level="external_detector",
        meaning_check_status="passed",
        overall_score=92,
        changed_ratio=0.4,
    )
    document = Document(
        doc_id="stale-evidence",
        filename="paper.docx",
        segments=[
            Segment(
                seg_id=1,
                type="paragraph",
                text="基线为2020年，比例10%。",
                rewritten="改写后仍为2020年，比例10%。",
                status="done",
                quality_report=report,
            )
        ],
    )

    same = update_document_segment(
        document,
        1,
        "改写后仍为2020年，比例10%。",
        accepted=True,
    )
    assert same.quality_report is report

    changed = update_document_segment(
        document,
        1,
        "人工改成2024年，比例90%。",
        accepted=True,
    )
    assert changed.quality_report is None


def test_update_document_segment_rejects_skipped_even_if_protected_flag_missing():
    from app.services.document_actions import ProtectedSegmentError, update_document_segment

    document = Document(
        doc_id="doc",
        filename="paper.docx",
        segments=[
            Segment(
                seg_id=1,
                type="paragraph",
                text="原文",
                protected=False,
                rewritten="原文",
                status="skipped",
            )
        ],
    )

    with pytest.raises(ProtectedSegmentError):
        update_document_segment(document, 1, "新文本", accepted=True)

    segment = document.segments[0]
    assert segment.status == "skipped"
    assert segment.rewritten == "原文"
    assert segment.accepted is None


def test_update_document_segment_unknown_id_raises():
    from app.services.document_actions import SegmentNotFoundError, update_document_segment

    document = _document()

    with pytest.raises(SegmentNotFoundError):
        update_document_segment(document, 999, "x", accepted=True)


def test_bulk_reject_keeps_protected_segments_unchanged():
    from app.services.document_actions import bulk_update_document_segments

    document = Document(
        doc_id="doc",
        filename="x.docx",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="标题", protected=True, status="skipped", rewritten="标题"),
            Segment(seg_id=1, type="paragraph", text="原文", rewritten="改写", status="done"),
        ],
    )

    result = bulk_update_document_segments(document, [0, 1], "reject")

    assert result["updated"] == 1
    assert document.segments[0].accepted is None
    assert document.segments[1].accepted is False
    assert document.segments[1].rewritten == "原文"
    assert result["skipped"][0]["seg_id"] == 0
