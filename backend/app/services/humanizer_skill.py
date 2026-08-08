"""Compatibility layer over the v1.2 multi-skill humanizer profile registry.

v0.7-v1.1 callers import ``build_humanizer_addendum`` / ``list_humanizer_sources``
from this module. Since v1.2 the actual rule distillation lives in
``humanizer_profile.py`` (section-aware rule packs); this module keeps the old
entry points and constants stable while delegating to the registry.
"""

from __future__ import annotations

from app.services.humanizer_profile import (
    ROOT,
    available_humanizer_sources,
    build_rule_pack_prompt,
    detect_humanizer_risks,
    select_rule_pack,
)

SKILLS_DIR = ROOT / "skills"
HUMANIZER_ZH_DIR = SKILLS_DIR / "humanizer-zh-academic-main"
HUMANIZER_ZH_SKILL = HUMANIZER_ZH_DIR / "SKILL.md"
HUMANIZER_CN_DIR = SKILLS_DIR / "humanize-cn"
HUMANIZER_CN_FILES = (
    HUMANIZER_CN_DIR / "降AI率.md",
    HUMANIZER_CN_DIR / "降ai.md",
    HUMANIZER_CN_DIR / "维普降AI.md",
)


def list_humanizer_sources():
    return available_humanizer_sources()


def build_humanizer_addendum(
    language: str,
    strength: str,
    section_kind: str = "unknown",
    source_text: str = "",
    risk_tags: tuple[str, ...] | None = None,
) -> str:
    if language != "zh":
        return ""
    risks = risk_tags if risk_tags is not None else detect_humanizer_risks(source_text)
    pack = select_rule_pack(
        language=language,
        strength=strength,
        section_kind=section_kind,
        risk_tags=risks,
    )
    return build_rule_pack_prompt(pack)
