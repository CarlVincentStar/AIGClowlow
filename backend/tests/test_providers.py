import pytest

from app.providers.mock import MockProvider
from app.providers.provider_a import (
    ProviderA,
    build_user_message,
    clean_rewritten_text,
    probe_provider_a,
)


def test_build_user_message_wraps_source_and_demands_plain_output():
    message = build_user_message(
        "因此，该方法具有重要作用。",
        language="zh",
        strength="standard",
        options={"seg_id": 3, "segment_type": "paragraph"},
    )

    assert "<source" in message
    assert "</source>" in message
    assert "segment_type=paragraph" in message
    assert "只输出改写后的正文" in message
    assert "不要解释" in message
    assert "因此，该方法具有重要作用。" in message


def test_build_user_message_includes_context_and_retry_hint():
    message = build_user_message(
        "当前段落。",
        language="zh",
        strength="strong",
        options={
            "seg_id": 2,
            "segment_type": "paragraph",
            "context_before": "上一段讲研究背景。",
            "context_after": "下一段进入方法。",
            "quality_retry_hint": "变化率过低，请重新改写。",
        },
    )

    assert "上一段讲研究背景" in message
    assert "下一段进入方法" in message
    assert "仅供理解上下文，不要改写进输出" in message
    assert "变化率过低" in message


def test_build_user_message_includes_readonly_strategy_context():
    message = build_user_message(
        "当前段落。",
        language="zh",
        strength="strong",
        options={
            "seg_id": 2,
            "segment_type": "paragraph",
            "section_kind": "discussion",
            "section_heading": "讨论",
            "humanizer_profile": "zh_scientific_humanized",
        },
    )

    assert "<strategy" in message
    assert "section_kind=discussion" in message
    assert "humanizer_profile=zh_scientific_humanized" in message
    assert "不要输出到结果中" in message


def test_build_user_message_includes_readonly_user_controls():
    message = build_user_message(
        "本文采用DID模型估计政策冲击的影响。",
        language="zh",
        strength="standard",
        options={
            "seg_id": 1,
            "segment_type": "paragraph",
            "preset": "scientific_paper",
            "protected_terms": ["DID模型", "政策冲击"],
        },
    )

    assert "<user_controls" in message
    assert "preset=scientific_paper" in message
    assert "DID模型" in message
    assert "政策冲击" in message
    assert "不要输出到结果中" in message
    # User controls are read-only evidence; an API key must never appear here.
    assert "Bearer" not in message
    assert "api_key" not in message.lower()


def test_build_user_message_includes_style_controls_as_metadata_only():
    message = build_user_message(
        "首先，本文研究数字化转型问题。",
        language="zh",
        strength="standard",
        options={
            "seg_id": 1,
            "segment_type": "paragraph",
            "preset": "scientific_paper",
            "style_profile": "custom",
            "change_density": "conservative",
            "style_sample_configured": True,
        },
    )

    assert "<user_controls" in message
    assert "style_profile=custom" in message
    assert "change_density=conservative" in message
    assert "style_sample_configured=true" in message
    assert "不要输出到结果中" in message


def test_clean_rewritten_text_removes_common_model_wrappers():
    cleaned = clean_rewritten_text("改写后：\n因此，该方法的实际作用更为清晰。", "原文")
    assert cleaned == "因此，该方法的实际作用更为清晰。"


def test_clean_rewritten_text_removes_markdown_fences():
    cleaned = clean_rewritten_text("```text\n因此，该方法的实际作用更为清晰。\n```", "原文")
    assert cleaned == "因此，该方法的实际作用更为清晰。"


def test_clean_rewritten_text_rejects_explanation_only_response():
    with pytest.raises(ValueError, match="explanation"):
        clean_rewritten_text("我已经根据要求完成了改写。", "原文")


def test_clean_rewritten_text_strips_exact_source_tag_echo():
    cleaned = clean_rewritten_text(
        '<source seg_id="2" segment_type="paragraph">\n这是改写后的正文。\n</source>',
        "这是原文。",
    )

    assert cleaned == "这是改写后的正文。"


def test_clean_rewritten_text_rejects_control_tag_leak():
    with pytest.raises(ValueError, match="control/context tags"):
        clean_rewritten_text(
            "这是改写后的正文。\n<user_controls>preset=scientific_paper</user_controls>",
            "这是原文。",
        )


def _fake_chat_response(content: str = "rewritten by vendor", tokens: int = 9):
    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"total_tokens": tokens},
            }

    return FakeResponse


def _fake_client(captured: dict, response_cls):
    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json, headers):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return response_cls()

    return FakeClient


@pytest.mark.asyncio
async def test_mock_provider_returns_clean_strategy_driven_rewrite():
    provider = MockProvider()

    result = await provider.rewrite("原始段落", language="zh", strength="standard", options={})

    assert result.rewritten_text != "原始段落"
    assert "[Mock rewritten]" not in result.rewritten_text
    assert "原始段落" in result.rewritten_text
    assert result.provider == "mock"


@pytest.mark.asyncio
async def test_provider_a_uses_openai_chat_completions(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client(captured, _fake_chat_response())(),
    )

    provider = ProviderA(
        base_url="https://vendor.example/v1", api_key="secret", model="deepseek-chat", timeout=12
    )
    result = await provider.rewrite(
        "source text", language="en", strength="light", options={"prompt_profile": "en_light_academic_polish"}
    )

    assert captured["url"] == "https://vendor.example/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer secret"
    assert captured["json"]["model"] == "deepseek-chat"
    messages = captured["json"]["messages"]
    assert messages[0]["role"] == "system"
    user_message = messages[-1]
    assert user_message["role"] == "user"
    assert "<source" in user_message["content"]
    assert "source text" in user_message["content"]
    assert "secret" not in str(captured["json"])
    assert result.rewritten_text == "rewritten by vendor"
    assert result.tokens_used == 9
    assert result.provider == "provider_a"


@pytest.mark.asyncio
async def test_provider_a_does_not_duplicate_chat_completions_suffix(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client(captured, _fake_chat_response())(),
    )

    provider = ProviderA(
        base_url="https://vendor.example/v1/chat/completions", api_key="secret", model="m"
    )
    await provider.rewrite("text", language="en", strength="light", options={})

    assert captured["url"] == "https://vendor.example/v1/chat/completions"


@pytest.mark.asyncio
async def test_provider_a_passes_sampling_params(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client(captured, _fake_chat_response("rewritten", 3))(),
    )

    provider = ProviderA(base_url="https://vendor.example/v1", api_key="secret", model="m")
    await provider.rewrite(
        "source text",
        language="zh",
        strength="strong",
        options={"strategy_strength": "aggressive", "temperature": 0.8, "top_p": 0.92},
    )

    assert captured["json"]["temperature"] == 0.8
    assert captured["json"]["top_p"] == 0.92


@pytest.mark.asyncio
async def test_provider_a_sends_strategy_system_prompt(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client(captured, _fake_chat_response("rewritten", 3))(),
    )

    provider = ProviderA(base_url="https://vendor.example/v1", api_key="secret", model="m")
    await provider.rewrite(
        "source text",
        language="zh",
        strength="standard",
        options={"prompt_profile": "zh_standard_academic_rewrite"},
    )

    system_message = captured["json"]["messages"][0]
    assert system_message["role"] == "system"
    assert "中文学术论文" in system_message["content"]
    # API key must never leak into the request body.
    assert "secret" not in str(captured["json"])


@pytest.mark.asyncio
async def test_provider_a_rejects_empty_rewrite_response(monkeypatch):
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client({}, _fake_chat_response(content=""))(),
    )

    provider = ProviderA(base_url="https://vendor.example/v1", api_key="secret", model="m")

    with pytest.raises(ValueError, match="empty rewritten_text"):
        await provider.rewrite("source text", language="en", strength="light", options={})


@pytest.mark.asyncio
async def test_probe_provider_a_reports_auth_failure(monkeypatch):
    class FakeResponse:
        status_code = 401

        def json(self):
            return {}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json, headers):
            return FakeResponse()

    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient", lambda timeout: FakeClient()
    )

    result = await probe_provider_a("https://vendor.example/v1", "bad-key", "m")
    assert result["ok"] is False
    assert result["error_code"] == "auth_failed"


@pytest.mark.asyncio
async def test_probe_provider_a_reports_unreachable(monkeypatch):
    import httpx

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json, headers):
            raise httpx.ConnectError("refused")

    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient", lambda timeout: FakeClient()
    )

    result = await probe_provider_a("https://nope.invalid/v1", "key", "m")
    assert result["ok"] is False
    assert result["error_code"] == "service_unreachable"


@pytest.mark.asyncio
async def test_provider_a_includes_quality_retry_hint_without_leaking_key(monkeypatch):
    captured = {}

    async def fake_post(self, url, json, headers):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers

        class Response:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "choices": [{"message": {"content": "改写后的文本。"}}],
                    "usage": {"total_tokens": 12},
                }

        return Response()

    monkeypatch.setattr("httpx.AsyncClient.post", fake_post)
    provider = ProviderA(base_url="https://api.example.com/v1", api_key="secret-key", model="demo")

    await provider.rewrite(
        "原文。",
        language="zh",
        strength="standard",
        options={
            "system_prompt": "系统提示。",
            "quality_retry_hint": "变化率过低，请重新改写。",
        },
    )

    body = captured["json"]
    user_message = body["messages"][-1]["content"]
    assert "变化率过低" in user_message
    assert "secret-key" not in str(body)
    assert captured["headers"]["Authorization"] == "Bearer secret-key"


@pytest.mark.asyncio
async def test_mock_provider_avoids_malformed_zh_collocation_for_significant_impact():
    provider = MockProvider()

    result = await provider.rewrite(
        "综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。",
        language="zh",
        strength="standard",
        options={},
    )

    assert "可观察的影响企业绩效" not in result.rewritten_text
    assert "数字化转型对企业绩效" in result.rewritten_text
    assert result.rewritten_text != "综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。"


@pytest.mark.asyncio
async def test_mock_provider_retry_hint_does_not_repeat_malformed_collocation():
    provider = MockProvider()

    result = await provider.rewrite(
        "综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。",
        language="zh",
        strength="standard",
        options={"quality_retry_hint": "疑似语病或搭配问题：可观察的影响"},
    )

    assert "可观察的影响企业绩效" not in result.rewritten_text
    assert "显著影响企业绩效" not in result.rewritten_text


@pytest.mark.asyncio
async def test_probe_provider_a_success(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "app.providers.provider_a.httpx.AsyncClient",
        lambda timeout: _fake_client(captured, _fake_chat_response("ok"))(),
    )

    result = await probe_provider_a("https://vendor.example/v1", "key", "m")
    assert result["ok"] is True
    assert captured["url"].endswith("/chat/completions")


def test_clean_rewritten_text_rejects_markdown_rewrite_explanation_block():
    leaked = (
        "电磁波在界面处的传播会受到边界条件约束。\n\n"
        "### 主要改写操作说明\n"
        "1. **句法深度重组**：\n"
        "* 原文“根据傅里叶光学理论”被调整。"
    )

    with pytest.raises(ValueError, match="explanation"):
        clean_rewritten_text(leaked, "根据傅里叶光学理论，电磁波传播受到边界条件约束。")


def test_clean_rewritten_text_rejects_original_rewritten_labels():
    leaked = "原文：该方法具有重要意义。\n修改后：该方法的作用更为明确。"

    with pytest.raises(ValueError, match="explanation|wrapper|labels"):
        clean_rewritten_text(leaked, "该方法具有重要意义。")


def test_clean_rewritten_text_rejects_v06_inline_explanation_leak():
    leaked = (
        "透镜焦距改变后，波前传播路径和能量分布都会随之变化。"
        "### 主要改写操作说明1. **句法深度重组**："
        "* 原文“根据傅里叶光学理论”被调整为现象先行。"
    )

    with pytest.raises(ValueError, match="explanation|wrapper|labels"):
        clean_rewritten_text(
            leaked,
            "根据傅里叶光学理论，透镜焦距会影响波前传播和能量分布。",
        )


@pytest.mark.asyncio
async def test_mock_provider_retry_variation_meets_standard_change_floor():
    """v1.0 F-13: a retry-hinted mock rewrite must change at least as much as
    the standard-strength audit floor, otherwise demo-mode retries are
    deterministically worse than the first attempt and the segment fails."""
    from app.services.strategy import MIN_CHANGED_RATIO_BY_STRENGTH, changed_ratio

    provider = MockProvider()
    original = (
        "本研究基于2015-2023年的面板数据，实证检验了数字化转型对企业绩效的影响。"
        "结果表明，数字化转型显著促进了企业绩效提升。"
    )

    result = await provider.rewrite(
        original,
        language="zh",
        strength="standard",
        options={"quality_retry_hint": "改写变化率过低，请进一步重组句式。"},
    )

    ratio = changed_ratio(original, result.rewritten_text)
    assert ratio >= MIN_CHANGED_RATIO_BY_STRENGTH["standard"], ratio
    # Length must stay inside the audit's expansion cap for standard strength.
    assert len(result.rewritten_text) / len(original) <= 1.18


def test_provider_a_user_message_contains_candidate_goal_as_control_only():
    message = build_user_message(
        "首先，该方法具有重要意义。",
        language="zh",
        strength="strong",
        options={
            "seg_id": 1,
            "segment_type": "paragraph",
            "candidate_index": 2,
            "candidate_count": 3,
            "candidate_goal": "节奏自然优先：调整长短句分布，减少模板化学术连接词。",
        },
    )

    assert "<candidate" in message
    assert "candidate_index=2/3" in message
    assert "节奏自然优先" in message
    assert "不要输出" in message or "不要改写进输出" in message
    assert "<source" in message


@pytest.mark.asyncio
async def test_mock_provider_assertive_density_diverges_from_conservative():
    provider = MockProvider()
    text = "本研究提出一种新的方法，并分析其对企业绩效的影响。"

    conservative = await provider.rewrite(
        text, language="zh", strength="standard", options={"change_density": "conservative"}
    )
    assertive = await provider.rewrite(
        text, language="zh", strength="standard", options={"change_density": "assertive"}
    )

    assert conservative.rewritten_text != assertive.rewritten_text
    assert "[Mock rewritten]" not in assertive.rewritten_text


@pytest.mark.asyncio
async def test_mock_provider_candidate_goal_changes_output():
    provider = MockProvider()
    text = "首先，该方法具有重要意义。其次，该机制具有重要作用。"

    first = await provider.rewrite(
        text,
        language="zh",
        strength="strong",
        options={"candidate_index": 1, "candidate_goal": "句式重组优先"},
    )
    second = await provider.rewrite(
        text,
        language="zh",
        strength="strong",
        options={"candidate_index": 2, "candidate_goal": "节奏自然优先"},
    )

    assert first.rewritten_text != second.rewritten_text
    assert "综上所述" not in second.rewritten_text
