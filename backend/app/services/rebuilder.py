import base64
from io import BytesIO

from docx import Document as DocxDocument

from app.models.document import Document, Placeholder, Segment
from app.services.docx_runs import replace_cell_text, replace_paragraph_text
from app.services.segment_state import export_text


DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def build_docx(document: Document, source_bytes: bytes | None = None) -> bytes:
    """Build the exported DOCX.

    When the document originated from a ``.docx`` upload we still have the original
    package bytes, so we clone that package and only refill mapped paragraph/cell
    text. This preserves styles, formulas (OMML), images, headers/footers and
    table formatting that an empty rebuild would otherwise lose. TXT/PDF uploads
    have no source package and fall back to the synthesized path.
    """
    if source_bytes:
        return _build_docx_from_source(document, source_bytes)
    return _build_docx_synthesized(document)


def _build_docx_synthesized(document: Document) -> bytes:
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


def _build_docx_from_source(document: Document, source_bytes: bytes) -> bytes:
    output_doc = DocxDocument(BytesIO(source_bytes))
    paragraph_map = _segments_by_source_ref(document, "p:")
    table_map = _segments_by_source_ref(document, "tbl:")

    for index, paragraph in enumerate(output_doc.paragraphs):
        source_ref = f"p:{index}"
        if source_ref not in paragraph_map:
            continue
        segments = paragraph_map[source_ref]
        # Protected headings, formulas, and fields are never mutated, so their
        # original runs and structural XML stay intact.
        if any(segment.protected for segment in segments):
            continue
        original_model_text = "".join(segment.text for segment in segments)
        target_text = "".join(_segment_text(segment) for segment in segments)
        if target_text == original_model_text:
            continue
        replace_paragraph_text(paragraph, target_text)

    for table_index, table in enumerate(output_doc.tables):
        seen_physical_cells: set[object] = set()
        for row_index, row in enumerate(table.rows):
            for col_index, cell in enumerate(row.cells):
                physical_cell = cell._tc
                if physical_cell in seen_physical_cells:
                    continue
                seen_physical_cells.add(physical_cell)
                source_ref = f"tbl:{table_index}:{row_index}:{col_index}"
                segments = table_map.get(source_ref)
                if not segments or any(segment.protected for segment in segments):
                    continue
                original_model_text = "".join(segment.text for segment in segments)
                target_text = "".join(_segment_text(segment) for segment in segments)
                if target_text == original_model_text:
                    continue
                replace_cell_text(cell, target_text)

    stream = BytesIO()
    output_doc.save(stream)
    return stream.getvalue()


def _segments_by_source_ref(document: Document, prefix: str) -> dict[str, list[Segment]]:
    grouped: dict[str, list[Segment]] = {}
    for segment in document.segments:
        if segment.source_ref and segment.source_ref.startswith(prefix):
            grouped.setdefault(segment.source_ref, []).append(segment)
    return grouped


def build_txt(document: Document) -> bytes:
    """Plain-text export.

    Table cells used to be dropped entirely, so a docx with tables exported a
    txt missing that content. Now tables are rebuilt from their placeholders at
    the same anchor position used by the synthesized docx path: cells are emitted
    row-major, tab-separated within a row, one row per line, and the whole table
    block is blank-line separated from surrounding paragraphs. TXT/PDF uploads
    have no placeholders, so this reduces to the original paragraph join.
    """
    placeholders_by_anchor: dict[int, list[Placeholder]] = {}
    table_segment_ids: set[int] = set()
    for placeholder in document.placeholders:
        placeholders_by_anchor.setdefault(placeholder.after_seg_id, []).append(placeholder)
        if placeholder.kind == "table":
            table_segment_ids.update(placeholder.cell_seg_ids)

    segment_map = {segment.seg_id: segment for segment in document.segments}
    blocks: list[str] = []

    def emit_placeholders(anchor: int) -> None:
        for placeholder in placeholders_by_anchor.get(anchor, []):
            block = _txt_table_block(placeholder, segment_map)
            if block:
                blocks.append(block)

    # Tables anchored before the first segment (after_seg_id == -1).
    emit_placeholders(-1)

    for segment in document.segments:
        # Table cells are rendered as part of their table block, not inline.
        if segment.seg_id in table_segment_ids:
            continue
        text = export_text(segment)
        if text:
            blocks.append(text)
        emit_placeholders(segment.seg_id)

    return "\n\n".join(blocks).encode("utf-8")


def _txt_table_block(placeholder: Placeholder, segment_map: dict[int, Segment]) -> str:
    """Render a table placeholder as tab-separated, row-major plain text.

    Non-table placeholders (images/equations) have no plain-text body and are
    skipped. Newlines inside a cell are flattened so each table row stays on one
    line and column alignment by tab is preserved.
    """
    if placeholder.kind != "table":
        return ""
    cols = placeholder.cols or 1
    rows: list[str] = []
    row_cells: list[str] = []
    for index, seg_id in enumerate(placeholder.cell_seg_ids):
        segment = segment_map.get(seg_id)
        cell_text = export_text(segment) if segment is not None else ""
        row_cells.append(" ".join(cell_text.split()))
        if (index + 1) % cols == 0:
            rows.append("\t".join(row_cells))
            row_cells = []
    if row_cells:  # trailing partial row when cell count isn't a multiple of cols
        rows.append("\t".join(row_cells))
    return "\n".join(rows)


def _append_segment(output_doc: DocxDocument, segment: Segment) -> None:
    text = export_text(segment)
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
        replace_cell_text(
            table.cell(row_index, col_index), export_text(segment_map[seg_id])
        )


def _segment_text(segment: Segment) -> str:
    """Export-time text decision; delegated to the segment state rules."""
    return export_text(segment)
