"""Infer scientific-paper section kind for a segment from nearby headings.

The nearest previous heading decides the section a paragraph belongs to; the
result is passed to the provider as read-only strategy context (v1.2) and used
by the humanizer profile registry to pick a rule pack. Inference failures
always degrade to ``unknown`` — a wrong guess must never block a rewrite.
"""

from __future__ import annotations

import re
from typing import Any

from app.models.document import Document, Segment

SECTION_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("abstract", ("摘要", "abstract")),
    ("introduction", ("引言", "绪论", "研究背景", "introduction")),
    ("literature_review", ("文献综述", "相关研究", "研究现状", "literature")),
    ("hypothesis", ("研究假设", "理论假设", "hypothesis")),
    ("data", ("数据来源", "样本", "变量说明", "数据与变量", "data")),
    ("model", ("模型", "计量模型", "模型设定", "实证模型", "methodology")),
    ("methods", ("研究方法", "方法", "实验方法", "材料与方法", "methods")),
    ("results", ("结果", "基准回归", "实证结果", "baseline", "results")),
    ("mechanism", ("机制分析", "作用机制", "中介效应", "mechanism")),
    ("heterogeneity", ("异质性", "分组检验", "heterogeneity")),
    ("robustness", ("稳健性", "稳健性检验", "robustness")),
    ("discussion", ("讨论", "discussion")),
    ("conclusion", ("结论", "结语", "结论与展望", "conclusion")),
)


def _normalize_heading(text: str) -> str:
    source = (text or "").strip().lower()
    source = re.sub(r"^[第]?[一二三四五六七八九十\d]+[章节、.\s-]*", "", source)
    return source


def infer_section_kind(heading_text: str) -> str:
    normalized = _normalize_heading(heading_text)
    for kind, needles in SECTION_PATTERNS:
        if any(needle.lower() in normalized for needle in needles):
            return kind
    return "unknown"


def section_context_for_segment(document: Document, segment: Segment) -> dict[str, Any]:
    heading = ""
    for item in document.segments:
        if item.seg_id == segment.seg_id:
            break
        if item.type == "heading" and item.text.strip():
            heading = item.text.strip()

    section_kind = infer_section_kind(heading) if heading else "unknown"
    return {
        "section_kind": section_kind,
        "section_heading": heading,
    }
