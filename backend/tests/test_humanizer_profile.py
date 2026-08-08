from pathlib import Path

from app.services.humanizer_profile import (
    available_humanizer_sources,
    build_rule_pack_prompt,
    detect_humanizer_risks,
    select_rule_pack,
)


def test_available_humanizer_sources_include_scientific_chinese_skill_set():
    sources = available_humanizer_sources()
    rel_paths = {str(path.relative_to(Path(__file__).resolve().parents[2])) for path in sources}

    assert "skills/Humanizer-zh-main/SKILL.md" in rel_paths
    assert "skills/humanizer-zh-academic-main/SKILL.md" in rel_paths
    assert "skills/humanizer-academic-zh-main/SKILL.md" in rel_paths
    assert "skills/humanize-cn/降AI率.md" in rel_paths
    assert "skills/humanize-cn/降ai.md" in rel_paths
    assert "skills/humanize-cn/维普降AI.md" in rel_paths
    assert "skills/48-copaper-ai-chinese-de-aigc/SKILL.md" in rel_paths
    assert "skills/48-copaper-ai-chinese-de-aigc/references/patterns.md" in rel_paths
    assert "skills/48-copaper-ai-chinese-de-aigc/references/academic-sections.md" in rel_paths
    assert "skills/48-copaper-ai-chinese-de-aigc/references/scoring.md" in rel_paths
    assert "skills/49-voidborne-d-humanize-chinese/SKILL.md" in rel_paths
    assert all(path.exists() for path in sources)


def test_literature_review_uses_stronger_scientific_humanizer_pack():
    risks = detect_humanizer_risks(
        "首先，相关研究表明该方法具有重要意义。其次，已有文献充分说明了该机制。"
    )
    pack = select_rule_pack(
        language="zh",
        strength="strong",
        section_kind="literature_review",
        risk_tags=risks,
    )

    assert pack.profile_id == "zh_scientific_humanized"
    assert "humanizer-zh-academic" in pack.source_names
    assert "chinese-de-aigc" in pack.source_names
    assert "humanize-chinese" in pack.source_names
    assert "句长方差" in "；".join(pack.rewrite_moves)
    assert "具体作者" in "；".join(pack.rewrite_moves)


def test_methods_section_uses_conservative_pack_without_verbose_cn_style():
    pack = select_rule_pack(
        language="zh",
        strength="strong",
        section_kind="methods",
        risk_tags=("low_risk_scientific_fact",),
    )
    prompt = build_rule_pack_prompt(pack)

    assert pack.profile_id == "zh_scientific_conservative"
    assert "humanize-cn-verbose" not in pack.source_names
    assert "专家讲解风格" not in prompt
    assert "不要把方法、公式、变量和结果改成口语化解释" in prompt
    assert "数字、公式、变量、引用和术语必须保持" in prompt


def test_high_risk_unknown_section_can_use_balanced_cn_variation_but_keeps_academic_guardrails():
    risks = detect_humanizer_risks("综上所述，该研究具有重要意义，并且由此可见该方法前景广阔。")
    pack = select_rule_pack(
        language="zh",
        strength="strong",
        section_kind="unknown",
        risk_tags=risks,
    )
    prompt = build_rule_pack_prompt(pack)

    assert pack.profile_id == "zh_scientific_humanized"
    assert "humanize-cn-balanced" in pack.source_names
    assert "可以适度增加解释性" in prompt
    assert "不能写成聊天、讲课或宣传稿" in prompt
    assert "不新增事实、案例、数据、作者或结论" in prompt
