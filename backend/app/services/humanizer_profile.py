"""Multi-skill Chinese scientific humanizer rule packs (v1.2).

This module registers the local humanizer skill sources, distills them into
section-aware "rule packs" (objectives / rewrite moves / guardrails), and
renders a compact prompt addendum. Full skill Markdown is never inlined into
prompts; only the distilled rule cards travel with each segment call.

The selection logic is deliberately conservative for scientific fact sections
(methods/data/model/results/robustness) and only enables the stronger
humanize-cn balanced variation for high-risk discursive sections.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[3]
SKILLS_DIR = ROOT / "skills"

SectionKind = Literal[
    "abstract",
    "introduction",
    "literature_review",
    "hypothesis",
    "methods",
    "data",
    "model",
    "results",
    "mechanism",
    "heterogeneity",
    "robustness",
    "discussion",
    "conclusion",
    "unknown",
]


@dataclass(frozen=True)
class HumanizerRulePack:
    profile_id: str
    source_names: tuple[str, ...]
    source_paths: tuple[Path, ...]
    objectives: tuple[str, ...]
    rewrite_moves: tuple[str, ...]
    guardrails: tuple[str, ...]
    quality_focus: tuple[str, ...]
    min_change_hint: str
    max_length_hint: str


SOURCE_PATHS: dict[str, Path] = {
    "humanizer-zh": SKILLS_DIR / "Humanizer-zh-main" / "SKILL.md",
    "humanizer-zh-academic": SKILLS_DIR / "humanizer-zh-academic-main" / "SKILL.md",
    "humanizer-academic-zh": SKILLS_DIR / "humanizer-academic-zh-main" / "SKILL.md",
    "humanize-cn-rate": SKILLS_DIR / "humanize-cn" / "降AI率.md",
    "humanize-cn-general": SKILLS_DIR / "humanize-cn" / "降ai.md",
    "humanize-cn-vip": SKILLS_DIR / "humanize-cn" / "维普降AI.md",
    "chinese-de-aigc": SKILLS_DIR / "48-copaper-ai-chinese-de-aigc" / "SKILL.md",
    "chinese-de-aigc-patterns": SKILLS_DIR / "48-copaper-ai-chinese-de-aigc" / "references" / "patterns.md",
    "chinese-de-aigc-sections": SKILLS_DIR / "48-copaper-ai-chinese-de-aigc" / "references" / "academic-sections.md",
    "chinese-de-aigc-scoring": SKILLS_DIR / "48-copaper-ai-chinese-de-aigc" / "references" / "scoring.md",
    "humanize-chinese": SKILLS_DIR / "49-voidborne-d-humanize-chinese" / "SKILL.md",
}

HIGH_RISK_SECTIONS = {
    "abstract",
    "introduction",
    "literature_review",
    "discussion",
    "conclusion",
}

CONSERVATIVE_SECTIONS = {
    "methods",
    "data",
    "model",
    "results",
    "robustness",
}

HIGH_RISK_PATTERNS: tuple[tuple[str, str], ...] = (
    ("four_char_cliche", r"综上所述|由此可见|毋庸置疑|不可否认|显而易见|具有重要意义|前景广阔"),
    ("explicit_connector", r"^(此外|而且|并且|然而|因此|所以|从而|于是|进而|另外)[，,]"),
    ("ordered_triplet", r"首先|其次|再次|最后|一方面|另一方面"),
    ("absolute_claim", r"证明了|充分说明|完全证实|必然导致|毫无疑问"),
    ("vague_attribution", r"专家认为|研究表明|业内普遍认为|有观点认为|一些学者指出"),
    ("theory_opening", r"^(依据|基于|根据).{0,20}(理论|框架|观点|原则)"),
)


def available_humanizer_sources() -> tuple[Path, ...]:
    return tuple(SOURCE_PATHS.values())


@lru_cache(maxsize=1)
def source_presence() -> dict[str, bool]:
    return {name: path.exists() for name, path in SOURCE_PATHS.items()}


def detect_humanizer_risks(text: str) -> tuple[str, ...]:
    hits: list[str] = []
    source = text or ""
    for tag, pattern in HIGH_RISK_PATTERNS:
        if re.search(pattern, source):
            hits.append(tag)

    sentences = [part for part in re.split(r"[。！？!?]", source) if part.strip()]
    if len(sentences) >= 4:
        lengths = [len(sentence.strip()) for sentence in sentences]
        if max(lengths) - min(lengths) <= 12:
            hits.append("low_sentence_burstiness")

    if not hits:
        hits.append("low_risk_scientific_fact")
    return tuple(dict.fromkeys(hits))


def select_rule_pack(
    language: str,
    strength: str,
    section_kind: str = "unknown",
    risk_tags: tuple[str, ...] = (),
) -> HumanizerRulePack:
    if language != "zh":
        return HumanizerRulePack(
            profile_id="non_zh_passthrough",
            source_names=(),
            source_paths=(),
            objectives=(),
            rewrite_moves=(),
            guardrails=(),
            quality_focus=(),
            min_change_hint="keep existing non-Chinese strategy",
            max_length_hint="keep existing non-Chinese strategy",
        )

    risk_set = set(risk_tags)
    section = section_kind if section_kind else "unknown"
    conservative = section in CONSERVATIVE_SECTIONS
    high_risk = section in HIGH_RISK_SECTIONS or bool(risk_set - {"low_risk_scientific_fact"})

    if conservative:
        names = (
            "humanizer-academic-zh",
            "humanizer-zh-academic",
            "chinese-de-aigc-sections",
            "chinese-de-aigc-patterns",
            "humanize-chinese",
        )
        return HumanizerRulePack(
            profile_id="zh_scientific_conservative",
            source_names=names,
            source_paths=tuple(SOURCE_PATHS[name] for name in names),
            objectives=(
                "科研事实段只做必要的模板去除和句式微调",
                "保留方法、数据、变量、模型、系数、显著性、公式和引用",
                "避免为追求变化率而改坏术语或逻辑",
            ),
            rewrite_moves=(
                "删除空泛套话和不必要段末总结",
                "降低绝对化断言，保留学术审慎",
                "只在不影响准确性的前提下调整语序和连接方式",
            ),
            guardrails=(
                "数字、公式、变量、引用和术语必须保持",
                "不要把方法、公式、变量和结果改成口语化解释",
                "不要新增研究步骤、样本信息、作者、案例、机制或结论",
                "不要为满足变化率进行大段扩写",
            ),
            quality_focus=(
                "科研准确性优先于降 AI 痕迹",
                "保守段落允许较低变化率",
                "发现术语/数字/引用风险时必须重试或失败",
            ),
            min_change_hint="methods/results/data/model: 允许 8%-12% 的克制变化",
            max_length_hint="methods/results/data/model: 建议 95%-112%，强改最多 118%",
        )

    names = (
        "humanizer-zh",
        "humanizer-zh-academic",
        "humanizer-academic-zh",
        "chinese-de-aigc",
        "chinese-de-aigc-patterns",
        "chinese-de-aigc-sections",
        "chinese-de-aigc-scoring",
        "humanize-chinese",
    )
    if high_risk and strength in {"standard", "strong"}:
        names = (*names, "humanize-cn-rate", "humanize-cn-general", "humanize-cn-vip")

    return HumanizerRulePack(
        profile_id="zh_scientific_humanized",
        source_names=tuple(
            "humanize-cn-balanced" if name.startswith("humanize-cn-") else name
            for name in names
        ),
        source_paths=tuple(SOURCE_PATHS[name] for name in names),
        objectives=(
            "优先消除中文论文中高概率 AI 结构模式",
            "让论述段呈现真实研究者的节奏、谨慎性和具体锚点",
            "在不损伤论文语域的前提下提高句式差异和语篇自然度",
        ),
        rewrite_moves=(
            "打破首先/其次/再次、一方面/另一方面等整齐结构",
            "处理综上所述、由此可见、具有重要意义、前景广阔等套话",
            "调节句长方差，避免连续中等长度句子",
            "把模糊归因改成已有引用/数据支持下的具体作者或具体研究表述；没有依据时改为本文判断，不编造来源",
            "文献综述、讨论和结论允许更深句法重组，但必须保留原论点",
            "可以适度增加解释性，以修复机械感，但不制造空洞冗余",
        ),
        guardrails=(
            "不新增事实、案例、数据、作者或结论",
            "不能写成聊天、讲课或宣传稿",
            "不能出现至于xxx呢、说白了、简单说等口语化残留",
            "保留原文段落结构、编号、引用、公式和专业术语",
            "纯净输出，不解释、不列修改说明、不输出 Markdown 标题",
        ),
        quality_focus=(
            "高风险论述段允许更高变化率和适度长度增长",
            "如果改写后更口语、更空泛、更绕，质量门必须 review/retry",
            "AI 套话减少、句长节奏改善、科研准确性保持三者共同达标",
        ),
        min_change_hint="high-risk standard: 12%-18%；strong: 18%-26%",
        max_length_hint="intro/literature/discussion/conclusion: standard 最多 125%，strong 最多 135%",
    )


def build_rule_pack_prompt(pack: HumanizerRulePack) -> str:
    if not pack.profile_id or pack.profile_id == "non_zh_passthrough":
        return ""

    source_names = ", ".join(dict.fromkeys(pack.source_names))
    sections = [
        "### Local Scientific Humanizer Strategy",
        f"Profile: {pack.profile_id}",
        f"Sources: {source_names}",
        "",
        "目标：",
        *[f"- {item}" for item in pack.objectives],
        "",
        "本段可用改写动作：",
        *[f"- {item}" for item in pack.rewrite_moves],
        "",
        "硬性保护：",
        *[f"- {item}" for item in pack.guardrails],
        "",
        "质量重点：",
        *[f"- {item}" for item in pack.quality_focus],
        "",
        f"变化率提示：{pack.min_change_hint}",
        f"长度提示：{pack.max_length_hint}",
    ]
    return "\n".join(sections).strip()
