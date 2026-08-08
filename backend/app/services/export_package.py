"""Review-safe ``.zip`` export package (v1.3).

Bundles the final polished docx + txt with a Markdown review report and a
machine-readable ``decisions.json`` (per-segment status / accept-reject /
quality action). The package never includes API keys, request headers, or
provider raw payloads.
"""

from __future__ import annotations

import json
import unicodedata
import zipfile
from io import BytesIO

from app.models.document import Document
from app.services.document_quality import (
    build_document_quality_summary,
    build_quality_report_markdown,
)
from app.services.rebuilder import build_docx, build_txt


DOCX_FIDELITY_NOTE = """

## DOCX 格式说明
- 使用原始 DOCX 导出时，系统会保留文档包、段落、表格、图片和公式结构；TXT/PDF 来源生成的新 DOCX 无法继承原文档结构。
- 改写文本的行内样式根据原始 run 区域按字符比例近似映射。文本长度变化时，强调位置可能偏移，导出后仍需复核。
"""


def _safe_member_stem(filename: str) -> str:
    """Return a flat, control-free ZIP member stem while preserving Unicode."""

    basename = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    basename = "".join(
        char
        for char in basename
        if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    )
    stem = basename.rsplit(".", 1)[0] if "." in basename else basename
    stem = stem.replace("/", "").replace("\\", "")
    while ".." in stem:
        stem = stem.replace("..", "_")
    stem = stem.strip(" .")
    return stem or "document"


def build_export_package(document: Document, source_bytes: bytes | None = None) -> bytes:
    buffer = BytesIO()
    stem = _safe_member_stem(document.filename)
    summary = build_document_quality_summary(document)
    decisions = {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "summary": summary,
        "segments": [
            {
                "seg_id": segment.seg_id,
                "type": segment.type,
                "status": segment.status,
                "protected": segment.protected,
                "accepted": segment.accepted,
                "quality_action": segment.quality_report.action if segment.quality_report else None,
                "quality_issues": segment.quality_report.issues if segment.quality_report else [],
                "evidence_level": (
                    segment.quality_report.evidence_level if segment.quality_report else None
                ),
                "meaning_check_status": (
                    segment.quality_report.meaning_check_status if segment.quality_report else None
                ),
                "overall_score": (
                    segment.quality_report.overall_score if segment.quality_report else None
                ),
                "risk_before": (
                    segment.quality_report.risk_before if segment.quality_report else None
                ),
                "risk_after": (
                    segment.quality_report.risk_after if segment.quality_report else None
                ),
                "risk_delta": (
                    segment.quality_report.risk_delta if segment.quality_report else None
                ),
            }
            for segment in document.segments
        ],
    }
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{stem}_润色.docx", build_docx(document, source_bytes=source_bytes))
        archive.writestr(f"{stem}_润色.txt", build_txt(document))
        review_markdown = build_quality_report_markdown(document).rstrip()
        archive.writestr("quality_report.md", review_markdown + DOCX_FIDELITY_NOTE)
        archive.writestr("decisions.json", json.dumps(decisions, ensure_ascii=False, indent=2))
    return buffer.getvalue()
