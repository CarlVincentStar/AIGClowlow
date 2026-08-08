#!/usr/bin/env python3
"""Compare original and rewritten DOCX files for rewrite quality drift."""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from xml.etree import ElementTree as ET

AI_PHRASES = (
    "随着",
    "重要方向",
    "显著优势",
    "广阔应用前景",
    "系统研究",
    "影响规律",
    "结果表明",
    "综上所述",
    "具有重要",
    "不可否认",
    "毋庸置疑",
    "由此可见",
    "值得注意的是",
    "总体而言",
    "进一步",
    "有益参考",
    "理论基础",
    "至关重要",
    "前景广阔",
)

WRAPPER_PATTERNS = (
    "###",
    "主要改写操作说明",
    "句法深度重组",
    "词汇降维",
    "原文：",
    "修改后：",
    "改写后：",
)

# Common academic connectors that read as templated when they open a sentence or
# cluster densely. These are NOT hard failures; they are surfaced for review so a
# human can decide whether a given usage is legitimate.
SOFT_TEMPLATE_PHRASES = (
    "随着",
    "结果表明",
    "进一步",
    "总体而言",
    "从而",
    "因此",
)

# Colloquial / lecture-style residues that signal academic-register drift in a
# rewritten paper body (v1.2).
ACADEMIC_TONE_DRIFT_PATTERNS = (
    "至于",
    "呢",
    "说白了",
    "简单说",
    "摊开来看",
    "其实就是",
    "这件事",
)

# Templated paragraph-opening connectors; a high share of paragraphs starting
# this way is an AI-structure signal worth reviewing.
PARAGRAPH_INITIAL_CONNECTORS = (
    "此外",
    "而且",
    "并且",
    "然而",
    "因此",
    "所以",
    "从而",
    "于是",
    "进而",
    "另外",
)


def extract_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as docx:
        xml = docx.read("word/document.xml")
    root = ET.fromstring(xml)
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for para in root.findall(".//w:p", namespace):
        text = "".join(node.text or "" for node in para.findall(".//w:t", namespace))
        if text.strip():
            paragraphs.append(text.strip())
    return "\n".join(paragraphs)


def _phrase_counts(text: str) -> Counter[str]:
    return Counter({phrase: text.count(phrase) for phrase in AI_PHRASES if phrase in text})


def _paragraphs(text: str) -> list[str]:
    return [para.strip() for para in (text or "").splitlines() if para.strip()]


def _soft_template_counts(text: str) -> Counter[str]:
    return Counter(
        {phrase: text.count(phrase) for phrase in SOFT_TEMPLATE_PHRASES if phrase in text}
    )


def _paragraph_risks(
    original_paragraphs: list[str], rewritten_paragraphs: list[str]
) -> list[dict]:
    risks: list[dict] = []
    for index, rewritten in enumerate(rewritten_paragraphs, start=1):
        reasons: list[str] = []
        original = (
            original_paragraphs[index - 1] if index - 1 < len(original_paragraphs) else ""
        )
        length_ratio = (
            round(len(rewritten) / max(1, len(original)), 4) if original else 0
        )
        wrapper_hits = [pattern for pattern in WRAPPER_PATTERNS if pattern in rewritten]
        soft_hits = _soft_template_counts(rewritten)

        if wrapper_hits:
            reasons.append("wrapper")
        if original and length_ratio > 1.35:
            reasons.append("length_expansion")
        if soft_hits.total() >= 3:
            reasons.append("soft_template_density")

        if reasons:
            risks.append(
                {
                    "index": index,
                    "reasons": reasons,
                    "length_ratio": length_ratio,
                    "wrapper_hits": wrapper_hits,
                    "soft_template_hits": dict(soft_hits),
                    "preview": rewritten[:120],
                }
            )
    return risks


def _sentence_length_variance(text: str) -> float:
    sentences = [part.strip() for part in re.split(r"[。！？!?]", text or "") if part.strip()]
    if len(sentences) < 2:
        return 0.0
    lengths = [len(sentence) for sentence in sentences]
    mean = sum(lengths) / len(lengths)
    return round(sum((length - mean) ** 2 for length in lengths) / (len(lengths) - 1), 4)


def _paragraph_initial_connector_hits(text: str) -> list[str]:
    hits: list[str] = []
    for paragraph in _paragraphs(text):
        stripped = paragraph.lstrip()
        for connector in PARAGRAPH_INITIAL_CONNECTORS:
            if stripped.startswith(connector):
                hits.append(connector)
                break
    return hits


def _academic_tone_hits(text: str) -> list[str]:
    return [pattern for pattern in ACADEMIC_TONE_DRIFT_PATTERNS if pattern in (text or "")]


def _similarity(a: str, b: str) -> float:
    a_norm = re.sub(r"\s+", "", a or "")
    b_norm = re.sub(r"\s+", "", b or "")
    if not a_norm and not b_norm:
        return 1.0
    return round(SequenceMatcher(None, a_norm, b_norm).ratio(), 4)


def analyze_text_pair(original: str, rewritten: str) -> dict:
    original_counts = _phrase_counts(original)
    rewritten_counts = _phrase_counts(rewritten)
    wrapper_hits = [pattern for pattern in WRAPPER_PATTERNS if pattern in rewritten]
    original_len = len(original or "")
    rewritten_len = len(rewritten or "")
    length_ratio = round(rewritten_len / max(1, original_len), 4)
    similarity = _similarity(original, rewritten)

    original_paragraphs = _paragraphs(original)
    rewritten_paragraphs = _paragraphs(rewritten)
    soft_template_counts = _soft_template_counts(rewritten)
    paragraph_risks = _paragraph_risks(original_paragraphs, rewritten_paragraphs)
    academic_tone_hits = _academic_tone_hits(rewritten)
    paragraph_initial_connector_hits = _paragraph_initial_connector_hits(rewritten)
    original_total = original_counts.total()
    rewritten_total = rewritten_counts.total()
    ai_phrase_reduction_ratio = round(
        (original_total - rewritten_total) / max(1, original_total), 4
    )

    risk_level = "low"
    if (
        wrapper_hits
        or any("wrapper" in item["reasons"] for item in paragraph_risks)
        or length_ratio > 1.35
    ):
        risk_level = "high"
    elif (
        length_ratio > 1.2
        or rewritten_total >= original_total
        or soft_template_counts.total() >= 3
        or paragraph_risks
    ):
        risk_level = "medium"

    # Academic-register drift escalates a low risk to medium (an existing high
    # stays high): a colloquial rewrite is a quality regression even if length
    # and wrappers look clean.
    if academic_tone_hits and risk_level == "low":
        risk_level = "medium"

    return {
        "original_chars": original_len,
        "rewritten_chars": rewritten_len,
        "length_ratio": length_ratio,
        "similarity": similarity,
        "original_ai_phrase_hits": dict(original_counts),
        "rewritten_ai_phrase_hits": dict(rewritten_counts),
        "original_ai_phrase_hits_total": original_total,
        "rewritten_ai_phrase_hits_total": rewritten_total,
        "wrapper_hits": wrapper_hits,
        "paragraph_count_original": len(original_paragraphs),
        "paragraph_count_rewritten": len(rewritten_paragraphs),
        "ai_phrase_reduction_ratio": ai_phrase_reduction_ratio,
        "soft_template_hits": dict(soft_template_counts),
        "soft_template_hits_total": soft_template_counts.total(),
        "paragraph_risks": paragraph_risks,
        "sentence_length_variance": _sentence_length_variance(rewritten),
        "paragraph_initial_connector_hits": paragraph_initial_connector_hits,
        "academic_tone_hits": academic_tone_hits,
        "risk_level": risk_level,
    }


def format_markdown_report(metrics: dict) -> str:
    lines = [
        "# Rewrite Quality Report",
        "",
        f"- Original chars: {metrics['original_chars']}",
        f"- Rewritten chars: {metrics['rewritten_chars']}",
        f"- Length ratio: {metrics['length_ratio']:.1%}",
        f"- Similarity: {metrics['similarity']:.1%}",
        f"- AI phrase hits: {metrics['original_ai_phrase_hits_total']} -> {metrics['rewritten_ai_phrase_hits_total']}",
        f"- AI phrase reduction: {metrics.get('ai_phrase_reduction_ratio', 0):.1%}",
        f"- Soft template hits: {metrics.get('soft_template_hits_total', 0)}",
        f"- Wrapper hits: {', '.join(metrics['wrapper_hits']) or 'none'}",
        f"- Sentence length variance: {metrics.get('sentence_length_variance', 0):.2f}",
        f"- Paragraph initial connectors: {', '.join(metrics.get('paragraph_initial_connector_hits', [])) or 'none'}",
        f"- Academic tone drift hits: {', '.join(metrics.get('academic_tone_hits', [])) or 'none'}",
        f"- Risk level: {metrics['risk_level']}",
        "",
        "## Paragraph Risks",
    ]
    risks = metrics.get("paragraph_risks") or []
    if not risks:
        lines.append("")
        lines.append("No paragraph-level risks found.")
    for risk in risks:
        lines.extend(
            [
                "",
                f"### Paragraph {risk['index']}",
                f"- Reasons: {', '.join(risk['reasons'])}",
                f"- Length ratio: {risk['length_ratio']:.1%}",
                f"- Wrapper hits: {', '.join(risk['wrapper_hits']) or 'none'}",
                f"- Soft template hits: {risk['soft_template_hits']}",
                f"- Preview: {risk['preview']}",
            ]
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("original_docx", type=Path)
    parser.add_argument("rewritten_docx", type=Path)
    parser.add_argument("--json", action="store_true", help="Print raw JSON only")
    parser.add_argument("--markdown", action="store_true", help="Print a Markdown report")
    args = parser.parse_args(argv)

    original = extract_docx_text(args.original_docx)
    rewritten = extract_docx_text(args.rewritten_docx)
    metrics = analyze_text_pair(original, rewritten)

    if args.json:
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
        return 0

    if args.markdown:
        print(format_markdown_report(metrics))
        return 1 if metrics["risk_level"] == "high" else 0

    print(f"Original chars: {metrics['original_chars']}")
    print(f"Rewritten chars: {metrics['rewritten_chars']}")
    print(f"Length ratio: {metrics['length_ratio']:.1%}")
    print(f"Similarity: {metrics['similarity']:.1%}")
    print(f"AI phrase hits: {metrics['original_ai_phrase_hits_total']} -> {metrics['rewritten_ai_phrase_hits_total']}")
    print(f"Wrapper hits: {', '.join(metrics['wrapper_hits']) or 'none'}")
    print(f"Risk level: {metrics['risk_level']}")
    return 1 if metrics["risk_level"] == "high" else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
