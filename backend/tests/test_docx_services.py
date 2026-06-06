from io import BytesIO

from docx import Document as DocxDocument

from app.services.parser import parse_docx
from app.services.rebuilder import build_docx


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
