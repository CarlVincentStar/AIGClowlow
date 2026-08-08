"""Run-aware text replacement for source-backed DOCX exports.

Rewritten text cannot retain exact semantic emphasis positions when its length
changes. These helpers keep the original paragraph, run, hyperlink, and run
property XML, and map new text onto the original text-bearing regions by
character proportion.
"""

from __future__ import annotations

from docx.oxml.ns import qn
from docx.oxml.text.run import _RunContentAppender
from docx.text.run import Run


_EDITABLE_TEXT_TAGS = {
    qn("w:cr"),
    qn("w:noBreakHyphen"),
    qn("w:ptab"),
    qn("w:t"),
    qn("w:tab"),
}


def replace_paragraph_text(paragraph, text: str) -> None:
    """Replace visible run text without rebuilding paragraph/run structure.

    Hyperlink-contained runs are included explicitly because ``paragraph.runs``
    only exposes direct child runs. Runs without visible text (for example an
    image-only run) are not assigned text and are left untouched. Field-bearing
    paragraphs are never edited because Word can overwrite their displayed
    result runs when updating the field.
    """
    if _has_field(paragraph):
        return

    runs = [Run(element, paragraph) for element in _run_elements(paragraph)]
    run_texts = [_editable_run_text(run) for run in runs]
    current_text = "".join(run_texts)
    if current_text == text:
        return

    text_runs = [
        (run, run_text) for run, run_text in zip(runs, run_texts) if run_text
    ]
    if not text_runs:
        if text:
            paragraph.add_run(text)
        return

    chunks = _distribute_text(text, [len(run_text) for _, run_text in text_runs])
    for (run, _), chunk in zip(text_runs, chunks):
        _replace_run_text(run, chunk)


def replace_cell_text(cell, text: str) -> None:
    """Distribute replacement text across existing cell paragraphs.

    Paragraph nodes are never removed. Original paragraph lengths determine the
    proportional regions, and the final text-bearing paragraph receives any
    integer-rounding remainder.
    """
    paragraphs = list(cell.paragraphs)
    if any(_has_field(paragraph) for paragraph in paragraphs):
        return

    current_text = "\n".join(paragraph.text for paragraph in paragraphs)
    if current_text == text:
        return

    text_paragraphs = [paragraph for paragraph in paragraphs if paragraph.text]
    if not text_paragraphs:
        replace_paragraph_text(paragraphs[0], text)
        return

    chunks = _distribute_text(
        text, [len(paragraph.text) for paragraph in text_paragraphs]
    )
    for paragraph, chunk in zip(text_paragraphs, chunks):
        replace_paragraph_text(paragraph, chunk)


def _run_elements(paragraph):
    """Return direct and hyperlink-contained runs in document order."""
    return paragraph._p.xpath("./w:r | ./w:hyperlink/w:r")


def _has_field(paragraph) -> bool:
    """Return whether a paragraph contains a complex or simple Word field."""
    return bool(paragraph._p.xpath(".//w:fldChar | .//w:fldSimple"))


def _editable_run_text(run: Run) -> str:
    """Read text while excluding page/column breaks from allocation weights."""
    return "".join(
        str(child) for child in run._r if _is_editable_text_child(child)
    )


def _is_editable_text_child(child) -> bool:
    if child.tag in _EDITABLE_TEXT_TAGS:
        return True
    if child.tag != qn("w:br"):
        return False
    return child.get(qn("w:type")) in {None, "textWrapping"}


def _is_structural_break(child) -> bool:
    return child.tag == qn("w:br") and not _is_editable_text_child(child)


def _distribute_text(text: str, weights: list[int]) -> list[str]:
    """Split ``text`` proportionally; the final region absorbs remainders."""
    if not weights:
        return []
    total_weight = sum(weights)
    if total_weight <= 0:
        return [""] * (len(weights) - 1) + [text]

    cursor = 0
    chunks: list[str] = []
    for weight in weights[:-1]:
        size = len(text) * weight // total_weight
        chunks.append(text[cursor : cursor + size])
        cursor += size
    chunks.append(text[cursor:])
    return chunks


def _replace_run_text(run: Run, text: str) -> None:
    """Replace textual child nodes while preserving all non-text run children."""
    run_element = run._r
    original_children = list(run_element)
    regions: list[list] = [[]]
    for child in original_children:
        if _is_structural_break(child):
            regions.append([])
        elif _is_editable_text_child(child):
            regions[-1].append(child)

    text_regions = [region for region in regions if region]
    text_children = [child for region in text_regions for child in region]
    text_child_set = set(text_children)
    anchors = []
    for region in text_regions:
        first_text_index = original_children.index(region[0])
        anchors.append(
            next(
                (
                    child
                    for child in original_children[first_text_index + 1 :]
                    if child not in text_child_set
                ),
                None,
            )
        )

    chunks = _distribute_text(
        text,
        [sum(len(str(child)) for child in region) for region in text_regions],
    )
    for child in text_children:
        run_element.remove(child)

    for chunk, anchor in zip(chunks, anchors):
        existing_child_count = len(run_element)
        _RunContentAppender.append_to_run_from_text(run_element, chunk)
        new_children = list(run_element)[existing_child_count:]
        if anchor is None:
            continue
        insertion_index = run_element.index(anchor)
        for offset, child in enumerate(new_children):
            run_element.remove(child)
            run_element.insert(insertion_index + offset, child)
