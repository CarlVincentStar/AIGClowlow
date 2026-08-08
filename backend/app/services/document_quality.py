"""Document-level quality summary and review report (v1.3).

Aggregates per-segment review state (accepted / rejected / failed / needs
review) and the average change ratio into a compact summary, and renders a
Markdown review report for the export package. None of these artifacts contain
API keys, request headers, or provider raw payloads.
"""

from __future__ import annotations

from statistics import mean
from typing import Any

from app.models.document import Document


def build_document_quality_summary(document: Document) -> dict[str, Any]:
    reports = [segment.quality_report for segment in document.segments if segment.quality_report]
    evidence_counts: dict[str, int] = {}
    for report in reports:
        evidence_counts[report.evidence_level] = evidence_counts.get(report.evidence_level, 0) + 1
    changed_ratios = [report.changed_ratio for report in reports]
    # v1.5 local AI-trace risk aggregation. Only reports that actually carry a
    # risk signal (zh runs) contribute; this is a writer-facing trend, never a
    # detector score.
    risk_before_values = [report.risk_before for report in reports if report.risk_before is not None]
    risk_after_values = [report.risk_after for report in reports if report.risk_after is not None]
    risk_delta_values = [report.risk_delta for report in reports if report.risk_delta is not None]
    return {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "total": len(document.segments),
        "done": sum(1 for segment in document.segments if segment.status == "done"),
        "protected": sum(
            1 for segment in document.segments if segment.protected or segment.status == "skipped"
        ),
        "failed": sum(1 for segment in document.segments if segment.status == "failed"),
        "accepted": sum(1 for segment in document.segments if segment.accepted is True),
        "rejected": sum(1 for segment in document.segments if segment.accepted is False),
        "review": sum(1 for report in reports if report.action in {"review", "retry", "fail"}),
        "average_changed_ratio": round(mean(changed_ratios), 4) if changed_ratios else 0.0,
        "average_risk_before": round(mean(risk_before_values), 2) if risk_before_values else None,
        "average_risk_after": round(mean(risk_after_values), 2) if risk_after_values else None,
        "average_risk_delta": round(mean(risk_delta_values), 2) if risk_delta_values else None,
        "evidence_counts": evidence_counts,
        "meaning_review_count": sum(
            1 for report in reports if report.meaning_check_status == "needs_review"
        ),
        "multi_candidate_segments": sum(
            1 for report in reports if (report.candidate_count or 1) > 1
        ),
        "issues": _top_issues(document),
        "rewrite_meta": document.meta.get("rewrite", {}),
    }


def _top_issues(document: Document) -> list[str]:
    counts: dict[str, int] = {}
    for segment in document.segments:
        if not segment.quality_report:
            continue
        for issue in segment.quality_report.issues:
            counts[issue] = counts.get(issue, 0) + 1
    return [issue for issue, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:10]]


def build_quality_report_markdown(document: Document, rewrite_meta: dict | None = None) -> str:
    summary = build_document_quality_summary(document)
    meta = rewrite_meta or document.meta.get("rewrite", {})
    evidence_counts = summary["evidence_counts"]
    active_evidence = {level for level, count in evidence_counts.items() if count > 0}
    demo_only = active_evidence == {"demo"}
    evidence_labels = {
        "demo": "演示数据",
        "local_heuristic": "本地启发式",
        "provider_review": "Provider 复核",
        "external_detector": "外部检测结果",
    }
    evidence_text = "、".join(
        f"{evidence_labels.get(level, level)} {evidence_counts[level]}"
        for level in sorted(active_evidence)
    ) or "无"
    if demo_only:
        disclosure = "演示数据，不提供质量结论。"
    elif "demo" in active_evidence:
        disclosure = "本报告包含演示数据；演示部分不提供质量结论，其余结果按各自证据来源复核。"
    elif active_evidence:
        disclosure = "报告结果须按标注的证据来源解释；未完成独立语义检查的内容仍需人工复核。"
    else:
        disclosure = "未评估：当前没有可用的质量证据。"
    lines = [
        f"# {document.filename} 复核报告",
        "",
        f"> {disclosure}",
        "",
        "## 文档概览",
        f"- 总段数：{summary['total']}",
        f"- 已接受：{summary['accepted']}",
        f"- 已拒绝：{summary['rejected']}",
        f"- 失败段：{summary['failed']}",
        f"- 需复核：{'未评估' if demo_only else summary['review']}",
        f"- 平均变化率：{summary['average_changed_ratio']:.1%}",
        f"- 平均表达模式提示变化：{summary['average_risk_delta'] if summary['average_risk_delta'] is not None else '未统计'}",
        f"- 证据等级：{evidence_text}",
        f"- 待人工语义复核：{summary['meaning_review_count']}",
        f"- 多候选择段数：{summary['multi_candidate_segments']}",
        "",
        "## 改写设置",
        f"- Provider：{meta.get('provider', 'unknown')}",
        f"- 语言：{meta.get('language', 'unknown')}",
        f"- 强度：{meta.get('strength', 'unknown')}",
        f"- 场景预设：{meta.get('preset', 'scientific_paper')}",
        f"- 保护术语：{', '.join(meta.get('protected_terms', [])) or '无'}",
        "",
        "## 主要复核问题",
    ]
    if demo_only:
        lines.append("- 演示数据未进行质量评估。")
    elif summary["issues"]:
        lines.extend(f"- {issue}" for issue in summary["issues"])
    else:
        lines.append("- 未记录具体问题；这不等同于质量通过，仍需按证据等级复核。")
    return "\n".join(lines).strip() + "\n"
