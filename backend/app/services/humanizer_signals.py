"""Local Chinese AI-trace humanizer signals (v1.5).

Pure-function scoring of how "AI-templated" a piece of Chinese academic text
reads, plus a candidate scorer that rewards a rewrite for lowering that risk
without introducing explanation leakage or breaking the conservative-section
do-no-harm rule. No third-party detector is consulted; everything here is a
local heuristic used to *choose between candidate rewrites* and to surface a
"why this was chosen" signal in the quality report. It never claims to model or
guarantee any external detector outcome.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field


AI_PHRASES = (
    "综上所述",
    "由此可见",
    "值得注意的是",
    "毋庸置疑",
    "不可否认",
    "显而易见",
    "具有重要意义",
    "具有重要作用",
    "具有重要价值",
    "前景广阔",
    "至关重要",
)

CONNECTORS = (
    "首先",
    "其次",
    "再次",
    "最后",
    "一方面",
    "另一方面",
    "此外",
    "因此",
    "然而",
    "进而",
    "进一步",
    "总体而言",
)

COLLOQUIAL_MARKERS = (
    "简单说",
    "说白了",
    "摊开来看",
    "这件事",
    "这条路",
    "能立得住",
    "像一把钥匙",
    "呢，",
    "至于",
    "其实就是",
)

EXPLANATION_MARKERS = (
    "主要改写",
    "改写说明",
    "原文：",
    "改写后：",
    "修改后：",
    "句法深度重组",
)

CONSERVATIVE_SECTIONS = {"methods", "data", "model", "results", "robustness"}


@dataclass(frozen=True)
class HumanizerSignals:
    risk_score: float
    sentence_count: int
    sentence_length_stddev: float
    ai_phrase_hits: tuple[str, ...] = field(default_factory=tuple)
    connector_hits: tuple[str, ...] = field(default_factory=tuple)
    colloquial_hits: tuple[str, ...] = field(default_factory=tuple)
    explanation_hits: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CandidateScore:
    score: float
    risk_before: float
    risk_after: float
    risk_delta: float
    reasons: tuple[str, ...]


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[。！？!?]", text or "") if part.strip()]


def _stddev(values: list[int]) -> float:
    if len(values) < 2:
        return 0.0
    avg = sum(values) / len(values)
    return math.sqrt(sum((value - avg) ** 2 for value in values) / len(values))


def _hits(text: str, patterns: tuple[str, ...]) -> tuple[str, ...]:
    source = text or ""
    found: list[str] = []
    for pattern in patterns:
        found.extend(pattern for _ in range(source.count(pattern)))
    return tuple(found)


def compute_humanizer_signals(text: str) -> HumanizerSignals:
    sentences = _sentences(text)
    lengths = [len(sentence) for sentence in sentences]
    stddev = round(_stddev(lengths), 2)
    ai_hits = _hits(text, AI_PHRASES)
    connector_hits = _hits(text, CONNECTORS)
    colloquial_hits = _hits(text, COLLOQUIAL_MARKERS)
    explanation_hits = _hits(text, EXPLANATION_MARKERS)

    flat_rhythm_penalty = 0.0
    if len(lengths) >= 3 and stddev <= 6:
        flat_rhythm_penalty = 8.0

    connector_density_penalty = 0.0
    if len(connector_hits) >= 2:
        connector_density_penalty = min(18.0, len(connector_hits) * 4.0)

    risk = (
        len(ai_hits) * 7.0
        + connector_density_penalty
        + len(colloquial_hits) * 6.0
        + len(explanation_hits) * 15.0
        + flat_rhythm_penalty
    )
    return HumanizerSignals(
        risk_score=round(min(100.0, risk), 2),
        sentence_count=len(sentences),
        sentence_length_stddev=stddev,
        ai_phrase_hits=tuple(dict.fromkeys(ai_hits)),
        connector_hits=tuple(dict.fromkeys(connector_hits)),
        colloquial_hits=tuple(dict.fromkeys(colloquial_hits)),
        explanation_hits=tuple(dict.fromkeys(explanation_hits)),
    )


def score_rewrite_candidate(
    original: str,
    rewritten: str,
    section_kind: str = "unknown",
    strength: str = "standard",
    hard_issue_count: int = 0,
) -> CandidateScore:
    before = compute_humanizer_signals(original)
    after = compute_humanizer_signals(rewritten)
    delta = round(before.risk_score - after.risk_score, 2)
    reasons: list[str] = []
    score = delta

    if delta > 0:
        reasons.append("risk_reduced")
    elif delta < 0:
        reasons.append("risk_increased")

    if after.explanation_hits:
        score -= 40
        reasons.append("explanation_leak")
    if after.colloquial_hits and section_kind in CONSERVATIVE_SECTIONS:
        score -= 20
        reasons.append("conservative_colloquial")
    if section_kind in CONSERVATIVE_SECTIONS:
        reasons.append("conservative_section")
        if hard_issue_count == 0 and after.risk_score <= before.risk_score + 8:
            score = max(score, 0.0)
    if strength == "strong" and section_kind not in CONSERVATIVE_SECTIONS and delta <= 0:
        score -= 8
        reasons.append("strong_without_signal_gain")
    if hard_issue_count:
        score -= hard_issue_count * 35
        reasons.append("hard_quality_issues")

    return CandidateScore(
        score=round(score, 2),
        risk_before=before.risk_score,
        risk_after=after.risk_score,
        risk_delta=delta,
        reasons=tuple(dict.fromkeys(reasons)),
    )
