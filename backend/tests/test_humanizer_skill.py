from pathlib import Path

from app.services.humanizer_skill import (
    HUMANIZER_CN_DIR,
    HUMANIZER_ZH_SKILL,
    SKILLS_DIR,
    build_humanizer_addendum,
    list_humanizer_sources,
)


def test_humanizer_source_files_exist():
    sources = list_humanizer_sources()

    # v0.7 的四个旧源仍然注册。
    assert HUMANIZER_ZH_SKILL in sources
    assert HUMANIZER_CN_DIR / "降AI率.md" in sources
    assert HUMANIZER_CN_DIR / "降ai.md" in sources
    assert HUMANIZER_CN_DIR / "维普降AI.md" in sources
    # v1.2 新接入的科研中文 humanizer 源。
    assert SKILLS_DIR / "Humanizer-zh-main" / "SKILL.md" in sources
    assert SKILLS_DIR / "humanizer-academic-zh-main" / "SKILL.md" in sources
    assert SKILLS_DIR / "48-copaper-ai-chinese-de-aigc" / "SKILL.md" in sources
    assert SKILLS_DIR / "49-voidborne-d-humanize-chinese" / "SKILL.md" in sources
    assert all(Path(path).exists() for path in sources)


def test_standard_zh_addendum_uses_both_humanizer_sources():
    addendum = build_humanizer_addendum(
        language="zh",
        strength="standard",
        section_kind="literature_review",
        source_text="首先，相关研究表明该方法具有重要意义。",
    )

    assert "Local Scientific Humanizer Strategy" in addendum
    assert "humanizer-zh-academic" in addendum
    assert "chinese-de-aigc" in addendum
    assert "humanize-cn-balanced" in addendum
    assert "纯净输出" in addendum
    assert "不新增事实" in addendum
    assert "不能写成聊天、讲课或宣传稿" in addendum


def test_non_zh_addendum_is_empty():
    assert build_humanizer_addendum(language="en", strength="standard") == ""


def test_methods_addendum_keeps_stability_rules():
    # v0.8 稳定控制的意图在 v1.2 由保守 profile 承接：不扩写、不口语化、保护科研事实。
    addendum = build_humanizer_addendum(
        language="zh",
        strength="standard",
        section_kind="methods",
        source_text="本文采用固定效应模型估计变量之间的关系。",
    )

    assert "zh_scientific_conservative" in addendum
    assert "不要为满足变化率进行大段扩写" in addendum
    assert "不要把方法、公式、变量和结果改成口语化解释" in addendum
    assert "科研准确性优先" in addendum
    assert "humanize-cn-balanced" not in addendum
