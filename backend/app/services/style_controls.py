"""v1.7 expression-style controls.

Turns a user's chosen style profile + change density (+ an optional custom style
sample) into a short, register-only prompt addendum that the strategy injects
under ``### User Controls``. The raw custom sample is never copied into the
prompt: only a coarse rhythm/length fingerprint is distilled, so we ask the model
to learn the cadence and formality, not to reproduce the user's text.

Nothing here claims to bypass, evade, or guarantee any detector outcome; the
copy is strictly about how the rewritten academic text should read.
"""

from __future__ import annotations

import re


STYLE_GUIDANCE = {
    "academic_natural": "风格：自然学术表达。减少模板化连接词，保持正式、克制、可复核。",
    "academic_concise": "风格：精炼学术表达。压缩冗余解释，保留关键论点、数据、术语和引用。",
    "supervisor_revision": "风格：导师修改稿。语气稳健，指出关系与边界，避免宣传式结论。",
    "journal_polish": "风格：期刊论文润色。增强句法层次和段内衔接，不新增事实、作者、数据或结论。",
    "custom": "风格：贴近用户提供的样例特征，但不得照抄样例文本。",
}

DENSITY_GUIDANCE = {
    "conservative": "保守改写密度：优先保护原句信息，适合方法、数据、结果等事实密集段。",
    "balanced": "均衡改写密度：在保留原意的前提下调整句式、节奏和连接方式。",
    "assertive": "较强改写密度：适合引言、综述、讨论、结论等论述段，可进行更明显的句法重组。",
}


def normalize_style_sample(sample: str | None) -> str | None:
    cleaned = (sample or "").strip()
    if not cleaned:
        return None
    return cleaned[:1500]


def _sentence_lengths(text: str) -> list[int]:
    return [len(item.strip()) for item in re.split(r"[。！？!?]", text) if item.strip()]


def _fingerprint(sample: str) -> str:
    lengths = _sentence_lengths(sample)
    if not lengths:
        return "句子特征不足，按默认学术风格处理。"
    avg = round(sum(lengths) / len(lengths), 1)
    long_count = sum(1 for item in lengths if item >= 45)
    short_count = sum(1 for item in lengths if item <= 18)
    return (
        f"平均句长约 {avg} 字；短句 {short_count} 个；长句 {long_count} 个；"
        "要求只学习节奏和正式程度，不复制样例内容。"
    )


def build_style_prompt(
    style_profile: str,
    change_density: str,
    style_sample: str | None,
) -> str:
    """Return the only style artifact safe to persist beyond this call.

    A custom sample is reduced to bounded rhythm statistics; callers must never
    persist or forward the raw ``style_sample`` alongside this result.
    """

    profile = STYLE_GUIDANCE.get(style_profile, STYLE_GUIDANCE["academic_natural"])
    density = DENSITY_GUIDANCE.get(change_density, DENSITY_GUIDANCE["balanced"])
    parts = [profile, density]
    sample = normalize_style_sample(style_sample)
    if style_profile == "custom" and sample:
        parts.append(f"自定义风格样例特征：{_fingerprint(sample)}")
    parts.append("硬性边界：不新增事实、案例、数据、作者、引用、实验结果或结论。")
    return "\n".join(parts)
