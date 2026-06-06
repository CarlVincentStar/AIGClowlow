import base64
import re
import uuid
from io import BytesIO

import fitz
from docx import Document as DocxDocument
from docx.document import Document as DocxDocumentType
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.models.document import Document, Placeholder, Segment
from app.services.strategy import classify_protection


def parse_document(content: bytes, filename: str) -> Document:
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix == "docx":
        document = parse_docx(content, filename)
    elif suffix == "pdf":
        document = parse_pdf(content, filename)
    elif suffix == "txt":
        document = parse_txt(content, filename)
    else:
        raise ValueError("Unsupported file type. Please upload .docx, .pdf, or .txt.")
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
    source = DocxDocument(BytesIO(content))
    parsed = Document(doc_id=str(uuid.uuid4()), filename=filename, language=_guess_language_from_bytes(content))
    last_seg_id = -1

    for block in _iter_block_items(source):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if text:
                level = _heading_level(block)
                parsed.segments.append(
                    Segment(
                        seg_id=len(parsed.segments),
                        type="heading" if level else "paragraph",
                        level=level,
                        text=text,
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
        elif isinstance(block, Table):
            cell_seg_ids: list[int] = []
            for row in block.rows:
                for cell in row.cells:
                    seg_id = len(parsed.segments)
                    parsed.segments.append(
                        Segment(seg_id=seg_id, type="table_cell", level=None, text=cell.text.strip())
                    )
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

    return parsed


def parse_pdf(content: bytes, filename: str) -> Document:
    parsed = Document(doc_id=str(uuid.uuid4()), filename=filename, language=_guess_language_from_bytes(content))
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
