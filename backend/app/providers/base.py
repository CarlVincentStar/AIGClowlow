from abc import ABC, abstractmethod
from typing import Any

from app.models.provider import DetectResult, RewriteResult


class RewriteProvider(ABC):
    @abstractmethod
    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        """Rewrite one text segment through a provider."""

    async def detect(self, text: str, language: str) -> DetectResult | None:
        return None
