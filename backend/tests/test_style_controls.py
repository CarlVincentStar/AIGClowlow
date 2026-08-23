from app.services.style_controls import build_style_prompt, normalize_style_sample


def test_build_style_prompt_for_journal_polish_has_guardrails():
    prompt = build_style_prompt(
        style_profile="journal_polish",
        change_density="balanced",
        style_sample=None,
    )

    assert "期刊论文" in prompt
    assert "不新增事实" in prompt
    assert "不要承诺检测通过" not in prompt


def test_custom_style_sample_is_summarized_not_copied_raw():
    sample = "本文认为，模型选择需要回到研究问题本身。较短句与较长句交替出现，能让论证更稳。"

    prompt = build_style_prompt(
        style_profile="custom",
        change_density="conservative",
        style_sample=sample,
    )

    assert "自定义风格样例特征" in prompt
    assert sample not in prompt
    assert "保守改写密度" in prompt


def test_normalize_style_sample_strips_empty_and_caps_length():
    assert normalize_style_sample("   ") is None
    assert normalize_style_sample("  abc  ") == "abc"
    assert len(normalize_style_sample("x" * 2000)) == 1500


def test_build_style_prompt_is_the_only_durable_custom_style_artifact():
    sample = "这是只允许在内存中出现的原始风格样例。句子长短交替。"

    durable = build_style_prompt("custom", "balanced", sample)

    assert sample not in durable
    assert durable.count("自定义风格样例特征") == 1
    assert durable.endswith("硬性边界：不新增事实、案例、数据、作者、引用、实验结果或结论。")
