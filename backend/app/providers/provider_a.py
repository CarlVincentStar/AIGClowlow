from typing import Any

import httpx

from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider


class ProviderA(RewriteProvider):
    def __init__(self, base_url: str, api_key: str, timeout: int = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        # TODO: 按供应商文档填写字段映射、鉴权方式、限流字段和响应结构。
        # options 由 app.services.strategy.build_rewrite_options 生成，携带强度映射
        # 后的 strategy_strength 及采样参数 / prompt profile，供应商适配在此消费。
        payload = {
            "text": text,
            "language": language,
            "strength": options.get("strategy_strength", strength),
            "temperature": options.get("temperature"),
            "top_p": options.get("top_p"),
            "prompt_profile": options.get("prompt_profile"),
            "options": options,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(f"{self.base_url}/rewrite", json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

        return RewriteResult(
            rewritten_text=data.get("rewritten_text", ""),
            raw=data,
            tokens_used=data.get("usage", {}).get("total_tokens"),
            provider="provider_a",
        )
