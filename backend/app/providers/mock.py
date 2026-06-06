from typing import Any

from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider


class MockProvider(RewriteProvider):
    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        return RewriteResult(
            rewritten_text=f"[Mock rewritten][{strength}][{language}] {text}",
            raw={"mock": True, "options": options},
            provider="mock",
        )
