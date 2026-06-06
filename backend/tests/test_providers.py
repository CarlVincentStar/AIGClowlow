import pytest

from app.providers.mock import MockProvider
from app.providers.provider_a import ProviderA


@pytest.mark.asyncio
async def test_mock_provider_marks_text_for_integration():
    provider = MockProvider()

    result = await provider.rewrite("原始段落", language="zh", strength="standard", options={})

    assert result.rewritten_text == "[Mock rewritten][standard][zh] 原始段落"
    assert result.provider == "mock"


@pytest.mark.asyncio
async def test_provider_a_keeps_mapping_inside_provider(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"rewritten_text": "rewritten by vendor", "usage": {"total_tokens": 9}}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json, headers):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr("app.providers.provider_a.httpx.AsyncClient", lambda timeout: FakeClient())

    provider = ProviderA(base_url="https://vendor.example/api", api_key="secret", timeout=12)
    result = await provider.rewrite("source text", language="en", strength="light", options={"trace": True})

    assert captured["url"] == "https://vendor.example/api/rewrite"
    assert captured["headers"]["Authorization"] == "Bearer secret"
    assert captured["json"]["text"] == "source text"
    assert captured["json"]["language"] == "en"
    assert captured["json"]["strength"] == "light"
    assert result.rewritten_text == "rewritten by vendor"
    assert result.tokens_used == 9
    assert result.provider == "provider_a"
