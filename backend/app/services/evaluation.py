"""v1.7 local document evaluation.

Pure functions that turn a rewritten :class:`Document` into a document /
segment / sentence level expression-pattern hints, built on the existing
:mod:`app.services.humanizer_signals` heuristics and the per-segment
``quality_report``. This local heuristic helps a user see which segments still
read as templated. It does not make a quality verdict.

``build_document_evaluation`` returns plain dicts so the router can wrap them in
:class:`app.models.evaluation.DocumentEvaluationResponse` and the unit tests can
assert on the structure directly.
"""

from __future__ import annotations

import re
from statistics import mean
from typing import Any

from app.models.document import Document, Segment
from app.services.humanizer_signals import compute_humanizer_signals


# Sentence-level risks are computed on a coarse split so a single long segment is
# broken into the same units the humanizer signals already reason about.
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？!?]+[。！？!?]?")

# Per-segment sentence risk lists are capped so a very long segment cannot blow up
# the evaluation payload; the highest-risk sentences are kept.
_MAX_SENTENCES = 12


def _evaluation_disclaimer(evidence_counts: dict[str, int]) -> str:
    active = {level for level, count in evidence_counts.items() if count > 0}
    if not active:
        return "未评估：当前没有可用的质量证据。"
    if active == {"demo"}:
        return "演示数据，不提供质量结论。"
    if active == {"external_detector"}:
        return "外部检测结果仅反映所接入检测器的返回值，仍需结合正文人工复核。"
    if active == {"provider_review"}:
        return "Provider 复核未包含独立语义检查，语义仍需人工确认。"
    if active == {"local_heuristic"}:
        return "本地启发式仅提供表达模式提示，用于辅助人工复核，不构成质量结论。"

    notes: list[str] = []
    if "demo" in active:
        notes.append("演示数据不提供质量结论")
    if "local_heuristic" in active:
        notes.append("本地启发式仅提供表达模式提示")
    if "provider_review" in active:
        notes.append("Provider 复核未包含独立语义检查")
    if "external_detector" in active:
        notes.append("外部检测结果仅反映所接入检测器的返回值")
    return "；".join(notes) + "；请按各证据来源人工复核。"


def _split_sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT_RE.findall(text or "") if part.strip()]


def _sentence_reasons(signals: Any) -> list[str]:
    reasons: list[str] = []
    if signals.ai_phrase_hits:
        reasons.append("AI 套话：" + "、".join(signals.ai_phrase_hits[:4]))
    if signals.connector_hits:
        reasons.append("模板化连接词：" + "、".join(signals.connector_hits[:4]))
    if signals.explanation_hits:
        reasons.append("疑似改写说明残留：" + "、".join(signals.explanation_hits[:3]))
    if signals.colloquial_hits:
        reasons.append("口语化表达：" + "、".join(signals.colloquial_hits[:3]))
    return reasons


def _sentence_risks(text: str) -> list[dict[str, Any]]:
    sentences = _split_sentences(text)
    risks: list[dict[str, Any]] = []
    for index, sentence in enumerate(sentences):
        signals = compute_humanizer_signals(sentence)
        risks.append(
            {
                "index": index,
                "text": sentence,
                "risk_score": signals.risk_score,
                "reasons": _sentence_reasons(signals),
            }
        )
    # Flat rhythm is a whole-segment property; surface it on the segment reasons,
    # not per sentence. Keep only the riskiest sentences to bound payload size.
    risks.sort(key=lambda row: (-row["risk_score"], row["index"]))
    kept = risks[:_MAX_SENTENCES]
    kept.sort(key=lambda row: row["index"])
    return kept


def _is_protected(segment: Segment) -> bool:
    return bool(segment.protected) or segment.status == "skipped"


def _segment_reasons(segment: Segment, action: str) -> list[str]:
    """Human-readable why-this-action notes, deduplicated and order-preserving."""
    reasons: list[str] = []
    report = segment.quality_report

    if action == "protected":
        reasons.append("保护段落，保持与原文一致，不参与改写或重试。")
        return reasons
    if action == "failed":
        reasons.append("改写失败，需要重新生成。")
        if segment.error:
            reasons.append(segment.error)
        return reasons
    if segment.status == "done" and not (segment.rewritten or "").strip():
        reasons.append("已处理但没有改写结果，建议复核。")

    if report is not None:
        if (
            report.risk_delta is not None
            and report.risk_delta < 0
            and report.risk_before is not None
            and report.risk_after is not None
        ):
            reasons.append(
                f"表达模式提示未下降（原文 {report.risk_before:.0f}，改写后 {report.risk_after:.0f}）。"
            )
        for issue in report.issues:
            if issue and issue not in reasons:
                reasons.append(issue)

    # Deduplicate while keeping order.
    seen: set[str] = set()
    unique: list[str] = []
    for reason in reasons:
        if reason not in seen:
            seen.add(reason)
            unique.append(reason)
    return unique


def _segment_action(segment: Segment) -> str:
    if _is_protected(segment):
        return "protected"
    if segment.status == "failed":
        return "failed"
    if segment.status == "done" and not (segment.rewritten or "").strip():
        return "review"

    report = segment.quality_report
    # Risk-not-reduced takes precedence: a rewrite that did not lower local
    # AI-trace risk is the primary retry candidate this feature targets.
    if report is not None and report.risk_delta is not None and report.risk_delta < 0:
        return "retry"
    if report is not None:
        if report.action in {"retry", "fail"}:
            return "retry"
        if report.action == "review":
            return "review"
    if segment.status != "done":
        # pending / not yet rewritten and not otherwise classified.
        return "review"
    return "ok"


def build_segment_evaluation(segment: Segment) -> dict[str, Any]:
    action = _segment_action(segment)
    report = segment.quality_report
    rewritten = segment.rewritten or ""
    # Sentence pattern scores are themselves local heuristics. Never generate
    # them under demo/provider/external evidence, which would make the payload's
    # declared evidence drift away from the actual calculation source.
    assessable = action not in {"protected", "failed"}
    include_local_sentence_hints = assessable and (
        report is None or report.evidence_level == "local_heuristic"
    )
    evidence_level = (
        report.evidence_level
        if report
        else "local_heuristic"
        if include_local_sentence_hints
        else None
    )
    return {
        "seg_id": segment.seg_id,
        "type": segment.type,
        "protected": bool(segment.protected),
        "status": segment.status,
        "accepted": segment.accepted,
        "evidence_level": evidence_level,
        "meaning_check_status": (
            report.meaning_check_status
            if report
            else "needs_review"
            if include_local_sentence_hints
            else "not_checked"
        ),
        "risk_before": report.risk_before if report else None,
        "risk_after": report.risk_after if report else None,
        "risk_delta": report.risk_delta if report else None,
        "changed_ratio": report.changed_ratio if report else None,
        "action": action,
        "reasons": _segment_reasons(segment, action),
        "sentence_risks_before": _sentence_risks(segment.text) if include_local_sentence_hints else [],
        "sentence_risks_after": (
            _sentence_risks(rewritten)
            if include_local_sentence_hints and rewritten.strip()
            else []
        ),
    }


def build_document_evaluation(document: Document) -> dict[str, Any]:
    segments = [build_segment_evaluation(segment) for segment in document.segments]
    evidence_counts: dict[str, int] = {}
    for item in segments:
        evidence = item["evidence_level"]
        if evidence is not None:
            evidence_counts[evidence] = evidence_counts.get(evidence, 0) + 1

    protected = sum(1 for item in segments if item["action"] == "protected")
    failed = sum(1 for item in segments if item["action"] == "failed")
    # "Evaluated" = segments that actually carry a risk/quality assessment.
    evaluated = sum(
        1
        for item in segments
        if item["action"] not in {"protected", "failed"}
        and (item["risk_after"] is not None or bool(item["sentence_risks_after"]))
    )
    # Risk-not-reduced = rewritten segments whose local risk went up (delta < 0).
    risk_not_reduced = sum(
        1
        for item in segments
        if item["action"] not in {"protected", "failed"}
        and item["risk_delta"] is not None
        and item["risk_delta"] < 0
    )

    risk_before_values = [
        item["risk_before"] for item in segments if item["risk_before"] is not None
    ]
    risk_after_values = [
        item["risk_after"] for item in segments if item["risk_after"] is not None
    ]
    risk_delta_values = [
        item["risk_delta"] for item in segments if item["risk_delta"] is not None
    ]

    return {
        "doc_id": document.doc_id,
        "filename": document.filename,
        "total": len(segments),
        "evaluated": evaluated,
        "protected": protected,
        "failed": failed,
        "risk_not_reduced": risk_not_reduced,
        "average_risk_before": round(mean(risk_before_values), 2) if risk_before_values else None,
        "average_risk_after": round(mean(risk_after_values), 2) if risk_after_values else None,
        "average_risk_delta": round(mean(risk_delta_values), 2) if risk_delta_values else None,
        "evidence_counts": evidence_counts,
        "meaning_review_count": sum(
            1 for item in segments if item["meaning_check_status"] == "needs_review"
        ),
        "segments": segments,
        "disclaimer": _evaluation_disclaimer(evidence_counts),
    }
