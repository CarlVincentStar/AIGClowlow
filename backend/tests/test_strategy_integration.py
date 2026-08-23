from io import BytesIO

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult
from app.providers.provider_a import build_user_message
from app.services.integrity import IntegrityStatus, check_integrity
from app.services.style_controls import build_style_prompt
from app.services.strategy import (
    audit_rewrite,
    build_rewrite_options,
    check_quality,
    classify_protection,
    map_strength_for_strategy,
)
from app.services.task_runner import _rewrite_with_retry


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Meaning-preserving rewrite -> quality checker passes.
_GOOD_PARA = (
    "本研究基于2015-2023年的面板数据，实证检验了数字化转型对企业绩效的影响。"
    "结果表明，数字化转型显著促进了企业绩效提升。"
)
_GOOD_REWRITE = (
    "我们利用2015-2023年的面板数据，估计了数字化转型对企业全要素生产率的作用。"
    "研究发现，数字化程度的提高与企业绩效的改善存在关联。"
)
# Tampered numbers -> hard redline -> quality checker fails.
_BAD_PARA = "本研究在2015年至2023年期间共收集了15230家上市企业的面板数据并完成了实证分析。"
_BAD_REWRITE = "本研究在2010年至2018年期间共收集了8000家上市企业的面板数据并完成了实证分析。"


def test_strength_mapping_matches_frontend_contract():
    assert map_strength_for_strategy("light") == "mild"
    assert map_strength_for_strategy("standard") == "standard"
    assert map_strength_for_strategy("strong") == "aggressive"


def test_rewrite_options_include_strategy_params():
    options = build_rewrite_options(
        seg_id=2, segment_type="paragraph", language="zh", strength="strong"
    )

    assert options["seg_id"] == 2
    assert options["segment_type"] == "paragraph"
    assert options["strategy_strength"] == "aggressive"
    assert options["temperature"] == 0.8
    assert options["top_p"] == 0.95
    assert "prompt_profile" in options


def test_rewrite_options_include_preset_and_protected_terms():
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="standard",
        section_kind="methods",
        source_text="本文采用DID模型估计政策冲击的影响。",
        preset="scientific_paper",
        protected_terms=["DID模型", "政策冲击"],
    )

    assert options["preset"] == "scientific_paper"
    assert options["protected_terms"] == ["DID模型", "政策冲击"]
    assert "DID模型" in options["system_prompt"]
    assert "政策冲击" in options["system_prompt"]
    assert "逐字保留" in options["system_prompt"]


def test_distilled_style_override_matches_legacy_memory_path_and_ignores_raw_sample():
    source_sample = "这是原始样例。这个句子稍微长一些，用来形成稳定的节奏指纹。"
    poison_sample = "RAW-STYLE-SECRET-MUST-BE-IGNORED"
    distilled = build_style_prompt("custom", "balanced", source_sample)

    legacy = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="standard",
        style_profile="custom",
        change_density="balanced",
        style_sample=source_sample,
    )
    recovered = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="standard",
        style_profile="custom",
        change_density="balanced",
        style_sample=poison_sample,
        style_prompt_override=distilled,
    )

    assert recovered["system_prompt"] == legacy["system_prompt"]
    assert recovered["style_sample_configured"] is True
    assert poison_sample not in str(recovered)
    assert poison_sample not in build_user_message(
        "当前段落。",
        language="zh",
        strength="standard",
        options=recovered,
    )


def test_rewrite_options_include_style_controls_without_raw_sample():
    sample = "本文认为，模型选择需要回到研究问题本身。较短句与较长句交替出现，能让论证更稳。"
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="standard",
        section_kind="introduction",
        source_text="首先，本文研究数字化转型问题。",
        style_profile="custom",
        change_density="conservative",
        style_sample=sample,
    )

    assert options["style_profile"] == "custom"
    assert options["change_density"] == "conservative"
    assert options["style_sample_configured"] is True
    # The distilled fingerprint is injected; the raw sample never reaches the prompt.
    assert "自定义风格样例特征" in options["system_prompt"]
    assert "保守改写密度" in options["system_prompt"]
    assert sample not in options["system_prompt"]


def test_rewrite_options_default_style_marks_sample_not_configured():
    options = build_rewrite_options(
        seg_id=1, segment_type="paragraph", language="zh", strength="standard"
    )

    assert options["style_profile"] == "academic_natural"
    assert options["change_density"] == "balanced"
    assert options["style_sample_configured"] is False


def test_audit_rewrite_retries_when_protected_term_is_lost():
    report = audit_rewrite(
        "本文采用DID模型估计政策冲击的影响。",
        "本文采用双重差分模型估计该政策影响。",
        language="zh",
        strength="standard",
        section_kind="methods",
        humanizer_profile="zh_scientific_conservative",
        protected_terms=["DID模型", "政策冲击"],
    )

    assert report.action == "retry"
    assert any("术语" in issue and "DID模型" in issue for issue in report.issues)


def test_classify_protection_marks_reference_entries():
    result = classify_protection("[1] 张三. 某研究[J]. 2020.", seg_type="paragraph")

    assert result.is_protected is True


def test_classify_protection_keeps_normal_paragraph_unprotected():
    result = classify_protection(
        "本文提出了一种融合语义特征的检测框架，并在多个数据集上验证其有效性。",
        seg_type="paragraph",
    )

    assert result.is_protected is False


def test_numbered_body_paragraph_is_not_reference_protected():
    result = classify_protection(
        "1. 本文围绕学术文本表达优化任务展开讨论，重点关注术语一致性、数字保真、参考文献保护以及段落级改写失败隔离。",
        seg_type="paragraph",
    )

    assert result.is_protected is False


def test_numbered_reference_entry_remains_protected():
    result = classify_protection(
        "1. 张三, 李四. 学术写作辅助系统综述. 计算机应用研究, 2025.",
        seg_type="paragraph",
    )

    assert result.is_protected is True


@pytest.mark.parametrize(
    "heading",
    ["Abstract", "Introduction", "Methods", "Results", "Discussion"],
)
def test_common_english_headings_are_not_formula_protected(heading):
    result = classify_protection(heading, seg_type="heading", level=2)

    assert result.is_protected is False


def test_short_equation_still_protected():
    result = classify_protection("x = y + 1", seg_type="paragraph")

    assert result.is_protected is True


def test_check_quality_returns_action_for_clean_rewrite():
    original = "本研究基于面板数据，实证检验了数字化转型对企业绩效的影响。"
    rewritten = "我们利用面板数据，估计了数字化转型对企业绩效的作用。"

    result = check_quality(original, rewritten, language="zh", strength="standard")

    # Clean meaning-preserving rewrite should pass or be retryable, never fail.
    assert result.action in ("pass", "retry")


def test_integrity_gate_stays_enabled_when_soft_quality_gate_is_disabled(monkeypatch):
    """REWRITE_QUALITY_CHECK controls soft review, never academic integrity."""

    class TamperProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_BAD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: TamperProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_BAD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed_with_errors"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "failed"
    assert seg["rewritten"] is None
    assert seg["accepted"] is None


_INTEGRITY_MUTATIONS = {
    "zh": {
        "number": ("样本包含１２８家企业，分析覆盖多个行业。", "分析覆盖多个行业，样本包含１２９家企业。", []),
        "year": ("张三（２０２０）讨论了该机制。", "该机制由张三（２０２１）进行讨论。", []),
        "percent": ("处理组增长１２．５％，结果保持稳定。", "结果保持稳定，处理组增长１３．５％。", []),
        "citation_author": ("已有研究（张三，２０２０）支持该结论。", "该结论得到已有研究（李四，２０２０）的支持。", []),
        "protected_term": ("本文采用DID模型识别政策效应。", "政策效应通过did模型加以识别。", ["DID模型"]),
        "negation": ("结果并不支持替代解释。", "结果支持替代解释。", []),
        "comparison": ("处理组的均值显著高于对照组。", "对照结果显示处理组均值显著低于对照组。", []),
    },
    "en": {
        "number": ("The sample contains １２８ firms across industries.", "Across industries, the sample contains １２９ firms.", []),
        "year": ("Smith (２０２０) documented this mechanism.", "This mechanism was documented by Smith (２０２１).", []),
        "percent": ("The treatment group grew by １２．５％ in the sample.", "In the sample, the treatment group grew by １３．５％.", []),
        "citation_author": ("Prior work (Smith, ２０２０) supports the result.", "The result is supported by prior work (Jones, ２０２０).", []),
        "protected_term": ("We estimate the DID Model for the policy effect.", "For the policy effect, we estimate the did model.", ["DID Model"]),
        "negation": ("The evidence does not support the alternative account.", "The evidence supports the alternative account.", []),
        "comparison": ("The treatment mean is significantly higher than the control mean.", "The treatment mean is significantly lower than the control mean.", []),
    },
}


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("section_kind", ["unknown", "methods", "results"])
@pytest.mark.parametrize(
    "anchor_kind",
    ["number", "year", "percent", "citation_author", "protected_term", "negation", "comparison"],
)
def test_integrity_gate_rejects_anchor_changes_in_every_language_and_section(
    language, section_kind, anchor_kind
):
    original, rewritten, protected_terms = _INTEGRITY_MUTATIONS[language][anchor_kind]

    report = audit_rewrite(
        original,
        rewritten,
        language=language,
        strength="light",
        section_kind=section_kind,
        protected_terms=protected_terms,
    )

    assert report.integrity_status == IntegrityStatus.FAILED
    assert report.action in {"retry", "fail"}
    assert report.overall_score <= 40
    assert report.integrity_issues


@pytest.mark.parametrize(
    ("original", "rewritten", "language", "protected_terms"),
    [
        (
            "研究在２０２０年覆盖１，２３４家企业，增长１２．５％（张三，２０２０），并采用DID模型。",
            "研究在2020年覆盖1,234家企业；增长12.5% (张三, 2020)，并采用ＤＩＤ模型。",
            "zh",
            ["DID模型"],
        ),
        (
            "Smith (２０２０) reports １，２３４ firms and １２．５％ growth using the DID Model.",
            "Using the ＤＩＤ Model, Smith (2020) reports 1,234 firms and 12.5% growth.",
            "en",
            ["DID Model"],
        ),
        (
            "Smith (٢٠٢٠) reports ١٬٢٣٤ firms and ١٢٫٥٪ growth.",
            "Smith (2020) reports 1,234 firms and 12.5% growth.",
            "en",
            [],
        ),
    ],
)
def test_integrity_allows_punctuation_spacing_and_width_only_formatting(
    original, rewritten, language, protected_terms
):
    integrity = check_integrity(
        original,
        rewritten,
        language=language,
        protected_terms=protected_terms,
    )

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.issues == []


@pytest.mark.parametrize(
    ("original", "rewritten", "expected_anchor"),
    [
        ("Values were 10, 20, and 30.", "Values were 20, 10, and 30.", "numbers"),
        ("See [12] and (Smith, 2020).", "See (Smith, 2020) and [12].", "citations"),
        ("We use the DID Model.", "We use the did model.", "protected_terms"),
    ],
)
def test_integrity_comparison_rules_preserve_number_and_citation_order_and_term_case(
    original, rewritten, expected_anchor
):
    protected_terms = ["DID Model"] if expected_anchor == "protected_terms" else []

    integrity = check_integrity(
        original,
        rewritten,
        language="en",
        protected_terms=protected_terms,
    )

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before[expected_anchor] != integrity.anchors_after[expected_anchor]


@pytest.mark.asyncio
async def test_candidate_selection_never_returns_a_hard_failed_candidate(monkeypatch):
    original = "The treatment mean is higher than the control mean in 2020."

    class TwoCandidateProvider:
        async def rewrite(self, text, language, strength, options):
            if options["candidate_index"] == 1:
                return RewriteResult(
                    rewritten_text="In 2021, the treatment mean is lower than the control mean.",
                    raw={},
                    provider="test",
                )
            return RewriteResult(
                rewritten_text="In 2020, the control comparison leaves the treatment mean higher.",
                raw={},
                provider="test",
            )

    monkeypatch.setattr("app.services.task_runner._candidate_count", lambda *args: 2)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)
    segment = __import__("app.models.document", fromlist=["Segment"]).Segment(
        seg_id=1, type="paragraph", text=original
    )

    result = await _rewrite_with_retry(
        TwoCandidateProvider(),
        segment,
        language="en",
        strength="standard",
        context={"section_kind": "results"},
    )

    assert result.rewritten_text.startswith("In 2020")
    assert segment.quality_report is not None
    assert segment.quality_report.integrity_status == IntegrityStatus.PASSED
    assert segment.quality_report.selected_candidate == 2
    assert segment.quality_report.candidate_scores[0]["integrity_status"] == "failed"


def test_comparison_anchors_preserve_relation_order_and_repetition():
    original = "Group A is higher than B, while group C is lower than D."
    swapped = "Group A is lower than B, while group C is higher than D."

    integrity = check_integrity(original, swapped, language="en")

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["comparisons"] == ["higher", "lower"]
    assert integrity.anchors_after["comparisons"] == ["lower", "higher"]


@pytest.mark.parametrize(
    ("original", "rewritten", "language", "before_subject", "after_subject"),
    [
        (
            "Group A is higher than Group B.",
            "Group B is higher than Group A.",
            "en",
            "group a",
            "group b",
        ),
        ("A组高于B组。", "B组高于A组。", "zh", "a组", "b组"),
    ],
)
def test_comparison_anchors_reject_subject_object_reversal(
    original, rewritten, language, before_subject, after_subject
):
    integrity = check_integrity(original, rewritten, language=language)

    assert integrity.status == IntegrityStatus.FAILED
    assert "comparison_relations_changed" in {issue.code for issue in integrity.issues}
    assert (
        integrity.anchors_before["comparison_relations"]
        != integrity.anchors_after["comparison_relations"]
    )
    assert before_subject in " ".join(
        integrity.anchors_before["comparison_relations"]
    ).lower()
    assert after_subject in " ".join(
        integrity.anchors_after["comparison_relations"]
    ).lower()


@pytest.mark.parametrize(
    ("original", "rewritten", "direction"),
    [
        ("Group A exceeds Group B.", "Group B exceeds Group A.", "higher"),
        ("Group A is above Group B.", "Group B is above Group A.", "higher"),
        ("Group A is below Group B.", "Group B is below Group A.", "lower"),
        (
            "Group A is more accurate than Group B.",
            "Group B is more accurate than Group A.",
            "higher",
        ),
        (
            "Group A is less accurate than Group B.",
            "Group B is less accurate than Group A.",
            "lower",
        ),
    ],
)
def test_english_comparison_relations_reject_operand_swap_for_supported_forms(
    original, rewritten, direction
):
    integrity = check_integrity(original, rewritten, language="en")

    assert integrity.status == IntegrityStatus.FAILED
    assert "comparison_relations_changed" in {issue.code for issue in integrity.issues}
    assert integrity.anchors_before["comparison_relations"] == [
        f"{direction}|subject:group a|object:group b"
    ]
    assert integrity.anchors_after["comparison_relations"] == [
        f"{direction}|subject:group b|object:group a"
    ]


@pytest.mark.parametrize(
    ("original", "rewritten", "language", "before_subject", "after_subject"),
    [
        (
            "Group A is not significant, while Group B is significant.",
            "Group A is significant, while Group B is not significant.",
            "en",
            "group a",
            "group b",
        ),
        (
            "A组未达到标准，B组达到标准。",
            "A组达到标准，B组未达到标准。",
            "zh",
            "a组",
            "b组",
        ),
    ],
)
def test_negation_anchors_reject_scope_moving_between_subjects(
    original, rewritten, language, before_subject, after_subject
):
    integrity = check_integrity(original, rewritten, language=language)

    assert integrity.status == IntegrityStatus.FAILED
    assert "negation_scopes_changed" in {issue.code for issue in integrity.issues}
    assert integrity.anchors_before["negation_scopes"] != integrity.anchors_after[
        "negation_scopes"
    ]
    assert before_subject in " ".join(integrity.anchors_before["negation_scopes"]).lower()
    assert after_subject in " ".join(integrity.anchors_after["negation_scopes"]).lower()


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        (
            "No improvement was observed in Group A.",
            "No improvement was observed in Group B.",
        ),
        (
            "Without treatment, Group A remained stable.",
            "Without treatment, Group B remained stable.",
        ),
    ],
)
def test_prefix_negation_anchors_reject_target_group_change(original, rewritten):
    integrity = check_integrity(original, rewritten, language="en")

    assert integrity.status == IntegrityStatus.FAILED
    assert "negation_scopes_changed" in {issue.code for issue in integrity.issues}
    assert "group a" in " ".join(integrity.anchors_before["negation_scopes"]).lower()
    assert "group b" in " ".join(integrity.anchors_after["negation_scopes"]).lower()


@pytest.mark.parametrize(
    ("original", "rewritten", "language"),
    [
        (
            "Group A is higher than Group B.",
            "Group A remains higher than Group B.",
            "en",
        ),
        ("A组高于B组。", "A组仍然高于B组。", "zh"),
    ],
)
def test_relation_anchors_allow_scope_preserving_local_paraphrases(
    original, rewritten, language
):
    assert check_integrity(original, rewritten, language=language).status == IntegrityStatus.PASSED


@pytest.mark.asyncio
async def test_candidate_selection_excludes_relation_swap_when_soft_gate_is_off(monkeypatch):
    original = "In 2020, group A is higher than B, while group C is lower than D."

    class RelationSwapProvider:
        async def rewrite(self, text, language, strength, options):
            if options["candidate_index"] == 1:
                return RewriteResult(
                    rewritten_text=(
                        "In 2020, group A is lower than B, while group C is higher than D."
                    ),
                    raw={},
                    provider="test",
                )
            return RewriteResult(
                rewritten_text=(
                    "In 2020, group A remains higher than B; group C remains lower than D."
                ),
                raw={},
                provider="test",
            )

    monkeypatch.setattr("app.services.task_runner._candidate_count", lambda *args: 2)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)
    segment = __import__("app.models.document", fromlist=["Segment"]).Segment(
        seg_id=2, type="paragraph", text=original
    )

    result = await _rewrite_with_retry(
        RelationSwapProvider(),
        segment,
        language="en",
        strength="standard",
        context={"section_kind": "results"},
    )

    assert "remains higher" in result.rewritten_text
    assert segment.quality_report is not None
    assert segment.quality_report.selected_candidate == 2
    assert segment.quality_report.candidate_scores[0]["integrity_status"] == "failed"


@pytest.mark.parametrize(
    ("original", "rewritten", "language"),
    [
        ("结果并不支持替代解释。", "结果不支持替代解释。", "zh"),
        (
            "The result does not support the alternative.",
            "The result doesn't support the alternative.",
            "en",
        ),
    ],
)
def test_equivalent_negation_forms_share_a_canonical_anchor(original, rewritten, language):
    integrity = check_integrity(original, rewritten, language=language)

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.anchors_before["negations"] == ["negation"]
    assert integrity.anchors_after["negations"] == ["negation"]


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        ("结果未显示显著差异。", "结果显示显著差异。"),
        ("样本无异常值。", "样本存在异常值。"),
        ("该关系并非正向。", "该关系属于正向。"),
    ],
)
def test_chinese_negation_prefixes_are_hard_anchors(original, rewritten):
    integrity = check_integrity(original, rewritten, language="zh")

    assert integrity.status == IntegrityStatus.FAILED
    assert "negations_changed" in {issue.code for issue in integrity.issues}


def test_chinese_lexical_prefixes_are_not_misclassified_as_negation():
    integrity = check_integrity(
        "无人机采用非线性模型估计未知参数。",
        "该无人机通过非线性模型估计未知参数。",
        language="zh",
    )

    assert integrity.anchors_before["negations"] == []
    assert integrity.anchors_after["negations"] == []


def test_unicode_minus_is_preserved_as_a_numeric_sign():
    integrity = check_integrity(
        "The estimated effect was −5%.",
        "The estimated effect was 5%.",
        language="en",
    )

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["numbers"] == ["-5%"]
    assert integrity.anchors_after["numbers"] == ["5%"]


@pytest.mark.parametrize(
    ("original", "rewritten", "language", "protected_terms"),
    [
        ("The panel covers 2015-2023.", "The panel covers 2015–2023.", "en", []),
        ("Prior studies [12-14] support this.", "Prior studies [12–14] support this.", "en", []),
        ("We estimate the DID Model.", "We estimate the DID   Model.", "en", ["DID Model"]),
    ],
)
def test_integrity_allows_range_dash_and_protected_term_spacing_formats(
    original, rewritten, language, protected_terms
):
    integrity = check_integrity(
        original,
        rewritten,
        language=language,
        protected_terms=protected_terms,
    )

    assert integrity.status == IntegrityStatus.PASSED


@pytest.mark.parametrize(
    ("original", "rewritten", "expected_before", "expected_after"),
    [
        (
            "Prior work (Smith et al 2020) supports the result.",
            "The result follows prior work (Jones et al., 2020).",
            ["Smith"],
            ["Jones"],
        ),
        (
            "Prior work (Smith and Jones 2020) supports the result.",
            "Prior work (Smith and Brown, 2020) supports the result.",
            ["Smith", "Jones"],
            ["Smith", "Brown"],
        ),
        (
            "既有研究（张三等 2020）支持该结论。",
            "既有研究（李四等，2020）支持该结论。",
            ["张三"],
            ["李四"],
        ),
    ],
)
def test_citation_author_replacement_is_a_hard_anchor(
    original, rewritten, expected_before, expected_after
):
    language = "zh" if "张三" in original else "en"
    integrity = check_integrity(original, rewritten, language=language)

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["authors"] == expected_before
    assert integrity.anchors_after["authors"] == expected_after


def test_citation_punctuation_variants_keep_author_anchor_and_plain_names_are_ignored():
    citation = check_integrity(
        "Prior work (Smith et al 2020) supports this.",
        "This follows prior work (Smith et al., 2020).",
        language="en",
    )
    prose = check_integrity(
        "Smith discussed the model in 2020.",
        "In 2020, Smith discussed the model.",
        language="en",
    )

    assert citation.status == IntegrityStatus.PASSED
    assert citation.anchors_before["authors"] == ["Smith"]
    assert prose.status == IntegrityStatus.PASSED
    assert prose.anchors_before["authors"] == []


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        ("Smith (2020) reports this result.", "Jones (2020) reports this result."),
        (
            "Smith et al. (2020) report this result.",
            "Jones et al. (2020) report this result.",
        ),
    ],
)
def test_narrative_citation_author_replacement_is_a_hard_anchor(original, rewritten):
    integrity = check_integrity(original, rewritten, language="en")

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["authors"] == ["Smith"]
    assert integrity.anchors_after["authors"] == ["Jones"]
    assert "authors_changed" in {issue.code for issue in integrity.issues}


@pytest.mark.parametrize(
    ("original", "rewritten", "expected_before", "expected_after"),
    [
        ("张三（2020）报告了该结果。", "李四（2020）报告了该结果。", ["张三"], ["李四"]),
        (
            "张三等（2020）报告了该结果。",
            "李四等（2020）报告了该结果。",
            ["张三"],
            ["李四"],
        ),
        (
            "张三、李四（2020）报告了该结果。",
            "李四、张三（2020）报告了该结果。",
            ["张三", "李四"],
            ["李四", "张三"],
        ),
    ],
)
def test_chinese_narrative_citation_author_change_is_a_hard_anchor(
    original, rewritten, expected_before, expected_after
):
    integrity = check_integrity(original, rewritten, language="zh")

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["authors"] == expected_before
    assert integrity.anchors_after["authors"] == expected_after
    assert "authors_changed" in {issue.code for issue in integrity.issues}


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        ("根据张三等（2020）的研究，该结论成立。", "根据李四等（2020）的研究，该结论成立。"),
        (
            "已有研究援引张三等（2020）的发现。",
            "已有研究援引李四等（2020）的发现。",
        ),
        ("参照张三等（2020），本文采用该方法。", "参照李四等（2020），本文采用该方法。"),
        ("由 张三等（2020）提出该观点。", "由 李四等（2020）提出该观点。"),
    ],
)
def test_chinese_narrative_author_change_in_explicit_citation_context_is_hard(
    original, rewritten
):
    integrity = check_integrity(original, rewritten, language="zh")

    assert integrity.status == IntegrityStatus.FAILED
    assert integrity.anchors_before["authors"] == ["张三"]
    assert integrity.anchors_after["authors"] == ["李四"]
    assert "authors_changed" in {issue.code for issue in integrity.issues}


@pytest.mark.parametrize("prefix", ["截至", "约", "3月份", "模型", "方法"])
def test_chinese_narrative_author_detection_ignores_time_and_prose_prefixes(prefix):
    integrity = check_integrity(
        f"样本信息显示{prefix}（2020）保持不变。",
        f"样本信息显示，{prefix}（2020）保持不变。",
        language="zh",
    )

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.anchors_before["authors"] == []
    assert integrity.anchors_after["authors"] == []


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        ("相关研究（2020）讨论了该问题。", "相关工作（2020）讨论了该问题。"),
        ("该项工作（2020）讨论了该问题。", "同期水平（2020）讨论了该问题。"),
    ],
)
def test_chinese_narrative_author_detection_ignores_continuous_prose_phrases(
    original, rewritten
):
    integrity = check_integrity(original, rewritten, language="zh")

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.anchors_before["authors"] == []
    assert integrity.anchors_after["authors"] == []


@pytest.mark.parametrize(
    ("original", "rewritten", "language"),
    [
        (
            "The study began (January 2020).",
            "The study began in January 2020.",
            "en",
        ),
        ("样本期（截至2020）保持不变。", "样本期截至2020保持不变。", "zh"),
    ],
)
def test_parenthetical_date_expressions_are_not_citations(original, rewritten, language):
    integrity = check_integrity(original, rewritten, language=language)

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.anchors_before["authors"] == []
    assert integrity.anchors_before["citations"] == []


def test_common_non_negative_word_does_not_create_a_chinese_negation_anchor():
    integrity = check_integrity(
        "结果非常显著。",
        "结果高度显著。",
        language="zh",
    )

    assert integrity.status == IntegrityStatus.PASSED
    assert integrity.anchors_before["negations"] == []
    assert integrity.anchors_after["negations"] == []


def test_quality_gate_fails_segment_on_redline_when_enabled(monkeypatch):
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: True)

    class TamperProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_BAD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: TamperProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_BAD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed_with_errors"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "failed"


def test_quality_gate_passes_good_rewrite_when_enabled(monkeypatch):
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: True)

    class GoodProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_GOOD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: GoodProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_GOOD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "done"
    assert seg["rewritten"] == _GOOD_REWRITE


def test_zh_standard_prompt_includes_local_humanizer_addendum():
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="standard",
    )

    prompt = options["system_prompt"]
    assert "Local Scientific Humanizer Strategy" in prompt
    assert "humanizer-zh-academic" in prompt
    assert "纯净输出" in prompt
    assert "不列修改说明" in prompt
    assert options["humanizer_sources"]


def test_en_prompt_does_not_include_zh_humanizer_addendum():
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="en",
        strength="standard",
    )

    assert "Local Scientific Humanizer Strategy" not in options["system_prompt"]
    assert options.get("humanizer_sources") == []


def test_zh_literature_prompt_uses_scientific_humanized_profile():
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="strong",
        section_kind="literature_review",
        source_text="首先，相关研究表明该机制具有重要意义。",
    )

    assert options["humanizer_profile"] == "zh_scientific_humanized"
    assert options["section_kind"] == "literature_review"
    assert "Local Scientific Humanizer Strategy" in options["system_prompt"]
    assert "chinese-de-aigc" in options["system_prompt"]
    assert "humanize-cn-balanced" in options["system_prompt"]
    assert "不新增事实" in options["system_prompt"]


def test_zh_methods_prompt_uses_conservative_profile():
    options = build_rewrite_options(
        seg_id=2,
        segment_type="paragraph",
        language="zh",
        strength="strong",
        section_kind="methods",
        source_text="本文采用固定效应模型估计变量之间的关系。",
    )

    assert options["humanizer_profile"] == "zh_scientific_conservative"
    assert options["section_kind"] == "methods"
    assert "不要把方法、公式、变量和结果改成口语化解释" in options["system_prompt"]
    assert "humanize-cn-balanced" not in options["system_prompt"]
    assert "强力改写策略" not in options["system_prompt"]


def test_zh_methods_strong_uses_conservative_standard_base_prompt():
    options = build_rewrite_options(
        seg_id=2,
        segment_type="paragraph",
        language="zh",
        strength="strong",
        section_kind="methods",
        source_text="本文采用固定效应模型估计变量之间的关系。",
    )

    prompt = options["system_prompt"]
    assert options["humanizer_profile"] == "zh_scientific_conservative"
    assert options["requested_strategy_strength"] == "aggressive"
    assert options["strategy_strength"] == "standard"
    assert options["prompt_profile"] == "zh_standard_academic_rewrite"
    assert options["temperature"] == 0.6
    assert options["top_p"] == 0.90
    assert "不要把方法、公式、变量和结果改成口语化解释" in prompt
    assert "强力改写策略" not in prompt
    assert "彻底重组句子结构" not in prompt
    assert "深度改变表达方式" not in prompt
    assert "大幅度的\"人性化改写\"" not in prompt


def test_zh_literature_strong_keeps_strong_base_prompt():
    options = build_rewrite_options(
        seg_id=1,
        segment_type="paragraph",
        language="zh",
        strength="strong",
        section_kind="literature_review",
        source_text="首先，相关研究表明该机制具有重要意义。",
    )

    assert options["humanizer_profile"] == "zh_scientific_humanized"
    assert options["requested_strategy_strength"] == "aggressive"
    assert options["strategy_strength"] == "aggressive"
    assert options["prompt_profile"] == "zh_strong_academic_rewrite"
    assert options["temperature"] == 0.8
    assert "强力改写策略" in options["system_prompt"]


def test_en_strategy_does_not_attach_zh_humanizer_profile():
    options = build_rewrite_options(
        seg_id=3,
        segment_type="paragraph",
        language="en",
        strength="standard",
        section_kind="discussion",
        source_text="This finding is important.",
    )

    assert options.get("humanizer_profile") in (None, "non_zh_passthrough")
    assert options.get("humanizer_sources") == []
    assert "Local Scientific Humanizer Strategy" not in options["system_prompt"]


def test_strategy_options_passed_to_provider(monkeypatch):
    seen = {}

    class CapturingProvider:
        async def rewrite(self, text, language, strength, options):
            seen.update(options)
            return RewriteResult(rewritten_text=f"ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: CapturingProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes(["普通段落内容。"]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "strong", "protected_seg_ids": []},
    ).json()["task_id"]
    client.get(f"/api/tasks/{task_id}")
    assert seen["strategy_strength"] == "aggressive"
    assert seen["temperature"] == 0.8
    assert seen["prompt_profile"] == "zh_strong_academic_rewrite"


def test_single_author_numbered_reference_entry_remains_protected():
    examples = [
        "1. 张三. 某研究[J]. 2020.",
        "1、张三. 某研究[J]. 2020.",
        "2. Wang, L. Optical coherence in layered media[J]. 2021.",
    ]

    for text in examples:
        result = classify_protection(text)
        assert result.is_protected is True, text


def test_numbered_body_paragraph_with_subject_stays_unprotected():
    examples = [
        "1. 本文围绕大学生数字素养展开分析，并进一步讨论其影响机制。",
        "2、研究结果显示，该方法在复杂场景下仍具有稳定表现。",
        # 旧规则的"中文名,中文名"分支会把这类正文句误保护（v1.0 F-4 回归）。
        "3、张华认为，该方法有效。",
        # 主语+动词+逗号 且含年份的正文句也不应被误判为编号参考文献。
        "1. 王某指出，该方法自2020年起被广泛使用。",
    ]

    for text in examples:
        result = classify_protection(text)
        assert result.is_protected is False, text
