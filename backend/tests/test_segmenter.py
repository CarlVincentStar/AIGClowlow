from app.models.document import Document, Placeholder, Segment
from app.services.segmenter import split_document_segments, split_long_segments


def test_split_document_segments_preserves_source_ref_for_docx_export_merge():
    document = Document(
        doc_id="doc-1",
        filename="paper.docx",
        segments=[
            Segment(
                seg_id=0,
                type="paragraph",
                level=None,
                text="第一句很长。第二句也很长。第三句继续补充。",
                source_ref="p:0",
            )
        ],
    )

    split_document_segments(document, max_chars=8)

    assert len(document.segments) > 1
    assert {segment.source_ref for segment in document.segments} == {"p:0"}


def test_split_long_segments_keeps_order_and_max_chars():
    original = Segment(
        seg_id=0,
        type="paragraph",
        level=None,
        text="第一句比较长，需要被保留。第二句也比较长，需要进入下一段。第三句收尾。",
    )

    segments = split_long_segments([original], max_chars=18)

    assert [segment.seg_id for segment in segments] == [0, 1, 2]
    assert all(len(segment.text) <= 18 for segment in segments)
    assert "".join(segment.text for segment in segments) == original.text
    assert all(segment.type == "paragraph" for segment in segments)


def test_split_long_segments_leaves_short_and_protected_segments_unchanged():
    segments = [
        Segment(seg_id=0, type="heading", level=1, text="摘要"),
        Segment(seg_id=1, type="paragraph", level=None, text="不改写引用内容", protected=True),
    ]

    result = split_long_segments(segments, max_chars=8)

    assert result == segments


def test_split_document_segments_remaps_table_placeholder_ids():
    document = Document(
        doc_id="doc-1",
        filename="paper.docx",
        segments=[
            Segment(seg_id=0, type="paragraph", level=None, text="第一句很长很长。第二句也很长很长。"),
            Segment(seg_id=1, type="table_cell", level=None, text="左"),
            Segment(seg_id=2, type="table_cell", level=None, text="右"),
        ],
        placeholders=[
            Placeholder(after_seg_id=0, kind="table", ref="table-1", rows=1, cols=2, cell_seg_ids=[1, 2])
        ],
    )

    split_document_segments(document, max_chars=9)

    assert [segment.text for segment in document.segments] == ["第一句很长很长。", "第二句也很长很长。", "左", "右"]
    assert document.placeholders[0].after_seg_id == 1
    assert document.placeholders[0].cell_seg_ids == [2, 3]
