import base64
import re
import uuid
import zipfile
from io import BytesIO

import fitz
from docx import Document as DocxDocument
from docx.document import Document as DocxDocumentType
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.exceptions import InvalidXmlError
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError

from app.models.document import Document, Placeholder, Segment
from app.services.strategy import classify_protection


class UnsupportedFileTypeError(ValueError):
    pass


def parse_document(content: bytes, filename: str) -> Document:
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix not in {"docx", "pdf", "txt"}:
        raise UnsupportedFileTypeError("不支持的文件类型，请上传 DOCX、PDF 或 TXT 文件。")
    if not content:
        raise ValueError("文件为空，请上传包含内容的文件。")

    if suffix == "docx":
        document = parse_docx(content, filename)
    elif suffix == "pdf":
        document = parse_pdf(content, filename)
    elif suffix == "txt":
        document = parse_txt(content, filename)
    if not document.segments:
        raise ValueError("文件不包含可处理的文本内容。")
    _apply_protection(document)
    return document


def _apply_protection(document: Document) -> None:
    """Mark obvious reference/formula/code segments protected via the DeepSeek
    classifier. Runs before segmentation so protected segments are not split."""
    for segment in document.segments:
        if not segment.text.strip():
            continue
        outcome = classify_protection(
            segment.text, seg_type=segment.type, level=segment.level
        )
        if outcome.is_protected:
            segment.protected = True


def parse_docx(content: bytes, filename: str) -> Document:
    try:
        return _parse_docx(content, filename)
    except (
        zipfile.BadZipFile,
        PackageNotFoundError,
        XMLSyntaxError,
        InvalidXmlError,
        KeyError,
    ):
        raise ValueError("无法读取 DOCX 文件，请确认文件未损坏。") from None


def _parse_docx(content: bytes, filename: str) -> Document:
    source = DocxDocument(BytesIO(content))
    parsed = Document(doc_id=str(uuid.uuid4()), filename=filename, language=_guess_language_from_bytes(content))
    last_seg_id = -1
    paragraph_index = 0
    table_index = 0

    for block in _iter_block_items(source):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            level = _heading_level(block)
            has_equation = _has_omml_equation(block)
            has_field = _has_word_field(block)
            # An equation-only or simple-field-only paragraph can have no text in
            # python-docx but must still become a protected segment for export.
            if text or has_equation or has_field:
                if text:
                    segment_text = text
                elif has_equation:
                    segment_text = _equation_text(block)
                else:
                    segment_text = _field_text(block)
                parsed.segments.append(
                    Segment(
                        seg_id=len(parsed.segments),
                        type="heading" if level else "paragraph",
                        level=level,
                        text=segment_text,
                        # Titles, formulas, and Word fields are protected at parse
                        # time so provider/manual rewrites cannot corrupt their XML.
                        protected=bool(level) or has_equation or has_field,
                        source_ref=f"p:{paragraph_index}",
                    )
                )
                last_seg_id = parsed.segments[-1].seg_id
            for image_ref, content_type, data_base64 in _extract_images(block):
                parsed.placeholders.append(
                    Placeholder(
                        after_seg_id=last_seg_id,
                        kind="image",
                        ref=image_ref,
                        content_type=content_type,
                        data_base64=data_base64,
                    )
                )
            paragraph_index += 1
        elif isinstance(block, Table):
            cell_seg_ids: list[int] = []
            physical_cell_segments: dict[object, int] = {}
            for row_index, row in enumerate(block.rows):
                for col_index, cell in enumerate(row.cells):
                    physical_cell = cell._tc
                    existing_seg_id = physical_cell_segments.get(physical_cell)
                    if existing_seg_id is not None:
                        cell_seg_ids.append(existing_seg_id)
                        continue
                    cell_text = cell.text.strip()
                    cell_has_equation = any(
                        _has_omml_equation(paragraph) for paragraph in cell.paragraphs
                    )
                    cell_has_field = any(
                        _has_word_field(paragraph) for paragraph in cell.paragraphs
                    )
                    if cell_text:
                        segment_text = cell_text
                    elif cell_has_equation:
                        equation_parts = [
                            _equation_text(paragraph)
                            for paragraph in cell.paragraphs
                            if _has_omml_equation(paragraph)
                        ]
                        segment_text = " ".join(equation_parts).strip() or "[公式]"
                    elif cell_has_field:
                        field_parts = [
                            _field_text(paragraph)
                            for paragraph in cell.paragraphs
                            if _has_word_field(paragraph)
                        ]
                        segment_text = " ".join(field_parts).strip() or "[域]"
                    else:
                        segment_text = ""
                    seg_id = len(parsed.segments)
                    parsed.segments.append(
                        Segment(
                            seg_id=seg_id,
                            type="table_cell",
                            level=None,
                            text=segment_text,
                            # A blank cell still occupies a placeholder grid
                            # coordinate but is not rewrite content. OMML-only
                            # and field cells are structural XML, not prose.
                            # Mixed text+OMML cells remain editable so the
                            # run-aware rebuilder can preserve their formula.
                            protected=(
                                cell_has_field
                                or not cell_text
                            ),
                            source_ref=f"tbl:{table_index}:{row_index}:{col_index}",
                        )
                    )
                    physical_cell_segments[physical_cell] = seg_id
                    cell_seg_ids.append(seg_id)
            parsed.placeholders.append(
                Placeholder(
                    after_seg_id=last_seg_id,
                    kind="table",
                    ref=f"table-{len(parsed.placeholders) + 1}",
                    rows=len(block.rows),
                    cols=len(block.columns),
                    cell_seg_ids=cell_seg_ids,
                )
            )
            table_index += 1

    return parsed


def parse_pdf(content: bytes, filename: str) -> Document:
    parsed = Document(doc_id=str(uuid.uuid4()), filename=filename, language=_guess_language_from_bytes(content))
    try:
        with fitz.open(stream=content, filetype="pdf") as pdf:
            for page_number, page in enumerate(pdf, start=1):
                for paragraph in _split_plain_text(page.get_text("text")):
                    parsed.segments.append(
                        Segment(
                            seg_id=len(parsed.segments),
                            type="paragraph",
                            level=None,
                            text=paragraph,
                        )
                    )
                parsed.meta.setdefault("pages", page_number)
    except fitz.FileDataError:
        raise ValueError("无法读取 PDF 文件，请确认文件未损坏。") from None
    return parsed


def parse_txt(content: bytes, filename: str) -> Document:
    text = content.decode("utf-8-sig", errors="ignore")
    parsed = Document(doc_id=str(uuid.uuid4()), filename=filename, language=_guess_language(text))
    for paragraph in _split_plain_text(text):
        parsed.segments.append(Segment(seg_id=len(parsed.segments), type="paragraph", level=None, text=paragraph))
    return parsed


def _iter_block_items(parent: DocxDocumentType):
    for child in parent.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def _heading_level(paragraph: Paragraph) -> int | None:
    style_name = (paragraph.style.name if paragraph.style else "").strip().lower()
    match = re.search(r"(?:heading|标题)\s*(\d+)$", style_name)
    if not match:
        return None
    return int(match.group(1))


def _has_omml_equation(paragraph: Paragraph) -> bool:
    return bool(
        paragraph._element.xpath(
            ".//*[local-name()='oMath' or local-name()='oMathPara']"
        )
    )


def _has_word_field(paragraph: Paragraph) -> bool:
    return bool(paragraph._element.xpath(".//w:fldChar | .//w:fldSimple"))


def _field_text(paragraph: Paragraph) -> str:
    texts = paragraph._element.xpath(".//w:t/text()")
    joined = "".join(part for part in texts if part)
    return joined.strip() or "[域]"


def _equation_text(paragraph: Paragraph) -> str:
    texts = paragraph._element.xpath(
        ".//*[local-name()='oMath' or local-name()='oMathPara']//*[local-name()='t']/text()"
    )
    joined = "".join(part for part in texts if part)
    return joined.strip() or "[公式]"


def _extract_images(paragraph: Paragraph) -> list[tuple[str, str | None, str]]:
    images: list[tuple[str, str | None, str]] = []
    for blip in paragraph._element.xpath(".//*[local-name()='blip']"):
        rel_id = blip.get(qn("r:embed"))
        if not rel_id:
            continue
        image_part = paragraph.part.related_parts.get(rel_id)
        if image_part is None:
            continue
        images.append(
            (
                rel_id,
                getattr(image_part, "content_type", None),
                base64.b64encode(image_part.blob).decode("ascii"),
            )
        )
    return images


def _split_plain_text(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"\n\s*\n|(?<=。)\s*\n|(?<=\.)\s*\n", text) if part.strip()]


def _guess_language_from_bytes(content: bytes) -> str:
    return _guess_language(content[:4096].decode("utf-8", errors="ignore"))


def _guess_language(text: str) -> str:
    return "zh" if re.search(r"[\u4e00-\u9fff]", text) else "en"
