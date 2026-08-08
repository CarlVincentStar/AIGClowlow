import base64
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document as DocxDocument
from docx.enum.text import WD_BREAK
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from app.models.provider import RewriteResult
from app.services.parser import parse_document, parse_docx
from app.services.rebuilder import build_docx, build_txt
from app.services.store import save_document, save_task
from app.services.task_runner import run_rewrite_task


def _add_omml_equation(paragraph, text="E=mc2"):
    omath = OxmlElement("m:oMath")
    run = OxmlElement("m:r")
    text_node = OxmlElement("m:t")
    text_node.text = text
    run.append(text_node)
    omath.append(run)
    paragraph._p.append(omath)


def _add_hyperlink(paragraph, text: str) -> None:
    relationship_id = paragraph.part.relate_to(
        "https://example.com", RT.HYPERLINK, is_external=True
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    style = OxmlElement("w:rStyle")
    style.set(qn("w:val"), "Hyperlink")
    properties.append(style)
    run.append(properties)
    text_node = OxmlElement("w:t")
    text_node.text = text
    run.append(text_node)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _add_complex_page_field(paragraph) -> None:
    paragraph.add_run("Page ")
    for field_type in ("begin", None, "separate", "result", "end"):
        run = OxmlElement("w:r")
        if field_type in {"begin", "separate", "end"}:
            field_char = OxmlElement("w:fldChar")
            field_char.set(qn("w:fldCharType"), field_type)
            run.append(field_char)
        elif field_type == "result":
            text = OxmlElement("w:t")
            text.text = "1"
            run.append(text)
        else:
            instruction = OxmlElement("w:instrText")
            instruction.set(qn("xml:space"), "preserve")
            instruction.text = " PAGE "
            run.append(instruction)
        paragraph._p.append(run)
    paragraph.add_run(" of document")


def _add_simple_page_field(paragraph) -> None:
    paragraph.add_run("Page ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), " PAGE ")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)
    paragraph.add_run(" of document")


def _merged_table_docx_bytes(orientation: str) -> bytes:
    doc = DocxDocument()
    if orientation == "horizontal":
        table = doc.add_table(rows=1, cols=2)
        merged = table.cell(0, 0).merge(table.cell(0, 1))
    else:
        table = doc.add_table(rows=2, cols=1)
        merged = table.cell(0, 0).merge(table.cell(1, 0))
    merged.text = ""
    merged.paragraphs[0].add_run("Merged cell").bold = True
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def _paragraph_xml(docx_bytes: bytes, index: int) -> bytes:
    document = DocxDocument(BytesIO(docx_bytes))
    return document.paragraphs[index]._p.xml.encode("utf-8")


def _cell_text(cell) -> str:
    return "".join(paragraph.text for paragraph in cell.paragraphs)


_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _document_xml(docx_bytes: bytes) -> str:
    with ZipFile(BytesIO(docx_bytes)) as package:
        return package.read("word/document.xml").decode("utf-8")


def _sample_docx_bytes() -> bytes:
    doc = DocxDocument()
    doc.add_heading("论文标题", level=1)
    doc.add_paragraph("这是第一段正文。")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "表格左"
    table.cell(0, 1).text = "表格右"
    doc.add_paragraph("这是第二段正文。")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def test_parse_docx_extracts_heading_paragraphs_and_table_placeholder():
    parsed = parse_docx(_sample_docx_bytes(), filename="paper.docx")

    assert parsed.filename == "paper.docx"
    assert [(segment.type, segment.level, segment.text) for segment in parsed.segments] == [
        ("heading", 1, "论文标题"),
        ("paragraph", None, "这是第一段正文。"),
        ("table_cell", None, "表格左"),
        ("table_cell", None, "表格右"),
        ("paragraph", None, "这是第二段正文。"),
    ]
    assert parsed.placeholders[0].kind == "table"
    assert parsed.placeholders[0].after_seg_id == 1


def test_build_docx_uses_rewritten_or_original_text_and_recreates_table():
    parsed = parse_docx(_sample_docx_bytes(), filename="paper.docx")
    parsed.segments[1].rewritten = "这是改写后的第一段。"
    parsed.segments[2].rewritten = "改写左"
    parsed.segments[3].rewritten = "改写右"

    output = build_docx(parsed)
    rebuilt = DocxDocument(BytesIO(output))

    assert [paragraph.text for paragraph in rebuilt.paragraphs if paragraph.text] == [
        "论文标题",
        "这是改写后的第一段。",
        "这是第二段正文。",
    ]
    assert rebuilt.tables[0].cell(0, 0).text == "改写左"
    assert rebuilt.tables[0].cell(0, 1).text == "改写右"


def test_parse_docx_marks_headings_protected_and_adds_source_refs():
    doc = DocxDocument()
    doc.add_heading("论文标题", level=1)
    doc.add_paragraph("正文第一段。")
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="paper.docx")

    assert parsed.segments[0].type == "heading"
    assert parsed.segments[0].protected is True
    assert parsed.segments[0].source_ref == "p:0"
    assert parsed.segments[1].source_ref == "p:1"


def test_parse_docx_marks_equation_paragraph_protected():
    doc = DocxDocument()
    doc.add_paragraph("公式如下：")
    equation_para = doc.add_paragraph()
    _add_omml_equation(equation_para)
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="formula.docx")

    formula_segments = [segment for segment in parsed.segments if segment.source_ref == "p:1"]
    assert formula_segments
    assert formula_segments[0].protected is True
    assert formula_segments[0].text in {"[公式]", "E=mc2"}


@pytest.mark.asyncio
async def test_blank_and_omml_only_table_cells_skip_provider_and_survive_export(monkeypatch):
    doc = DocxDocument()
    table = doc.add_table(rows=1, cols=3)
    blank_cell = table.cell(0, 0)
    formula_cell = table.cell(0, 1)
    _add_omml_equation(formula_cell.paragraphs[0], "x")
    table.cell(0, 2).text = "需要改写的正文内容。"
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    source_formula_xml = etree.tostring(
        DocxDocument(BytesIO(source_bytes)).tables[0].cell(0, 1)._tc.xpath(".//m:oMath")[0]
    )
    calls: list[str] = []

    class CapturingProvider:
        async def rewrite(self, text, language, strength, options):
            calls.append(text)
            return RewriteResult(
                rewritten_text=("正文内容已经改写。" if text.strip() else "演示填充"),
                raw={},
                provider="test",
            )

    parsed = parse_document(source_bytes, filename="table-special-cells.docx")
    placeholder = parsed.placeholders[0]
    assert placeholder.cell_seg_ids == [0, 1, 2]
    assert placeholder.rows == 1
    assert placeholder.cols == 3
    blank_segment, formula_segment, body_segment = parsed.segments
    assert blank_segment.source_ref == "tbl:0:0:0"
    assert formula_segment.source_ref == "tbl:0:0:1"
    assert body_segment.source_ref == "tbl:0:0:2"
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: CapturingProvider())
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)
    save_document(parsed, source_bytes=source_bytes)
    save_task(
        "table-special-task",
        {
            "task_id": "table-special-task",
            "doc_id": parsed.doc_id,
            "status": "queued",
            "processed": 0,
            "total": 0,
            "logs": [],
        },
    )

    await run_rewrite_task(
        "table-special-task",
        parsed.doc_id,
        "zh",
        "standard",
        [],
    )

    body_segment.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt_table = DocxDocument(BytesIO(output)).tables[0]
    assert rebuilt_table.cell(0, 0).text == blank_cell.text == ""
    assert rebuilt_table.cell(0, 1).text == formula_cell.text == ""
    assert rebuilt_table.cell(0, 2).text == "正文内容已经改写。"
    rebuilt_formula_xml = etree.tostring(
        rebuilt_table.cell(0, 1)._tc.xpath(".//m:oMath")[0]
    )
    assert rebuilt_formula_xml == source_formula_xml
    assert "演示" not in _document_xml(output)
    assert calls == ["需要改写的正文内容。"]
    assert blank_segment.protected is True
    assert formula_segment.protected is True
    assert blank_segment.status == "skipped"
    assert formula_segment.status == "skipped"
    assert body_segment.status == "done"


def test_build_docx_from_source_preserves_equation_xml_and_updates_body_text():
    doc = DocxDocument()
    doc.add_heading("不可改标题", level=1)
    doc.add_paragraph("需要改写的正文。")
    equation_para = doc.add_paragraph()
    _add_omml_equation(equation_para, "x=1")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="formula.docx")
    parsed.segments[1].rewritten = "已经改写的正文。"
    parsed.segments[1].accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))

    assert [p.text for p in rebuilt.paragraphs if p.text] == ["不可改标题", "已经改写的正文。"]
    assert "m:oMath" in _document_xml(output)
    assert "[equation]" not in _document_xml(output)


def test_build_docx_from_source_merges_split_segments_into_original_paragraph():
    doc = DocxDocument()
    doc.add_paragraph("第一句。第二句。")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="split.docx")
    parsed.segments = [
        parsed.segments[0].model_copy(update={"seg_id": 0, "text": "第一句。", "rewritten": "改写第一句。", "accepted": True}),
        parsed.segments[0].model_copy(update={"seg_id": 1, "text": "第二句。", "rewritten": "改写第二句。", "accepted": True}),
    ]

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))

    assert rebuilt.paragraphs[0].text == "改写第一句。改写第二句。"


def test_docx_export_preserves_protected_heading_text_and_style():
    """v1.0 Task 4: protected heading keeps both its text AND its heading style
    after a body-only rewrite is exported through the source package."""
    doc = DocxDocument()
    doc.add_heading("论文标题", level=1)
    doc.add_paragraph("正文需要改写。")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="styled.docx")
    body = next(seg for seg in parsed.segments if seg.type == "paragraph")
    body.rewritten = "正文已被改写。"
    body.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))

    heading_para = rebuilt.paragraphs[0]
    assert heading_para.text == "论文标题"
    assert heading_para.style.name.lower().startswith("heading")
    assert any(p.text == "正文已被改写。" for p in rebuilt.paragraphs)


def test_txt_export_uses_original_for_rejected_segment_with_stale_rewrite():
    """v1.1 export policy: a manually rejected segment (accepted=False) exports
    its original text even if `rewritten` still holds stale provider data."""
    doc = DocxDocument()
    doc.add_paragraph("保留的原文。")
    doc.add_paragraph("正常改写的段。")
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="reject.docx")
    rejected = parsed.segments[0]
    rejected.status = "done"
    rejected.accepted = False
    rejected.rewritten = "陈旧的机器改写"  # stale data that must NOT export
    accepted = parsed.segments[1]
    accepted.status = "done"
    accepted.accepted = True
    accepted.rewritten = "已接受的改写。"

    text = build_txt(parsed).decode("utf-8")
    assert "保留的原文。" in text
    assert "陈旧的机器改写" not in text
    assert "已接受的改写。" in text


def test_docx_export_uses_original_for_rejected_segment_with_stale_rewrite():
    """Same policy through the source-package DOCX path."""
    doc = DocxDocument()
    doc.add_paragraph("保留的原文。")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="reject.docx")
    segment = parsed.segments[0]
    segment.status = "done"
    segment.accepted = False
    segment.rewritten = "陈旧的机器改写"

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))
    assert [p.text for p in rebuilt.paragraphs if p.text] == ["保留的原文。"]


def test_txt_export_includes_table_cells_in_row_major_order():
    """P2-4: TXT export must keep table content (it used to be dropped)."""
    doc = DocxDocument()
    doc.add_paragraph("表格前的段落。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "甲"
    table.cell(0, 1).text = "乙"
    table.cell(1, 0).text = "丙"
    table.cell(1, 1).text = "丁"
    doc.add_paragraph("表格后的段落。")
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="table.docx")
    text = build_txt(parsed).decode("utf-8")

    # All four cells present, in row-major order.
    positions = [text.index(cell) for cell in ("甲", "乙", "丙", "丁")]
    assert positions == sorted(positions)
    # Tab-separated within each row.
    assert "甲\t乙" in text
    assert "丙\t丁" in text
    # Table sits between the surrounding paragraphs.
    assert text.index("表格前的段落。") < text.index("甲")
    assert text.index("丁") < text.index("表格后的段落。")


def test_txt_export_uses_rewritten_accepted_table_cell():
    """An accepted cell rewrite exports its rewritten text in TXT too."""
    doc = DocxDocument()
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "原甲"
    table.cell(0, 1).text = "原乙"
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="table.docx")
    left = next(seg for seg in parsed.segments if seg.source_ref == "tbl:0:0:0")
    left.status = "done"
    left.rewritten = "改甲"
    left.accepted = True

    text = build_txt(parsed).decode("utf-8")
    assert "改甲" in text
    assert "原甲" not in text
    assert "原乙" in text


def test_docx_export_rewrites_only_target_table_cell():
    """v1.0 Task 4: rewriting one table cell must not change unrelated cells."""
    doc = DocxDocument()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "甲"
    table.cell(0, 1).text = "乙"
    table.cell(1, 0).text = "丙"
    table.cell(1, 1).text = "丁"
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="table.docx")
    target = next(seg for seg in parsed.segments if seg.source_ref == "tbl:0:1:0")
    target.rewritten = "丙改"
    target.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))
    cells = rebuilt.tables[0]
    assert cells.cell(1, 0).text == "丙改"
    assert cells.cell(0, 0).text == "甲"
    assert cells.cell(0, 1).text == "乙"
    assert cells.cell(1, 1).text == "丁"


def test_docx_export_preserves_inline_run_properties_hyperlink_and_drawing():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    paragraph.add_run("普通文本")
    paragraph.add_run("加粗文本").bold = True
    paragraph.add_run("斜体文本").italic = True
    paragraph.add_run("下标").font.subscript = True
    paragraph.add_run("上标").font.superscript = True
    _add_hyperlink(paragraph, "链接文本")
    paragraph.add_run().add_picture(BytesIO(_ONE_PIXEL_PNG))
    untouched = doc.add_paragraph()
    untouched.add_run("保持").bold = True
    untouched.add_run("原样").italic = True
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    untouched_xml = _paragraph_xml(source_bytes, 1)

    parsed = parse_docx(source_bytes, filename="runs.docx")
    target = next(segment for segment in parsed.segments if segment.source_ref == "p:0")
    accepted_text = "改写后的正文保留原有行内结构与链接。"
    target.rewritten = accepted_text
    target.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt = DocxDocument(BytesIO(output))
    result = rebuilt.paragraphs[0]

    assert result.text == accepted_text
    assert len(result._p.xpath("./w:r | ./w:hyperlink/w:r")) == 7
    assert len(result._p.xpath("./w:r/w:rPr/w:b")) == 1
    assert len(result._p.xpath("./w:r/w:rPr/w:i")) == 1
    assert len(result._p.xpath("./w:r/w:rPr/w:vertAlign[@w:val='subscript']")) == 1
    assert len(result._p.xpath("./w:r/w:rPr/w:vertAlign[@w:val='superscript']")) == 1
    assert len(result._p.xpath("./w:hyperlink/w:r/w:rPr/w:rStyle")) == 1
    assert len(result._p.xpath(".//w:drawing")) == 1
    assert _paragraph_xml(output, 1) == untouched_xml


def test_docx_export_preserves_page_and_column_breaks_without_weighting_them():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    structural_run = paragraph.add_run("ab")
    structural_run.add_break(WD_BREAK.PAGE)
    structural_run.add_text("c")
    structural_run.add_break(WD_BREAK.COLUMN)
    structural_run.add_text("d")
    paragraph.add_run("ef").bold = True
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="structural-breaks.docx")
    parsed.segments[0].rewritten = "WXYZ12"
    parsed.segments[0].accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    result = DocxDocument(BytesIO(output)).paragraphs[0]

    assert result.text == "WXYZ12"
    assert [run.text for run in result.runs] == ["WXYZ", "12"]
    assert [
        element.get(qn("w:type")) for element in result._p.xpath(".//w:br")
    ] == ["page", "column"]


def test_docx_export_keeps_text_regions_around_structural_break_boundaries():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    run = paragraph.add_run("ab")
    run.add_break(WD_BREAK.PAGE)
    run.add_text("cd")
    run.add_break(WD_BREAK.COLUMN)
    run.add_text("ef")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="break-regions.docx")
    parsed.segments[0].rewritten = "ABCDEFGHIJKL"
    parsed.segments[0].accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    result_run = DocxDocument(BytesIO(output)).paragraphs[0].runs[0]
    child_signature = [
        ("text", child.text)
        if child.tag == qn("w:t")
        else ("break", child.get(qn("w:type")))
        for child in result_run._r
    ]

    assert child_signature == [
        ("text", "ABCD"),
        ("break", "page"),
        ("text", "EFGH"),
        ("break", "column"),
        ("text", "IJKL"),
    ]


def test_docx_export_does_not_mutate_runs_when_accepted_text_is_unchanged():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    paragraph.add_run("原始").bold = True
    paragraph.add_run("文本").italic = True
    _add_hyperlink(paragraph, "链接")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    original_xml = _paragraph_xml(source_bytes, 0)

    parsed = parse_docx(source_bytes, filename="unchanged.docx")
    segment = parsed.segments[0]
    segment.rewritten = segment.text
    segment.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)

    assert _paragraph_xml(output, 0) == original_xml


def test_docx_noop_export_preserves_paragraph_xml_with_edge_whitespace():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    paragraph.add_run("  abc  ").bold = True
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    original_xml = _paragraph_xml(source_bytes, 0)

    parsed = parse_docx(source_bytes, filename="whitespace.docx")

    output = build_docx(parsed, source_bytes=source_bytes)

    assert DocxDocument(BytesIO(output)).paragraphs[0].text == "  abc  "
    assert _paragraph_xml(output, 0) == original_xml


def test_docx_noop_export_preserves_table_cell_xml_with_edge_whitespace():
    doc = DocxDocument()
    cell = doc.add_table(rows=1, cols=1).cell(0, 0)
    cell.paragraphs[0].add_run("  abc  ").italic = True
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    source_cell = DocxDocument(BytesIO(source_bytes)).tables[0].cell(0, 0)
    original_xml = source_cell._tc.xml

    parsed = parse_docx(source_bytes, filename="cell-whitespace.docx")

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt_cell = DocxDocument(BytesIO(output)).tables[0].cell(0, 0)

    assert rebuilt_cell.text == "  abc  "
    assert rebuilt_cell._tc.xml == original_xml


@pytest.mark.parametrize(
    "accepted_text",
    [
        "短文",
        "扩展后的改写文本需要确保字符完整没有任何丢失或重复",
    ],
)
def test_docx_export_preserves_exact_text_for_extreme_rewrite_lengths(accepted_text):
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    paragraph.add_run("甲乙").bold = True
    paragraph.add_run("丙丁戊").italic = True
    paragraph.add_run("己庚辛壬癸").font.subscript = True
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()

    parsed = parse_docx(source_bytes, filename="length.docx")
    parsed.segments[0].rewritten = accepted_text
    parsed.segments[0].accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    result = DocxDocument(BytesIO(output)).paragraphs[0]

    assert "".join(run.text for run in result.runs) == accepted_text
    assert len(result.runs) == 3
    assert result.runs[0].bold is True
    assert result.runs[1].italic is True
    assert result.runs[2].font.subscript is True


def test_docx_export_preserves_multi_paragraph_table_cell_runs_drawing_and_omml():
    doc = DocxDocument()
    table = doc.add_table(rows=1, cols=2)
    target_cell = table.cell(0, 0)
    first = target_cell.paragraphs[0]
    first.add_run("甲")
    first.add_run("乙").bold = True
    first.add_run().add_picture(BytesIO(_ONE_PIXEL_PNG))
    second = target_cell.add_paragraph()
    second.add_run("丙丁").italic = True
    _add_omml_equation(second, "x=1")
    untouched_cell = table.cell(0, 1)
    untouched_cell.paragraphs[0].add_run("不变").bold = True
    untouched_cell.add_paragraph("单元格")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    source_doc = DocxDocument(BytesIO(source_bytes))
    source_target = source_doc.tables[0].cell(0, 0)
    drawing_xml = etree.tostring(source_target._tc.xpath(".//w:drawing")[0])
    equation_xml = etree.tostring(source_target._tc.xpath(".//m:oMath")[0])
    untouched_xml = source_doc.tables[0].cell(0, 1)._tc.xml

    parsed = parse_docx(source_bytes, filename="table-runs.docx")
    target = next(
        segment for segment in parsed.segments if segment.source_ref == "tbl:0:0:0"
    )
    accepted_text = "扩展后的表格单元格正文"
    target.rewritten = accepted_text
    target.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    rebuilt_cell = DocxDocument(BytesIO(output)).tables[0].cell(0, 0)
    rebuilt_untouched = DocxDocument(BytesIO(output)).tables[0].cell(0, 1)

    assert len(rebuilt_cell.paragraphs) == 2
    assert _cell_text(rebuilt_cell) == accepted_text
    assert len(rebuilt_cell._tc.xpath(".//w:r")) == 4
    assert len(rebuilt_cell._tc.xpath(".//w:rPr/w:b")) == 1
    assert len(rebuilt_cell._tc.xpath(".//w:rPr/w:i")) == 1
    assert len(rebuilt_cell._tc.xpath(".//w:drawing")) == 1
    assert len(rebuilt_cell._tc.xpath(".//m:oMath")) == 1
    assert etree.tostring(rebuilt_cell._tc.xpath(".//w:drawing")[0]) == drawing_xml
    assert etree.tostring(rebuilt_cell._tc.xpath(".//m:oMath")[0]) == equation_xml
    assert rebuilt_untouched._tc.xml == untouched_xml


def test_docx_export_leaves_protected_heading_and_formula_xml_untouched():
    doc = DocxDocument()
    doc.add_heading("受保护标题", level=1)
    formula = doc.add_paragraph()
    _add_omml_equation(formula, "y=2")
    doc.add_paragraph("需要改写的正文")
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    heading_xml = _paragraph_xml(source_bytes, 0)
    formula_xml = _paragraph_xml(source_bytes, 1)

    parsed = parse_docx(source_bytes, filename="protected.docx")
    for segment in parsed.segments:
        segment.rewritten = "不应覆盖受保护内容" if segment.protected else "正文已改写"
        segment.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)

    assert _paragraph_xml(output, 0) == heading_xml
    assert _paragraph_xml(output, 1) == formula_xml


@pytest.mark.parametrize(
    "field_builder", [_add_complex_page_field, _add_simple_page_field]
)
def test_parse_docx_marks_field_bearing_paragraphs_protected(field_builder):
    doc = DocxDocument()
    field_builder(doc.add_paragraph())
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="field.docx")

    assert len(parsed.segments) == 1
    assert parsed.segments[0].protected is True


def test_parse_docx_keeps_field_only_simple_paragraph_as_protected_segment():
    doc = DocxDocument()
    paragraph = doc.add_paragraph()
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), " PAGE ")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "7"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)
    stream = BytesIO()
    doc.save(stream)

    parsed = parse_docx(stream.getvalue(), filename="field-only.docx")

    assert len(parsed.segments) == 1
    assert parsed.segments[0].text == "7"
    assert parsed.segments[0].protected is True


def test_docx_export_defensively_preserves_dirty_complex_field_xml_and_order():
    doc = DocxDocument()
    _add_complex_page_field(doc.add_paragraph())
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    original_xml = _paragraph_xml(source_bytes, 0)

    parsed = parse_docx(source_bytes, filename="complex-field.docx")
    segment = parsed.segments[0]
    segment.protected = False
    segment.rewritten = "dirty accepted rewrite"
    segment.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)
    result = DocxDocument(BytesIO(output)).paragraphs[0]

    assert _paragraph_xml(output, 0) == original_xml
    assert [
        field.get(qn("w:fldCharType"))
        for field in result._p.xpath(".//w:fldChar")
    ] == ["begin", "separate", "end"]
    assert result._p.xpath("string(.//w:instrText)") == " PAGE "
    assert result._p.xpath("string(./w:r[w:t='1']/w:t)") == "1"
    assert "dirty accepted rewrite" not in result.text


def test_docx_export_defensively_preserves_dirty_simple_field_xml():
    doc = DocxDocument()
    _add_simple_page_field(doc.add_paragraph())
    stream = BytesIO()
    doc.save(stream)
    source_bytes = stream.getvalue()
    original_xml = _paragraph_xml(source_bytes, 0)

    parsed = parse_docx(source_bytes, filename="simple-field.docx")
    segment = parsed.segments[0]
    segment.protected = False
    segment.rewritten = "dirty accepted rewrite"
    segment.accepted = True

    output = build_docx(parsed, source_bytes=source_bytes)

    assert _paragraph_xml(output, 0) == original_xml
    assert "dirty accepted rewrite" not in DocxDocument(BytesIO(output)).paragraphs[0].text


@pytest.mark.parametrize("orientation", ["horizontal", "vertical"])
def test_parse_docx_deduplicates_merged_cells_by_physical_cell(orientation):
    parsed = parse_docx(
        _merged_table_docx_bytes(orientation), filename=f"{orientation}-merge.docx"
    )

    assert len(parsed.segments) == 1
    assert parsed.segments[0].source_ref == "tbl:0:0:0"
    assert parsed.placeholders[0].cell_seg_ids == [0, 0]


@pytest.mark.parametrize(
    ("orientation", "later_source_ref"),
    [
        ("horizontal", "tbl:0:0:1"),
        ("vertical", "tbl:0:1:0"),
    ],
)
def test_docx_export_uses_first_coordinate_for_legacy_merged_cell_segments(
    orientation, later_source_ref
):
    source_bytes = _merged_table_docx_bytes(orientation)
    parsed = parse_docx(source_bytes, filename=f"{orientation}-legacy.docx")
    first = parsed.segments[0].model_copy(
        update={"rewritten": "FIRST", "accepted": True}
    )
    later = parsed.segments[0].model_copy(
        update={
            "seg_id": 1,
            "source_ref": later_source_ref,
            "rewritten": "LATER",
            "accepted": True,
        }
    )
    parsed.segments = [first, later]

    output = build_docx(parsed, source_bytes=source_bytes)
    table = DocxDocument(BytesIO(output)).tables[0]

    assert table.cell(0, 0).text == "FIRST"
    assert any(
        run.bold is True for run in table.cell(0, 0).paragraphs[0].runs
    )
