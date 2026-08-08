from fastapi.testclient import TestClient

from app.main import app
from app.services.store import DOCUMENTS


def test_result_segments_include_quality_report_after_rewrite(monkeypatch):
    monkeypatch.setenv("REWRITE_PROVIDER", "mock")
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("sample.txt", b"\xe5\x9b\xa0\xe6\xad\xa4\xef\xbc\x8c\xe8\xaf\xa5\xe6\x96\xb9\xe6\xb3\x95\xe5\x85\xb7\xe6\x9c\x89\xe9\x87\x8d\xe8\xa6\x81\xe4\xbd\x9c\xe7\x94\xa8\xe3\x80\x82", "text/plain")},
    )
    assert upload.status_code == 200
    doc_id = upload.json()["doc_id"]

    rewrite = client.post(
        "/api/rewrite",
        json={
            "doc_id": doc_id,
            "language": "zh",
            "strength": "standard",
            "protected_seg_ids": [],
        },
    )
    assert rewrite.status_code == 200

    result = client.get(f"/api/result/{doc_id}")
    assert result.status_code == 200
    segment = result.json()["segments"][0]

    assert segment["status"] == "done"
    assert segment["quality_report"] is not None
    assert segment["quality_report"]["action"] == "pass"
    assert segment["quality_report"]["evidence_level"] == "demo"
    assert segment["quality_report"]["meaning_check_status"] == "not_checked"
    assert segment["quality_report"]["overall_score"] is None
    assert segment["quality_report"]["risk_before"] is None
    assert segment["quality_report"]["risk_after"] is None
    assert segment["quality_report"]["risk_delta"] is None
    assert all(
        candidate["score"] is None
        and candidate["risk_before"] is None
        and candidate["risk_after"] is None
        and candidate["risk_delta"] is None
        for candidate in segment["quality_report"]["candidate_scores"]
    )
    assert isinstance(segment["quality_report"]["changed_ratio"], (int, float))
    assert segment["quality_report"]["attempts"] >= 1
    assert isinstance(segment["quality_report"]["issues"], list)
    assert "rewrite" in result.json()["meta"]
    assert doc_id in DOCUMENTS

    evaluation = client.get(f"/api/result/{doc_id}/evaluation")
    assert evaluation.status_code == 200
    evaluation_body = evaluation.json()
    assert evaluation_body["evaluated"] == 0
    assert evaluation_body["average_risk_before"] is None
    assert evaluation_body["average_risk_after"] is None
    assert evaluation_body["average_risk_delta"] is None
    assert all(not item["sentence_risks_before"] for item in evaluation_body["segments"])
    assert all(not item["sentence_risks_after"] for item in evaluation_body["segments"])


from app.services.strategy import audit_rewrite


def test_audit_rewrite_flags_unchanged_standard_rewrite():
    report = audit_rewrite(
        "该方法具有重要作用。",
        "该方法具有重要作用。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert report.changed_ratio == 0
    assert any("几乎没有变化" in issue or "未发生有效改写" in issue for issue in report.issues)
    assert report.retry_hint


def test_audit_rewrite_flags_malformed_chinese_collocation():
    report = audit_rewrite(
        "综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。",
        "数字化转型可观察的影响企业绩效，但不同样本之间仍存在差异。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action in {"retry", "review"}
    assert any("语病" in issue or "搭配" in issue for issue in report.issues)


def test_audit_rewrite_allows_grammatical_significant_impact_rewrite():
    report = audit_rewrite(
        "综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。",
        "数字化转型对企业绩效产生较为明显的影响，但不同样本之间仍存在差异。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert not any("可观察的影响" in issue for issue in report.issues)
    assert not any("语病" in issue or "搭配" in issue for issue in report.issues)


def test_audit_rewrite_flags_tiny_standard_change_as_retry():
    report = audit_rewrite(
        "因此，该方法具有重要作用，并对后续研究具有重要意义。",
        "基于这一点，该方法具有重要作用，并对后续研究具有重要意义。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert any("变化率" in issue for issue in report.issues)


def test_audit_rewrite_flags_model_explanation_wrapper():
    report = audit_rewrite(
        "该方法具有重要作用。",
        "以下是改写后的文本：该方法的实际作用较为明确。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert any("说明性包装" in issue or "标签" in issue for issue in report.issues)


def test_audit_rewrite_flags_legacy_mock_marker():
    report = audit_rewrite(
        "原始段落。",
        "[Mock rewritten] 原始段落。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert any("Mock" in issue for issue in report.issues)
    assert report.retry_hint


import pytest

from app.models.provider import RewriteResult
from app.services.task_runner import _rewrite_with_retry


class FirstUnchangedThenImprovedProvider:
    def __init__(self):
        self.options_seen = []

    async def rewrite(self, text, language, strength, options):
        self.options_seen.append(dict(options))
        if len(self.options_seen) == 1:
            return RewriteResult(rewritten_text=text, raw={}, provider="fake")
        assert options.get("quality_retry_hint")
        return RewriteResult(rewritten_text="该方法在实际应用中呈现出较稳定的作用。", raw={}, provider="fake")


@pytest.mark.asyncio
async def test_rewrite_with_retry_passes_quality_hint_after_unchanged_result(monkeypatch):
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    provider = FirstUnchangedThenImprovedProvider()

    from app.models.document import Segment

    segment = Segment(seg_id=1, type="paragraph", text="该方法具有重要作用。")
    result = await _rewrite_with_retry(provider, segment, language="zh", strength="standard")

    assert result.rewritten_text != segment.text
    assert len(provider.options_seen) == 2
    assert provider.options_seen[1]["quality_retry_hint"]
    assert segment.quality_report is not None
    assert segment.quality_report.action == "pass"
    assert segment.quality_report.attempts == 2
    assert segment.quality_report.evidence_level == "local_heuristic"
    assert segment.quality_report.meaning_check_status == "needs_review"


class AlwaysUnchangedProvider:
    async def rewrite(self, text, language, strength, options):
        return RewriteResult(rewritten_text=text, raw={}, provider="fake")


@pytest.mark.asyncio
async def test_rewrite_with_retry_fails_after_repeated_unchanged_results(monkeypatch):
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")

    from app.models.document import Segment

    segment = Segment(seg_id=1, type="paragraph", text="该方法具有重要作用。")

    with pytest.raises(Exception) as exc:
        await _rewrite_with_retry(AlwaysUnchangedProvider(), segment, language="zh", strength="standard")

    assert "质量检查未通过" in str(exc.value) or "未发生有效改写" in str(exc.value)
    assert segment.quality_report is not None
    assert segment.quality_report.attempts == 3


def test_audit_rewrite_flags_excessive_length_expansion():
    original = "数字化转型影响企业绩效，但这种影响会受到行业差异和组织能力的制约。" * 4
    rewritten = original + "这一过程还可以从多个角度继续展开说明。" * 12

    report = audit_rewrite(
        original,
        rewritten,
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert any("字数" in issue or "长度" in issue for issue in report.issues)


def test_audit_rewrite_flags_v06_explanation_contamination():
    original = "根据傅里叶光学理论，透镜的焦距会影响波前传播和能量分布。"
    rewritten = (
        "透镜焦距改变后，波前传播路径和能量分布都会随之变化。"
        "### 主要改写操作说明1. **句法深度重组**："
        "* 原文“根据傅里叶光学理论”被调整。"
    )

    report = audit_rewrite(
        original,
        rewritten,
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action == "retry"
    assert any("说明" in issue or "Markdown" in issue or "标签" in issue for issue in report.issues)


def test_audit_rewrite_reviews_dense_soft_template_residue():
    report = audit_rewrite(
        "样本扩大后，模型解释力出现变化。",
        "随着样本扩大，结果表明模型解释力进一步提升，并进一步影响后续分析。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action in {"review", "retry"}
    assert any("模板化学术连接词" in issue for issue in report.issues)


def test_audit_rewrite_allows_sparse_normal_academic_connector():
    report = audit_rewrite(
        "模型解释力出现变化。",
        "结果表明，模型解释力有所变化。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert not any("模板化学术连接词" in issue for issue in report.issues)


def test_audit_rewrite_reviews_overly_colloquial_academic_tone():
    report = audit_rewrite(
        "傅里叶光学为分析透镜成像提供了理论基础。",
        "傅里叶光学像一把钥匙，简单说，它能把透镜成像这件事摊开来看。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.action in {"review", "retry"}
    assert any("口语" in issue or "论文语气" in issue for issue in report.issues)


def test_audit_allows_stronger_literature_rewrite_without_false_length_retry():
    original = "首先，相关研究表明该方法具有重要意义。其次，已有文献充分说明了该机制。"
    rewritten = (
        "围绕这一方法，既有文献形成了多种相互竞争的解释。"
        "部分研究将其作用归因于样本结构变化，另一部分研究则更强调制度环境的差异；"
        "在这种分歧之下，该机制更适合被理解为一种有条件成立的解释路径。"
    )

    report = audit_rewrite(
        original,
        rewritten,
        language="zh",
        strength="strong",
        attempts=1,
        section_kind="literature_review",
        humanizer_profile="zh_scientific_humanized",
    )

    assert not any("字数膨胀过多" in issue for issue in report.issues)
    assert report.action in {"pass", "review"}


def test_audit_keeps_methods_section_length_strict():
    original = "本文采用固定效应模型估计数字化转型对企业绩效的影响，并控制年份和行业固定效应。"
    rewritten = original + "这一设定能够让读者更好地理解模型背后的研究思路和理论脉络。" * 4

    report = audit_rewrite(
        original,
        rewritten,
        language="zh",
        strength="strong",
        attempts=1,
        section_kind="methods",
        humanizer_profile="zh_scientific_conservative",
    )

    assert report.action == "retry"
    assert any("字数" in issue or "长度" in issue for issue in report.issues)


def test_audit_allows_lower_change_ratio_for_scientific_methods():
    original = "本文采用固定效应模型估计数字化转型对企业绩效的影响。"
    rewritten = "本文采用固定效应模型，估计数字化转型对企业绩效的影响。"

    report = audit_rewrite(
        original,
        rewritten,
        language="zh",
        strength="standard",
        attempts=1,
        section_kind="methods",
        humanizer_profile="zh_scientific_conservative",
    )

    assert not any("变化率过低" in issue for issue in report.issues)


def test_audit_retries_when_rewrite_introduces_new_scientific_number():
    report = audit_rewrite(
        "样本期为2015-2023年，共包含15230个观测值。",
        "样本期为2015-2023年，共包含18000个观测值。",
        language="zh",
        strength="standard",
        attempts=1,
        section_kind="data",
        humanizer_profile="zh_scientific_conservative",
    )

    assert report.action in {"retry", "fail"}
    assert any("数字" in issue for issue in report.issues)


def test_audit_retries_when_rewrite_drops_citation():
    report = audit_rewrite(
        "这一结论与张三（2020）的研究基本一致。",
        "这一结论与既有研究基本一致。",
        language="zh",
        strength="standard",
        attempts=1,
        section_kind="literature_review",
        humanizer_profile="zh_scientific_humanized",
    )

    assert report.action in {"retry", "fail"}
    assert any("引用" in issue for issue in report.issues)


def test_audit_reviews_humanize_cn_over_colloquial_residue():
    report = audit_rewrite(
        "该模型能够解释变量之间的关系。",
        "至于该模型呢，它其实就是把变量之间的关系摊开来看。",
        language="zh",
        strength="strong",
        attempts=1,
        section_kind="methods",
        humanizer_profile="zh_scientific_conservative",
    )

    assert report.action in {"review", "retry"}
    assert any("口语" in issue or "论文语气" in issue for issue in report.issues)


from app.models.document import Document, QualityReport, Segment
from app.services.document_quality import build_document_quality_summary


def test_quality_report_accepts_v15_signal_and_candidate_metadata():
    report = QualityReport(
        action="pass",
        overall_score=91.0,
        changed_ratio=0.24,
        attempts=1,
        issues=[],
        risk_before=42.0,
        risk_after=16.0,
        risk_delta=26.0,
        selected_candidate=2,
        candidate_count=3,
        candidate_scores=[
            {"candidate_index": 1, "score": 4.0, "action": "review", "risk_after": 35.0},
            {"candidate_index": 2, "score": 26.0, "action": "pass", "risk_after": 16.0},
        ],
    )

    dumped = report.model_dump()
    assert dumped["risk_delta"] == 26.0
    assert dumped["selected_candidate"] == 2
    assert dumped["candidate_count"] == 3
    assert dumped["candidate_scores"][1]["score"] == 26.0


def test_quality_report_supports_explicit_evidence_and_nullable_scores():
    report = QualityReport(
        action="review",
        evidence_level="provider_review",
        meaning_check_status="needs_review",
        overall_score=None,
        risk_before=None,
        risk_after=None,
        risk_delta=None,
    )

    dumped = report.model_dump()
    assert dumped["evidence_level"] == "provider_review"
    assert dumped["meaning_check_status"] == "needs_review"
    assert dumped["overall_score"] is None
    assert dumped["risk_before"] is None
    assert dumped["risk_after"] is None
    assert dumped["risk_delta"] is None


def test_local_audit_declares_local_heuristic_and_does_not_claim_meaning_passed():
    report = audit_rewrite(
        "该模型解释变量之间的关系。",
        "变量之间的关系可由该模型加以解释。",
        language="zh",
        strength="standard",
        attempts=1,
    )

    assert report.evidence_level == "local_heuristic"
    assert report.meaning_check_status == "needs_review"


def test_quality_summary_counts_evidence_and_meaning_review_while_ignoring_null_scores():
    document = Document(
        doc_id="doc-evidence",
        filename="paper.txt",
        segments=[
            Segment(
                seg_id=1,
                type="paragraph",
                text="原文一",
                rewritten="改写一",
                status="done",
                quality_report=QualityReport(
                    evidence_level="demo",
                    meaning_check_status="not_checked",
                    overall_score=None,
                    risk_before=None,
                    risk_after=None,
                    risk_delta=None,
                ),
            ),
            Segment(
                seg_id=2,
                type="paragraph",
                text="原文二",
                rewritten="改写二",
                status="done",
                quality_report=QualityReport(
                    evidence_level="provider_review",
                    meaning_check_status="needs_review",
                    overall_score=80,
                    risk_before=30,
                    risk_after=20,
                    risk_delta=10,
                ),
            ),
        ],
    )

    summary = build_document_quality_summary(document)

    assert summary["average_risk_before"] == 30
    assert summary["average_risk_after"] == 20
    assert summary["average_risk_delta"] == 10
    assert summary["evidence_counts"] == {"demo": 1, "provider_review": 1}
    assert summary["meaning_review_count"] == 1


def test_audit_rewrite_retries_when_high_risk_text_gets_more_template_like():
    report = audit_rewrite(
        "该模型解释变量之间的关系。",
        "综上所述，该模型具有重要意义，并且由此可见其前景广阔。",
        language="zh",
        strength="strong",
        attempts=1,
        section_kind="discussion",
        humanizer_profile="zh_scientific_humanized",
    )

    assert report.action in {"retry", "review"}
    assert report.risk_after is not None
    assert report.risk_before is not None
    assert report.risk_after > report.risk_before
    assert any("表达模式提示" in issue for issue in report.issues)


def test_audit_rewrite_records_risk_reduction_for_better_discursive_rewrite():
    report = audit_rewrite(
        "首先，该方法具有重要意义。其次，该机制具有重要作用。",
        "围绕这一方法，现有研究更关注它在不同样本中的适用边界；该机制的作用也需要结合具体条件判断。",
        language="zh",
        strength="strong",
        attempts=1,
        section_kind="literature_review",
        humanizer_profile="zh_scientific_humanized",
    )

    assert report.risk_delta is not None
    assert report.risk_delta > 0
    assert report.risk_after is not None
    assert report.risk_after < report.risk_before
