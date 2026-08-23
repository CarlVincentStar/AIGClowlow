"""Backend adapter around the DeepSeek strategy artifacts in ``outputs/strategy``.

Responsibilities:
  * Map the API strength contract (``light/standard/strong``) to the strategy
    naming (``mild/standard/aggressive``).
  * Build per-segment rewrite options (sampling params + prompt profile) that
    the provider payload can carry.
  * Run the DeepSeek protection classifier during parsing.
  * Run the DeepSeek quality checker after each rewrite.

The Markdown prompt files are NOT imported as code. The two Python artifacts
(``protected_rules.py`` / ``quality_check.py``) are loaded by file path so they
do not need to be moved or packaged.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal

from app.models.document import EvidenceLevel, QualityReport
from app.services.humanizer_profile import (
    build_rule_pack_prompt,
    detect_humanizer_risks,
    select_rule_pack,
)
from app.services.humanizer_signals import score_rewrite_candidate
from app.services.integrity import IntegrityStatus, check_integrity
from app.services.style_controls import build_style_prompt, normalize_style_sample

StrategyStrength = Literal["mild", "standard", "aggressive"]
ApiStrength = Literal["light", "standard", "strong"]

# API contract strength -> strategy strength.
STRENGTH_MAP: dict[str, StrategyStrength] = {
    "light": "mild",
    "standard": "standard",
    "strong": "aggressive",
}

# Sampling parameters per strategy strength (aligned with DeepSeek docs).
PARAMS: dict[StrategyStrength, dict[str, float]] = {
    "mild": {"temperature": 0.3, "top_p": 0.85},
    "standard": {"temperature": 0.6, "top_p": 0.90},
    "aggressive": {"temperature": 0.8, "top_p": 0.95},
}

# Named prompt profiles (the actual prompt text lives in prompts_zh.md /
# prompts_en.md; the backend only references a stable profile id).
PROMPT_PROFILE: dict[str, dict[StrategyStrength, str]] = {
    "zh": {
        "mild": "zh_light_academic_polish",
        "standard": "zh_standard_academic_rewrite",
        "aggressive": "zh_strong_academic_rewrite",
    },
    "en": {
        "mild": "en_light_academic_polish",
        "standard": "en_standard_academic_rewrite",
        "aggressive": "en_strong_academic_rewrite",
    },
}

PROMPT_SOURCE: dict[str, tuple[str, str]] = {
    "zh_light_academic_polish": ("prompts_zh.md", "2"),
    "zh_standard_academic_rewrite": ("prompts_zh.md", "3"),
    "zh_strong_academic_rewrite": ("prompts_zh.md", "4"),
    "en_light_academic_polish": ("prompts_en.md", "2"),
    "en_standard_academic_rewrite": ("prompts_en.md", "3"),
    "en_strong_academic_rewrite": ("prompts_en.md", "4"),
}


# Minimum acceptable change ratio per API strength. A standard/strong rewrite
# that barely differs from the source is treated as under-rewriting and retried.
# (Calibrated against real samples: a single connector swap measures ~0.13, which
# must be flagged at standard; the previous 0.03 floor let near-copies pass.)
MIN_CHANGED_RATIO_BY_STRENGTH = {
    "light": 0.02,
    "standard": 0.14,
    "strong": 0.20,
}

# Model-style wrappers/labels that should never survive into a stored rewrite.
MODEL_WRAPPER_PATTERNS = (
    "以下是改写后的文本",
    "改写后：",
    "润色后：",
    "Here is the rewritten text",
    "Rewritten text:",
)

# AI/cliché phrases academic rewriting is expected to reduce; residual hits on
# standard/strong are surfaced for review.
ZH_AI_PHRASES = (
    "综上所述",
    "由此可见",
    "值得注意的是",
    "毋庸置疑",
    "不可否认",
    "显而易见",
    "具有重要意义",
    "至关重要",
)

# Common academic connectors that read as templated when they cluster densely.
# These are legitimate single-use academic language, so only a high density is
# surfaced as a soft ``review`` (never a hard fail / retry).
ZH_SOFT_TEMPLATE_PHRASES = (
    "随着",
    "结果表明",
    "进一步",
    "总体而言",
)

# Known malformed Chinese collocations: outputs that parse as Chinese characters
# but are grammatically broken (often English-style literal translations or
# botched modifier/verb pairings). These slip past the AI-phrase and change-ratio
# checks because the wording is "new", so they get an explicit guard.
ZH_MALFORMED_PATTERNS = (
    ("可观察的影响", "疑似英文式直译或定语搭配错误：'可观察的影响'"),
    ("可测量的影响", "疑似英文式直译或定语搭配错误：'可测量的影响'"),
    ("实际作用企业", "动宾搭配异常：'实际作用企业'"),
    ("明显的影响企业", "定语/谓语搭配异常：'明显的影响企业'"),
)

# Upper bounds on rewrite/original length ratio per API strength. A rewrite that
# balloons well past these is treated as over-expansion (explanatory padding) and
# retried; this is an audit issue only and does not mutate ``changed_ratio``.
MAX_LENGTH_RATIO_BY_STRENGTH = {
    "light": 1.10,
    "standard": 1.18,
    "strong": 1.25,
}

MIN_LENGTH_FOR_RATIO_AUDIT = 40

# v1.2 profile-aware audit thresholds. Conservative scientific-fact sections
# (methods/data/model/results/robustness) accept near-original rewrites and keep
# a tight length budget; high-risk discursive sections allow deeper syntactic
# rework and modest growth.
CONSERVATIVE_SECTION_KINDS = {"methods", "data", "model", "results", "robustness"}
HIGH_REWRITE_SECTION_KINDS = {"abstract", "introduction", "literature_review", "discussion", "conclusion"}

# NOTE: the conservative floors are intentionally lower than the prompt hint
# (8%-12%): a methods sentence that only needed a punctuation/word-order touch
# must not be force-rewritten just to satisfy a change-ratio gate (do-no-harm).
MIN_CHANGED_RATIO_CONSERVATIVE = {"light": 0.01, "standard": 0.015, "strong": 0.03}
MIN_CHANGED_RATIO_HIGH_RISK = {"light": 0.04, "standard": 0.12, "strong": 0.18}
MAX_LENGTH_RATIO_CONSERVATIVE = {"light": 1.08, "standard": 1.12, "strong": 1.18}
MAX_LENGTH_RATIO_HIGH_RISK = {"light": 1.12, "standard": 1.25, "strong": 1.35}

# Conservative sections are often short factual sentences; padding them is
# exactly the harm the length gate guards against, so the audit applies from a
# lower length floor there.
MIN_LENGTH_FOR_RATIO_AUDIT_CONSERVATIVE = 20


def _is_conservative(section_kind: str, humanizer_profile: str | None) -> bool:
    return (
        section_kind in CONSERVATIVE_SECTION_KINDS
        or humanizer_profile == "zh_scientific_conservative"
    )


def _min_changed_ratio(strength: str, section_kind: str, humanizer_profile: str | None) -> float:
    if _is_conservative(section_kind, humanizer_profile):
        return MIN_CHANGED_RATIO_CONSERVATIVE.get(strength, 0.015)
    if section_kind in HIGH_REWRITE_SECTION_KINDS:
        return MIN_CHANGED_RATIO_HIGH_RISK.get(strength, 0.12)
    return MIN_CHANGED_RATIO_BY_STRENGTH.get(strength, 0.14)


def _max_length_ratio(strength: str, section_kind: str, humanizer_profile: str | None) -> float:
    if _is_conservative(section_kind, humanizer_profile):
        return MAX_LENGTH_RATIO_CONSERVATIVE.get(strength, 1.12)
    if section_kind in HIGH_REWRITE_SECTION_KINDS and humanizer_profile == "zh_scientific_humanized":
        return MAX_LENGTH_RATIO_HIGH_RISK.get(strength, 1.25)
    return MAX_LENGTH_RATIO_BY_STRENGTH.get(strength, 1.18)


def _min_length_for_ratio_audit(section_kind: str, humanizer_profile: str | None) -> int:
    if _is_conservative(section_kind, humanizer_profile):
        return MIN_LENGTH_FOR_RATIO_AUDIT_CONSERVATIVE
    return MIN_LENGTH_FOR_RATIO_AUDIT


# Leaked model explanation / rewrite-notes markers (string-level, complements the
# provider-level regex guard) that must never survive into a stored rewrite.
ZH_EXPLANATION_LEAK_PATTERNS = (
    "### 主要改写",
    "主要改写操作说明",
    "句法深度重组",
    "词汇降维",
    "原文“",
    "原文：",
    "修改后：",
    "改写后：",
)

# Over-colloquial markers unsuitable for academic paper bodies.
ZH_OVER_COLLOQUIAL_PATTERNS = (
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
    "专家讲解",
)


# v1.3 scenario presets. Each adds a short register/scope note to the system
# prompt; it never claims any detection-evasion guarantee.
PRESET_GUIDANCE = {
    "scientific_paper": (
        "场景预设：科研论文。保持学术论文语域，优先保留事实、术语、数据、引用和公式；"
        "引言/综述/讨论可增强自然度，方法/结果保持克制。"
    ),
    "thesis_chapter": (
        "场景预设：学位论文。保持章节连贯和规范表达，避免过度口语化，保留导师/学校常用术语风格。"
    ),
    "literature_review": (
        "场景预设：文献综述/人文社科。允许更自然的论述衔接和句式变化，但不得新增作者、观点或文献结论。"
    ),
    "general_academic": (
        "场景预设：通用学术报告。提升清晰度和自然度，保持正式、克制、可复核。"
    ),
}


def _build_user_control_prompt(
    preset: str,
    protected_terms: list[str],
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
    style_prompt_override: str | None = None,
) -> str:
    parts: list[str] = []
    preset_guidance = PRESET_GUIDANCE.get(preset)
    if preset_guidance:
        parts.append(preset_guidance)
    if protected_terms:
        joined = "、".join(protected_terms)
        parts.append(
            "用户指定术语保护：如果下列术语出现在原文中，必须逐字保留，不要替换、拆开、翻译、改写或删除："
            f"{joined}。没有出现在原文中的术语不要新增。"
        )
    # v1.7 expression-style controls. Appended AFTER preset/term guidance. Only a
    # distilled fingerprint of any custom sample is included (the raw sample never
    # reaches the prompt); this is purely a register/density instruction.
    style_prompt = (style_prompt_override or "").strip()
    if not style_prompt:
        style_prompt = build_style_prompt(
            style_profile=style_profile,
            change_density=change_density,
            style_sample=style_sample,
        )
    if style_prompt:
        parts.append(style_prompt)
    return "\n".join(parts).strip()


def map_strength_for_strategy(strength: str) -> StrategyStrength:
    try:
        return STRENGTH_MAP[strength]
    except KeyError as exc:
        raise ValueError(f"Unsupported strength: {strength}") from exc


def _effective_strategy_strength(
    requested: StrategyStrength,
    section_kind: str,
    humanizer_profile: str | None,
) -> StrategyStrength:
    """Return the actual base prompt/sampling strength for this segment.

    User-facing strength remains unchanged. This only prevents scientific fact
    sections from receiving the aggressive base prompt that tells the provider
    to deeply restructure methods/data/model/results text.
    """
    if _is_conservative(section_kind, humanizer_profile) and requested == "aggressive":
        return "standard"
    return requested


def build_rewrite_options(
    seg_id: int,
    segment_type: str,
    language: str,
    strength: str,
    section_kind: str = "unknown",
    source_text: str = "",
    risk_tags: tuple[str, ...] | None = None,
    preset: str = "scientific_paper",
    protected_terms: list[str] | None = None,
    style_profile: str = "academic_natural",
    change_density: str = "balanced",
    style_sample: str | None = None,
    style_prompt_override: str | None = None,
) -> dict:
    requested_strategy_strength = map_strength_for_strategy(strength)
    profiles = PROMPT_PROFILE.get(language, PROMPT_PROFILE["zh"])

    resolved_risks = risk_tags if risk_tags is not None else detect_humanizer_risks(source_text)
    pack = select_rule_pack(
        language=language,
        strength=strength,
        section_kind=section_kind,
        risk_tags=resolved_risks,
    )
    strategy_strength = _effective_strategy_strength(
        requested_strategy_strength,
        section_kind,
        pack.profile_id,
    )
    params = PARAMS[strategy_strength]

    system_prompt = load_system_prompt(profiles[strategy_strength])
    humanizer_addendum = build_rule_pack_prompt(pack)
    if humanizer_addendum:
        system_prompt = f"{system_prompt}\n\n{humanizer_addendum}"

    resolved_terms = list(protected_terms or [])
    user_control_prompt = _build_user_control_prompt(
        preset,
        resolved_terms,
        style_profile=style_profile,
        change_density=change_density,
        style_sample=style_sample,
        style_prompt_override=style_prompt_override,
    )
    if user_control_prompt:
        system_prompt = f"{system_prompt}\n\n### User Controls\n{user_control_prompt}"

    if style_prompt_override:
        style_sample_configured = (
            style_profile == "custom"
            and "自定义风格样例特征" in style_prompt_override
        )
    else:
        style_sample_configured = bool(normalize_style_sample(style_sample))

    return {
        "seg_id": seg_id,
        "segment_type": segment_type,
        "requested_strategy_strength": requested_strategy_strength,
        "strategy_strength": strategy_strength,
        "temperature": params["temperature"],
        "top_p": params["top_p"],
        "prompt_profile": profiles[strategy_strength],
        "system_prompt": system_prompt,
        "section_kind": section_kind,
        "humanizer_profile": pack.profile_id,
        "humanizer_risk_tags": list(resolved_risks),
        "humanizer_sources": [
            str(path.relative_to(ROOT))
            for path in pack.source_paths
            if path.exists()
        ]
        if language == "zh"
        else [],
        "preset": preset,
        "protected_terms": resolved_terms,
        "style_profile": style_profile,
        "change_density": change_density,
        # Only a boolean flag is exposed downstream; the raw sample never leaves
        # this call (it is distilled into the system prompt fingerprint above).
        "style_sample_configured": style_sample_configured,
    }


# ------------------------------------------------------------------
# Lazy loading of the strategy Python artifacts by file path.
# ------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[3]
STRATEGY_DIR = ROOT / "outputs" / "strategy"
PROTECTED_RULES_PATH = STRATEGY_DIR / "protected_rules.py"
QUALITY_CHECK_PATH = STRATEGY_DIR / "quality_check.py"


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_protected_rules = None
_quality_check = None
_prompt_cache: dict[str, str] = {}


def load_system_prompt(prompt_profile: str) -> str:
    """Return the concrete system prompt text for a strategy prompt profile."""
    if prompt_profile in _prompt_cache:
        return _prompt_cache[prompt_profile]

    try:
        filename, section_no = PROMPT_SOURCE[prompt_profile]
    except KeyError as exc:
        raise ValueError(f"Unsupported prompt profile: {prompt_profile}") from exc

    content = (STRATEGY_DIR / filename).read_text(encoding="utf-8")
    section = _extract_numbered_section(content, section_no)
    match = re.search(r"\*\*System Prompt.*?```\n(.*?)\n```", section, re.DOTALL)
    if not match:
        raise ValueError(f"System prompt not found for profile: {prompt_profile}")

    prompt = match.group(1).strip()
    _prompt_cache[prompt_profile] = prompt
    return prompt


def describe_prompt_source(prompt_profile: str) -> str:
    """Human-readable pointer to where a profile's system prompt comes from.

    Used as low-key evidence in the UI that the strategy prompt was actually
    selected for the run (e.g. ``outputs/strategy/prompts_zh.md · 第3节``).
    """
    source = PROMPT_SOURCE.get(prompt_profile)
    if not source:
        return "unknown"
    filename, section_no = source
    return f"outputs/strategy/{filename} · 第{section_no}节"


def _extract_numbered_section(content: str, section_no: str) -> str:
    match = re.search(
        rf"^##\s+{re.escape(section_no)}\..*?(?=^##\s+\d+\.|\Z)",
        content,
        re.DOTALL | re.MULTILINE,
    )
    if not match:
        raise ValueError(f"Prompt section not found: {section_no}")
    return match.group(0)


def _protected_rules_module():
    global _protected_rules
    if _protected_rules is None:
        _protected_rules = _load_module(
            PROTECTED_RULES_PATH, "strategy_protected_rules"
        )
    return _protected_rules


def _quality_check_module():
    global _quality_check
    if _quality_check is None:
        _quality_check = _load_module(QUALITY_CHECK_PATH, "strategy_quality_check")
    return _quality_check


@dataclass
class ProtectionOutcome:
    is_protected: bool
    reason: str = ""


def classify_protection(
    text: str, seg_type: str = "paragraph", level: int | None = None
) -> ProtectionOutcome:
    """Classify whether a parsed segment is a protected (no-rewrite) region.

    Failures in the optional strategy artifact must never break parsing, so any
    error degrades to "not protected".
    """
    try:
        module = _protected_rules_module()
        classifier = module.ProtectionClassifier()
        seg = module.SegmentInfo(text=text, seg_type=seg_type, level=level)
        result = classifier.classify(seg)
        return ProtectionOutcome(
            is_protected=bool(result.is_protected),
            reason=getattr(result, "reason", "") or "",
        )
    except Exception:  # noqa: BLE001 - classifier is best-effort.
        return ProtectionOutcome(is_protected=False, reason="")


@dataclass
class QualityOutcome:
    action: str  # "pass" | "retry" | "fail"
    overall_score: float = 100.0
    retry_hint: str = ""
    issues: list[str] | None = None


def check_quality(
    original: str, rewritten: str, language: str = "zh", strength: str = "standard"
) -> QualityOutcome:
    """Run the DeepSeek quality checker after a rewrite.

    ``strength`` is the API strength; it is mapped to the strategy naming. Any
    failure inside the optional artifact degrades to a permissive ``pass`` so a
    successful rewrite is never lost to a checker bug.
    """
    strategy_strength = map_strength_for_strategy(strength)
    try:
        module = _quality_check_module()
        result = module.quick_check(
            original, rewritten, language=language, strength=strategy_strength
        )
        action = result.action
        action_str = getattr(action, "value", str(action))
        issues = [
            getattr(issue, "description", str(issue))
            for issue in getattr(result, "issues", [])
        ]
        return QualityOutcome(
            action=action_str,
            overall_score=float(getattr(result, "overall_score", 100.0)),
            retry_hint=getattr(result, "retry_hint", "") or "",
            issues=issues,
        )
    except Exception:  # noqa: BLE001 - quality check is best-effort.
        return QualityOutcome(action="pass")


def changed_ratio(original: str, rewritten: str) -> float:
    """How much the rewrite differs from the original (0 = identical, 1 = total)."""
    original_norm = " ".join((original or "").split())
    rewritten_norm = " ".join((rewritten or "").split())
    if not original_norm and not rewritten_norm:
        return 0.0
    similarity = SequenceMatcher(None, original_norm, rewritten_norm).ratio()
    return round(max(0.0, min(1.0, 1.0 - similarity)), 4)


def audit_rewrite(
    original: str,
    rewritten: str,
    language: str = "zh",
    strength: str = "standard",
    attempts: int = 1,
    checker_outcome: QualityOutcome | None = None,
    section_kind: str = "unknown",
    humanizer_profile: str | None = None,
    protected_terms: list[str] | None = None,
    evidence_level: EvidenceLevel = "local_heuristic",
) -> QualityReport:
    """Lightweight local audit of one rewrite attempt.

    Always runs (independent of the optional ``REWRITE_QUALITY_CHECK`` artifact)
    to catch empty output, no-op rewrites, legacy Mock markers, and suspiciously
    low change ratios. When the strategy quality checker also ran, its outcome is
    merged in. This is a writer-facing review aid, not a detector guarantee.
    """
    integrity = check_integrity(
        original,
        rewritten,
        language=language,
        protected_terms=protected_terms,
    )
    issues: list[str] = [issue.message for issue in integrity.issues]
    ratio = changed_ratio(original, rewritten)
    action = "retry" if integrity.status == IntegrityStatus.FAILED else "pass"
    score = 40.0 if integrity.status == IntegrityStatus.FAILED else 100.0
    hard_issue_count = len(integrity.issues)

    if not rewritten or not rewritten.strip():
        issues.append("改写结果为空。")
        action = "fail"
        score = 0.0
        hard_issue_count += 1

    if "[Mock rewritten]" in (rewritten or ""):
        issues.append("改写结果残留 Mock 调试标记。")
        action = "retry"
        score = min(score, 40.0)
        hard_issue_count += 1

    if (rewritten or "").strip() == (original or "").strip():
        issues.append("改写结果与原文完全一致，未发生有效改写。")
        action = "retry"
        score = min(score, 45.0)

    min_ratio = _min_changed_ratio(strength, section_kind, humanizer_profile)
    # Very short fragments legitimately change less; relax the floor a little so a
    # one-clause segment is not endlessly retried.
    if len(original) < 12:
        min_ratio = min(min_ratio, 0.05)
    if ratio < min_ratio and action == "pass":
        issues.append(
            f"改写变化率过低（{ratio:.1%}，目标不低于 {min_ratio:.0%}），需进一步重组句式。"
        )
        action = "retry"
        score = min(score, 55.0)

    if any(pattern.lower() in (rewritten or "").lower() for pattern in MODEL_WRAPPER_PATTERNS):
        issues.append("改写结果包含模型说明性包装或标签。")
        action = "retry"
        score = min(score, 45.0)
        hard_issue_count += 1

    if language == "zh":
        leak_hits = [pattern for pattern in ZH_EXPLANATION_LEAK_PATTERNS if pattern in (rewritten or "")]
        if leak_hits:
            issues.append(f"改写结果疑似混入模型说明或 Markdown 改写说明：{', '.join(leak_hits[:3])}")
            action = "retry"
            score = min(score, 35.0)
            hard_issue_count += len(leak_hits)

    if len(original or "") >= _min_length_for_ratio_audit(section_kind, humanizer_profile):
        length_ratio = len(rewritten or "") / max(1, len(original or ""))
        max_ratio = _max_length_ratio(strength, section_kind, humanizer_profile)
        if length_ratio > max_ratio:
            issues.append(
                f"改写字数膨胀过多（{length_ratio:.0%}，上限 {max_ratio:.0%}），需压缩解释性冗余。"
            )
            action = "retry"
            score = min(score, 50.0)

    if language == "zh":
        colloquial_hits = [
            pattern for pattern in ZH_OVER_COLLOQUIAL_PATTERNS if pattern in (rewritten or "")
        ]
        if colloquial_hits and action == "pass":
            issues.append(f"论文语气偏口语化：{', '.join(colloquial_hits[:3])}")
            # 科研事实段（方法/数据/模型/结果/稳健性）口语化属于硬伤，直接重试。
            action = "retry" if section_kind in CONSERVATIVE_SECTION_KINDS else "review"
            score = min(score, 72.0)

    if language == "zh":
        malformed_hits = [
            description
            for pattern, description in ZH_MALFORMED_PATTERNS
            if pattern in (rewritten or "")
        ]
        if malformed_hits:
            issues.extend(f"疑似语病或搭配问题：{hit}" for hit in malformed_hits[:3])
            action = "retry" if strength in {"standard", "strong"} else "review"
            score = min(score, 50.0)

    if language == "zh":
        phrase_hits = [phrase for phrase in ZH_AI_PHRASES if phrase in (rewritten or "")]
        if strength in {"standard", "strong"} and phrase_hits:
            issues.append(f"AI 套话仍有残留：{', '.join(phrase_hits[:4])}")
            if action == "pass":
                action = "review"
            score = min(score, 75.0)

        soft_hits = [
            phrase
            for phrase in ZH_SOFT_TEMPLATE_PHRASES
            for _ in range((rewritten or "").count(phrase))
        ]
        if strength in {"standard", "strong"} and len(soft_hits) >= 3:
            issues.append(
                f"模板化学术连接词密度偏高：{', '.join(sorted(set(soft_hits)))}"
            )
            if action == "pass":
                action = "review"
            score = min(score, 78.0)

    if checker_outcome is not None:
        score = min(score, checker_outcome.overall_score)
        if checker_outcome.retry_hint:
            issues.append(checker_outcome.retry_hint)
        if checker_outcome.issues:
            issues.extend(checker_outcome.issues[:5])
        if checker_outcome.action == "fail":
            action = "fail"
        elif checker_outcome.action == "retry" and action == "pass":
            action = "retry"

    # v1.5 local humanizer signal merge. Quantifies whether AI-trace risk
    # actually dropped (template phrases, connector density, rhythm, leakage)
    # rather than only checking for hard errors. Recorded on every zh audit; it
    # escalates a humanized standard/strong rewrite that did NOT lower risk.
    signal_score = None
    if language == "zh":
        signal_score = score_rewrite_candidate(
            original,
            rewritten,
            section_kind=section_kind,
            strength=strength,
            hard_issue_count=hard_issue_count,
        )
        if (
            humanizer_profile == "zh_scientific_humanized"
            and strength in {"standard", "strong"}
            and signal_score.risk_delta < 0
        ):
            issues.append(
                f"表达模式提示未降低（原文 {signal_score.risk_before:.0f}，改写后 {signal_score.risk_after:.0f}）。"
            )
            # Only escalate a clean "pass"; a rewrite already flagged for review/
            # retry by another rule keeps that (stronger) action, but still gets
            # the risk note recorded above.
            if action == "pass":
                action = "retry" if strength == "strong" else "review"
            score = min(score, 68.0)

    # The deterministic gate has final precedence over every optional soft
    # checker and heuristic.  No later merge may turn a failed integrity report
    # into pass/review.
    if integrity.status == IntegrityStatus.FAILED and action != "fail":
        action = "retry"
        score = min(score, 40.0)

    retry_hint = None
    if action in {"retry", "review"}:
        retry_hint = _build_quality_retry_hint(issues, language)

    meaning_check_status = (
        "not_checked"
        if evidence_level == "demo"
        else "failed"
        if integrity.status == IntegrityStatus.FAILED
        else "needs_review"
    )
    expose_heuristic_scores = evidence_level != "demo"

    return QualityReport(
        action=action,
        evidence_level=evidence_level,
        meaning_check_status=meaning_check_status,
        overall_score=round(score, 1) if expose_heuristic_scores else None,
        changed_ratio=ratio,
        attempts=attempts,
        issues=issues,
        retry_hint=retry_hint,
        risk_before=signal_score.risk_before if signal_score and expose_heuristic_scores else None,
        risk_after=signal_score.risk_after if signal_score and expose_heuristic_scores else None,
        risk_delta=signal_score.risk_delta if signal_score and expose_heuristic_scores else None,
        integrity_status=integrity.status.value,
        integrity_issues=[issue.code for issue in integrity.issues],
        integrity_anchors_before=integrity.anchors_before,
        integrity_anchors_after=integrity.anchors_after,
    )


def _build_quality_retry_hint(issues: list[str], language: str) -> str:
    joined = "；".join(issues[:3])
    if language == "en":
        return f"Revise again. Address these quality issues: {joined}. Preserve facts, numbers, citations, and terminology."
    return f"请重新改写，并修正这些质量问题：{joined}。保持事实、数字、引用和术语不变。"


def attach_candidate_metadata(
    report: QualityReport,
    selected_candidate: int | None,
    candidate_count: int,
    candidate_scores: list[dict],
) -> QualityReport:
    """Record best-of-N selection evidence on a quality report.

    Kept here (a pure mutator on the Pydantic model) so the task runner does not
    reach into ``QualityReport`` field details directly.
    """
    report.selected_candidate = selected_candidate
    report.candidate_count = candidate_count
    report.candidate_scores = candidate_scores
    return report
