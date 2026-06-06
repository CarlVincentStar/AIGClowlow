import base64
from io import BytesIO

from docx import Document as DocxDocument

from app.models.document import Document, Placeholder, Segment


DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def build_docx(document: Document) -> bytes:
    output_doc = DocxDocument()
    placeholders_by_anchor: dict[int, list[Placeholder]] = {}
    table_segment_ids = set()
    for placeholder in document.placeholders:
        placeholders_by_anchor.setdefault(placeholder.after_seg_id, []).append(placeholder)
        if placeholder.kind == "table":
            table_segment_ids.update(placeholder.cell_seg_ids)

    for placeholder in placeholders_by_anchor.get(-1, []):
        _append_placeholder(output_doc, document, placeholder)

    for segment in document.segments:
        if segment.seg_id in table_segment_ids:
            continue
        _append_segment(output_doc, segment)
        for placeholder in placeholders_by_anchor.get(segment.seg_id, []):
            _append_placeholder(output_doc, document, placeholder)

    stream = BytesIO()
    output_doc.save(stream)
    return stream.getvalue()


def build_txt(document: Document) -> bytes:
    lines = [_segment_text(segment) for segment in document.segments if segment.type != "table_cell"]
    return "\n\n".join(lines).encode("utf-8")


def _append_segment(output_doc: DocxDocument, segment: Segment) -> None:
    text = _segment_text(segment)
    if not text:
        return
    if segment.type == "heading":
        output_doc.add_heading(text, level=segment.level or 1)
    else:
        output_doc.add_paragraph(text)


def _append_placeholder(output_doc: DocxDocument, document: Document, placeholder: Placeholder) -> None:
    if placeholder.kind == "table":
        _append_table(output_doc, document, placeholder)
    elif placeholder.kind == "image" and placeholder.data_base64:
        run = output_doc.add_paragraph().add_run()
        run.add_picture(BytesIO(base64.b64decode(placeholder.data_base64)))
    elif placeholder.kind == "equation":
        output_doc.add_paragraph("[equation]")


def _append_table(output_doc: DocxDocument, document: Document, placeholder: Placeholder) -> None:
    rows = placeholder.rows or 1
    cols = placeholder.cols or 1
    table = output_doc.add_table(rows=rows, cols=cols)
    segment_map = {segment.seg_id: segment for segment in document.segments}
    for index, seg_id in enumerate(placeholder.cell_seg_ids):
        row_index, col_index = divmod(index, cols)
        if row_index >= rows:
            break
        table.cell(row_index, col_index).text = _segment_text(segment_map[seg_id])


def _segment_text(segment: Segment) -> str:
    return segment.rewritten if segment.rewritten is not None else segment.text
