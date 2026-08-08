from app.models.document import Document, Segment
from app.services.document_diagnostics import build_document_diagnostics


def test_diagnostics_counts_sections_and_risks():
    document = Document(
        doc_id="doc1",
        filename="paper.docx",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="摘要", protected=True),
            Segment(seg_id=1, type="paragraph", text="综上所述，该机制具有重要意义。"),
            Segment(seg_id=2, type="heading", level=1, text="研究方法", protected=True),
            Segment(seg_id=3, type="paragraph", text="本文采用DID模型估计变量之间的关系。"),
        ],
    )

    diagnostics = build_document_diagnostics(document)

    assert diagnostics["doc_id"] == "doc1"
    assert diagnostics["segment_count"] == 4
    assert diagnostics["protected_count"] == 2
    assert diagnostics["editable_count"] == 2
    assert diagnostics["section_counts"]["abstract"] >= 1
    assert diagnostics["section_counts"]["methods"] >= 1
    assert diagnostics["risk_counts"]["four_char_cliche"] >= 1
    assert diagnostics["recommended_strength"] in {"standard", "strong"}
