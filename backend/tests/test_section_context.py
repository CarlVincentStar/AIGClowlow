from app.models.document import Document, Segment
from app.services.section_context import (
    infer_section_kind,
    section_context_for_segment,
)


def test_infer_section_kind_from_common_chinese_headings():
    assert infer_section_kind("摘要") == "abstract"
    assert infer_section_kind("一、引言") == "introduction"
    assert infer_section_kind("2 文献综述") == "literature_review"
    assert infer_section_kind("研究假设") == "hypothesis"
    assert infer_section_kind("数据来源与变量说明") == "data"
    assert infer_section_kind("计量模型设定") == "model"
    assert infer_section_kind("基准回归结果") == "results"
    assert infer_section_kind("机制分析") == "mechanism"
    assert infer_section_kind("异质性分析") == "heterogeneity"
    assert infer_section_kind("稳健性检验") == "robustness"
    assert infer_section_kind("讨论") == "discussion"
    assert infer_section_kind("结论与展望") == "conclusion"


def test_section_context_uses_nearest_previous_heading():
    document = Document(
        doc_id="d",
        filename="paper.docx",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            Segment(seg_id=1, type="paragraph", text="首先，相关研究主要关注两个方向。"),
            Segment(seg_id=2, type="heading", level=1, text="研究方法"),
            Segment(seg_id=3, type="paragraph", text="本文采用固定效应模型进行估计。"),
        ],
    )

    lit = section_context_for_segment(document, document.segments[1])
    methods = section_context_for_segment(document, document.segments[3])

    assert lit["section_kind"] == "literature_review"
    assert lit["section_heading"] == "文献综述"
    assert methods["section_kind"] == "methods"
    assert methods["section_heading"] == "研究方法"


def test_unknown_section_stays_unknown_without_heading_signal():
    document = Document(
        doc_id="d",
        filename="paper.txt",
        language="zh",
        segments=[Segment(seg_id=1, type="paragraph", text="普通段落。")],
    )

    context = section_context_for_segment(document, document.segments[0])

    assert context["section_kind"] == "unknown"
    assert context["section_heading"] == ""
