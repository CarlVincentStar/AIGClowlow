import zipfile
from io import BytesIO

from backend.tools.compare_docx_quality import analyze_text_pair
from app.models.document import Document, Segment
from app.services.export_package import build_export_package


def test_analyze_text_pair_flags_wrapper_and_length_growth():
    original = "根据傅里叶光学理论，透镜焦距会影响波前传播和能量分布。" * 3
    rewritten = (
        "透镜焦距改变后，波前传播路径和能量分布都会随之变化。" * 3
        + "### 主要改写操作说明 1. 句法深度重组。"
        + "额外说明。" * 30
    )

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["original_chars"] == len(original)
    assert metrics["rewritten_chars"] == len(rewritten)
    assert metrics["length_ratio"] > 1.2
    assert metrics["wrapper_hits"]
    assert metrics["risk_level"] in {"high", "medium"}


def test_analyze_text_pair_counts_ai_phrase_reduction():
    original = "综上所述，该方法具有重要意义。由此可见，研究仍需进一步推进。"
    rewritten = "该方法的价值主要体现在样本解释力上，后续仍需扩大数据来源。"

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["original_ai_phrase_hits_total"] > metrics["rewritten_ai_phrase_hits_total"]
    assert metrics["risk_level"] == "low"


def test_analyze_text_pair_reports_sentence_rhythm_and_connectors():
    original = "此外，本文认为该方法具有重要意义。其次，该机制能够充分说明问题。"
    rewritten = "这一方法的价值并不来自抽象意义。它更直接地体现在模型解释力的变化上。"

    metrics = analyze_text_pair(original, rewritten)

    assert "sentence_length_variance" in metrics
    assert "paragraph_initial_connector_hits" in metrics
    assert metrics["original_ai_phrase_hits_total"] > metrics["rewritten_ai_phrase_hits_total"]


def test_analyze_text_pair_flags_academic_tone_drift():
    original = "该模型用于估计变量之间的关系。"
    rewritten = "至于这个模型呢，它其实就是把变量之间的关系摊开来看。"

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["academic_tone_hits"]
    assert metrics["risk_level"] in {"medium", "high"}


def test_export_review_explains_docx_structure_and_approximate_inline_style_mapping():
    document = Document(
        doc_id="doc-format-note",
        filename="paper.docx",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                text="原文",
                rewritten="改写",
                status="done",
                accepted=True,
            )
        ],
    )

    payload = build_export_package(document)

    with zipfile.ZipFile(BytesIO(payload)) as archive:
        report = archive.read("quality_report.md").decode("utf-8")

    assert "文档包、段落、表格、图片和公式结构" in report
    assert "行内样式" in report
    assert "近似映射" in report
    assert "强调位置" in report
    assert "仍需复核" in report
    assert "保证 100% 保真" not in report
