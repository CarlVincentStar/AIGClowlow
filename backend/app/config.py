from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    rewrite_provider: str = Field(default="mock", alias="REWRITE_PROVIDER")
    rewrite_api_base_url: str = Field(default="", alias="REWRITE_API_BASE_URL")
    rewrite_api_key: str = Field(default="", alias="REWRITE_API_KEY")
    rewrite_timeout: int = Field(default=60, alias="REWRITE_TIMEOUT")
    rewrite_concurrency: int = Field(default=5, alias="REWRITE_CONCURRENCY")
    rewrite_max_chars: int = Field(default=1500, alias="REWRITE_MAX_CHARS")
    rewrite_quality_check: bool = Field(default=False, alias="REWRITE_QUALITY_CHECK")
    retention_hours: int = Field(default=1, alias="RETENTION_HOURS")

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        populate_by_name=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
