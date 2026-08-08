from app.models.document import Document, QualityReport, Segment
from app.services.evaluation import build_document_evaluation


def test_evaluation_marks_risk_not_reduced_segment_retry():
    document = Document(
        doc_id="doc-1",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="首先，该研究具有重要意义。",
                rewritten="综上所述，该研究具有重要意义，并且前景广阔。",
                status="done",
                quality_report=QualityReport(
                    action="review",
                    changed_ratio=0.22,
                    risk_before=11,
                    risk_after=25,
                    risk_delta=-14,
                    issues=["表达模式提示未下降。"],
                ),
            )
        ],
    )

    result = build_document_evaluation(document)

    assert result["risk_not_reduced"] == 1
    assert result["segments"][0]["action"] == "retry"
    reasons = "；".join(result["segments"][0]["reasons"])
    assert "表达模式提示未下降" in reasons
    assert "AI 痕迹" not in reasons
    assert "本地启发式" in result["disclaimer"]
    assert "检测结果" not in result["disclaimer"]


def test_evaluation_protected_segment_is_not_retry_candidate():
    document = Document(
        doc_id="doc-1",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(
                seg_id=0,
                type="heading",
                text="摘要",
                protected=True,
                rewritten="摘要",
                status="skipped",
            )
        ],
    )

    result = build_document_evaluation(document)

    assert result["protected"] == 1
    assert result["segments"][0]["action"] == "protected"
    assert result["segments"][0]["evidence_level"] is None
    assert result["segments"][0]["sentence_risks_before"] == []
    assert result["segments"][0]["sentence_risks_after"] == []
    assert result["evidence_counts"] == {}
    assert result["disclaimer"].startswith("未评估")


def test_evaluation_propagates_evidence_without_inventing_null_risk_scores():
    document = Document(
        doc_id="doc-demo",
        filename="demo.txt",
        language="zh",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="原文",
                rewritten="演示改写",
                status="done",
                quality_report=QualityReport(
                    action="pass",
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

    result = build_document_evaluation(document)

    assert result["evidence_counts"] == {"demo": 1}
    assert result["meaning_review_count"] == 0
    assert result["average_risk_before"] is None
    assert result["average_risk_after"] is None
    assert result["average_risk_delta"] is None
    assert result["segments"][0]["evidence_level"] == "demo"
    assert result["segments"][0]["meaning_check_status"] == "not_checked"
    assert result["segments"][0]["sentence_risks_before"] == []
    assert result["segments"][0]["sentence_risks_after"] == []
    assert result["evaluated"] == 0
    assert result["disclaimer"] == "演示数据，不提供质量结论。"


def test_mixed_evaluation_disclaimer_names_only_actual_evidence_sources():
    document = Document(
        doc_id="doc-mixed",
        filename="mixed.txt",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="演示原文",
                rewritten="演示改写",
                status="done",
                quality_report=QualityReport(
                    evidence_level="demo",
                    meaning_check_status="not_checked",
                    overall_score=None,
                ),
            ),
            Segment(
                seg_id=1,
                type="paragraph",
                text="Provider 原文",
                rewritten="Provider 改写",
                status="done",
                quality_report=QualityReport(
                    evidence_level="provider_review",
                    meaning_check_status="needs_review",
                    overall_score=None,
                ),
            ),
        ],
    )

    result = build_document_evaluation(document)

    assert result["evidence_counts"] == {"demo": 1, "provider_review": 1}
    assert "演示数据" in result["disclaimer"]
    assert "Provider 复核" in result["disclaimer"]
    assert "本地启发式" not in result["disclaimer"]
    assert all(not segment["sentence_risks_before"] for segment in result["segments"])
    assert all(not segment["sentence_risks_after"] for segment in result["segments"])
