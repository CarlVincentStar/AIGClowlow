"""Pre-run document diagnostics (v1.3).

Summarizes a freshly parsed document before any rewrite runs: how many
segments are editable vs auto-protected, which scientific sections were
recognized, which humanizer risk tags each segment carries, and a suggested
rewrite strength. This is a writer-facing planning aid; it never promises any
third-party detection outcome.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.models.document import Document
from app.services.humanizer_profile import detect_humanizer_risks
from app.services.section_context import section_context_for_segment


def build_document_diagnostics(document: Document) -> dict[str, Any]:
    protected_count = 0
    editable_count = 0
    section_counts: Counter[str] = Counter()
    risk_counts: Counter[str] = Counter()
    segment_rows: list[dict[str, Any]] = []

    for segment in document.segments:
        if segment.protected:
            protected_count += 1
        else:
            editable_count += 1
        context = section_context_for_segment(document, segment)
        section_kind = context.get("section_kind", "unknown")
        risks = detect_humanizer_risks(segment.text)
        section_counts[section_kind] += 1
        risk_counts.update(risks)
        segment_rows.append(
            {
                "seg_id": segment.seg_id,
                "type": segment.type,
                "protected": segment.protected,
                "section_kind": section_kind,
                "risk_tags": list(risks),
                "preview": segment.text[:120],
            }
        )

    high_risk_hits = sum(
        count for risk, count in risk_counts.items() if risk != "low_risk_scientific_fact"
    )
    recommended_strength = "strong" if high_risk_hits >= 3 else "standard"
    if editable_count <= 2:
        recommended_strength = "standard"

    warnings: list[str] = []
    if not editable_count:
        warnings.append("全部段落已被保护，本次不会调用改写服务。")
    if section_counts.get("unknown", 0) > max(1, len(document.segments) // 2):
        warnings.append("多数段落无法识别章节，建议检查标题结构或手动选择保守强度。")

    return {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "segment_count": len(document.segments),
        "protected_count": protected_count,
        "editable_count": editable_count,
        "section_counts": dict(sorted(section_counts.items())),
        "risk_counts": dict(sorted(risk_counts.items())),
        "recommended_strength": recommended_strength,
        "recommended_preset": "scientific_paper",
        "warnings": warnings,
        "segments": segment_rows,
    }
