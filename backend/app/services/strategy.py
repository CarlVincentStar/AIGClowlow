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
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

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


def map_strength_for_strategy(strength: str) -> StrategyStrength:
    try:
        return STRENGTH_MAP[strength]
    except KeyError as exc:
        raise ValueError(f"Unsupported strength: {strength}") from exc


def build_rewrite_options(
    seg_id: int, segment_type: str, language: str, strength: str
) -> dict:
    strategy_strength = map_strength_for_strategy(strength)
    params = PARAMS[strategy_strength]
    profiles = PROMPT_PROFILE.get(language, PROMPT_PROFILE["zh"])
    return {
        "seg_id": seg_id,
        "segment_type": segment_type,
        "strategy_strength": strategy_strength,
        "temperature": params["temperature"],
        "top_p": params["top_p"],
        "prompt_profile": profiles[strategy_strength],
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
        return QualityOutcome(
            action=action_str,
            overall_score=float(getattr(result, "overall_score", 100.0)),
            retry_hint=getattr(result, "retry_hint", "") or "",
        )
    except Exception:  # noqa: BLE001 - quality check is best-effort.
        return QualityOutcome(action="pass")
