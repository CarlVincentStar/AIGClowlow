import re

from app.models.document import Document, Segment


def split_document_segments(document: Document, max_chars: int) -> Document:
    remapped_segments: list[Segment] = []
    id_map: dict[int, list[int]] = {}

    for segment in document.segments:
        if segment.type == "table_cell" or segment.protected or len(segment.text) <= max_chars:
            new_segment = segment.model_copy(update={"seg_id": len(remapped_segments)})
            remapped_segments.append(new_segment)
            id_map[segment.seg_id] = [new_segment.seg_id]
            continue

        new_ids: list[int] = []
        for part in _split_text(segment.text, max_chars):
            new_segment = segment.model_copy(
                update={
                    "seg_id": len(remapped_segments),
                    "text": part,
                    "rewritten": None,
                    "status": "pending",
                    "error": None,
                }
            )
            remapped_segments.append(new_segment)
            new_ids.append(new_segment.seg_id)
        id_map[segment.seg_id] = new_ids

    for placeholder in document.placeholders:
        if placeholder.after_seg_id in id_map:
            placeholder.after_seg_id = id_map[placeholder.after_seg_id][-1]
        if placeholder.cell_seg_ids:
            placeholder.cell_seg_ids = [
                mapped_id
                for old_id in placeholder.cell_seg_ids
                for mapped_id in id_map.get(old_id, [old_id])
            ]

    document.segments = remapped_segments
    return document


def split_long_segments(segments: list[Segment], max_chars: int) -> list[Segment]:
    result: list[Segment] = []
    for segment in segments:
        if segment.protected or len(segment.text) <= max_chars:
            result.append(segment.model_copy(update={"seg_id": len(result)}))
            continue

        for part in _split_text(segment.text, max_chars):
            result.append(
                segment.model_copy(
                    update={
                        "seg_id": len(result),
                        "text": part,
                        "rewritten": None,
                        "status": "pending",
                        "error": None,
                    }
                )
            )
    return result


def _split_text(text: str, max_chars: int) -> list[str]:
    sentences = re.findall(r"[^。！？.!?；;]+[。！？.!?；;]?", text)
    if not sentences:
        sentences = [text]

    parts: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > max_chars:
            if current:
                parts.append(current)
                current = ""
            parts.extend(sentence[i : i + max_chars] for i in range(0, len(sentence), max_chars))
        elif current and len(current) + len(sentence) > max_chars:
            parts.append(current)
            current = sentence
        else:
            current += sentence
    if current:
        parts.append(current)
    return parts
