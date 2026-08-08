from app.models.document import Document, QualityReport, Segment
from app.services.document_quality import (
    build_document_quality_summary,
    build_quality_report_markdown,
)


def test_quality_summary_counts_review_states():
    document = Document(
        doc_id="doc",
        filename="paper.docx",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="标题", protected=True, status="skipped"),
            Segment(seg_id=1, type="paragraph", text="原文", rewritten="改写", status="done", accepted=True, quality_report=QualityReport(action="pass", changed_ratio=0.2)),
            Segment(seg_id=2, type="paragraph", text="原文2", rewritten="原文2", status="done", accepted=False, quality_report=QualityReport(action="review", issues=["需复核"])),
            Segment(seg_id=3, type="paragraph", text="原文3", status="failed", error="provider failed"),
        ],
    )

    summary = build_document_quality_summary(document)

    assert summary["total"] == 4
    assert summary["accepted"] == 1
    assert summary["rejected"] == 1
    assert summary["failed"] == 1
    assert summary["review"] == 1
    assert summary["average_changed_ratio"] == 0.1


def test_quality_report_markdown_contains_no_api_key():
    document = Document(doc_id="doc", filename="paper.docx")
    markdown = build_quality_report_markdown(document, {"provider": "provider_a", "protected_terms": ["DID模型"]})

    assert "paper.docx" in markdown
    assert "DID模型" in markdown
    assert "api_key" not in markdown.lower()
    assert "bearer" not in markdown.lower()


def test_document_quality_summary_includes_v15_risk_metrics():
    document = Document(
        doc_id="doc-risk",
        filename="paper.txt",
        segments=[
            Segment(
                seg_id=1,
                type="paragraph",
                text="原文一",
                rewritten="改写一",
                status="done",
                quality_report=QualityReport(
                    action="pass",
                    changed_ratio=0.2,
                    risk_before=40,
                    risk_after=15,
                    risk_delta=25,
                    selected_candidate=2,
                    candidate_count=3,
                ),
            ),
            Segment(
                seg_id=2,
                type="paragraph",
                text="原文二",
                rewritten="改写二",
                status="done",
                quality_report=QualityReport(
                    action="review",
                    changed_ratio=0.1,
                    risk_before=20,
                    risk_after=18,
                    risk_delta=2,
                    selected_candidate=1,
                    candidate_count=1,
                ),
            ),
        ],
    )

    summary = build_document_quality_summary(document)

    assert summary["average_risk_before"] == 30.0
    assert summary["average_risk_after"] == 16.5
    assert summary["average_risk_delta"] == 13.5
    assert summary["multi_candidate_segments"] == 1


def test_quality_report_exposes_structured_integrity_evidence():
    report = QualityReport(
        action="retry",
        overall_score=40,
        integrity_status="failed",
        integrity_issues=["numbers_changed"],
        integrity_anchors_before={"numbers": ["2020"]},
        integrity_anchors_after={"numbers": ["2021"]},
    )

    assert report.integrity_status == "failed"
    assert report.integrity_issues == ["numbers_changed"]
    assert report.integrity_anchors_before["numbers"] == ["2020"]
    assert report.integrity_anchors_after["numbers"] == ["2021"]


def test_quality_report_does_not_claim_unchecked_integrity_passed():
    assert QualityReport().integrity_status == "not_checked"


def test_demo_markdown_discloses_no_evaluation_and_avoids_positive_conclusions():
    document = Document(
        doc_id="doc-demo-report",
        filename="demo.txt",
        segments=[
            Segment(
                seg_id=1,
                type="paragraph",
                text="原文",
                rewritten="演示改写",
                status="done",
                quality_report=QualityReport(
                    evidence_level="demo",
                    meaning_check_status="not_checked",
                    overall_score=None,
                    risk_before=None,
                    risk_after=None,
                    risk_delta=None,
                ),
            )
        ],
    )

    markdown = build_quality_report_markdown(document)

    assert "演示数据，不提供质量结论" in markdown
    assert "未评估" in markdown
    assert "需复核：0" not in markdown
    assert "无集中复核问题" not in markdown
