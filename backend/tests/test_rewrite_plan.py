"""Tests for the v1.1 rewrite run planning module."""

from app.models.document import Document, Segment


def _doc():
    return Document(
        doc_id="doc",
        filename="paper.docx",
        segments=[
            Segment(seg_id=0, type="heading", text="标题"),
            Segment(seg_id=1, type="paragraph", text="正文一"),
            Segment(seg_id=2, type="paragraph", text="正文二", protected=True),
        ],
    )


def test_full_run_protects_headings_and_user_protected_ids():
    from app.services.rewrite_plan import prepare_rewrite_run

    document = _doc()
    plan = prepare_rewrite_run(document, protected_seg_ids=[1], target_seg_ids=None)

    assert [s.seg_id for s in plan.skipped] == [0, 1, 2]
    assert plan.targets == []
    assert all(s.status == "skipped" for s in plan.skipped)
    assert all(s.accepted is None for s in plan.skipped)


def test_targeted_retry_respects_existing_protection_and_resets_decision():
    from app.services.rewrite_plan import prepare_rewrite_run

    document = _doc()
    document.segments[1].rewritten = "旧改写"
    document.segments[1].accepted = True
    document.segments[1].status = "done"

    plan = prepare_rewrite_run(document, protected_seg_ids=[], target_seg_ids=[1])

    assert [s.seg_id for s in plan.targets] == [1]
    assert plan.targets[0].status == "pending"
    assert plan.targets[0].accepted is None
    assert plan.skipped == []


def test_targeted_retry_of_protected_segment_is_skipped():
    from app.services.rewrite_plan import prepare_rewrite_run

    document = _doc()
    plan = prepare_rewrite_run(document, protected_seg_ids=[], target_seg_ids=[2])

    assert plan.targets == []
    assert [s.seg_id for s in plan.skipped] == [2]
    assert document.segments[2].rewritten == "正文二"
