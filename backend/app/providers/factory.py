from app.config import get_settings
from app.providers.base import RewriteProvider
from app.providers.mock import MockProvider
from app.providers.provider_a import ProviderA


def get_provider() -> RewriteProvider:
    settings = get_settings()
    if settings.rewrite_provider.lower() in {"", "mock"}:
        return MockProvider()
    if settings.rewrite_provider.lower() in {"providera", "provider_a", "providera"}:
        return ProviderA(
            base_url=settings.rewrite_api_base_url,
            api_key=settings.rewrite_api_key,
            model=settings.rewrite_model,
            timeout=settings.rewrite_timeout,
        )
    raise ValueError(f"Unsupported REWRITE_PROVIDER: {settings.rewrite_provider}")
