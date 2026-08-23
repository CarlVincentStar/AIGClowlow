from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    rewrite_provider: str = Field(default="mock", alias="REWRITE_PROVIDER")
    rewrite_api_base_url: str = Field(default="", alias="REWRITE_API_BASE_URL")
    rewrite_api_key: str = Field(default="", alias="REWRITE_API_KEY")
    rewrite_model: str = Field(default="deepseek-chat", alias="REWRITE_MODEL")
    rewrite_timeout: int = Field(default=60, alias="REWRITE_TIMEOUT")
    rewrite_concurrency: int = Field(default=5, alias="REWRITE_CONCURRENCY")
    rewrite_max_chars: int = Field(default=1500, alias="REWRITE_MAX_CHARS")
    rewrite_quality_check: bool = Field(default=False, alias="REWRITE_QUALITY_CHECK")
    # v1.5 bounded best-of-N candidate counts for high-risk zh discursive
    # sections. light is always 1; conservative scientific-fact sections are
    # always 1. Values are clamped to 1-3 to cap provider cost/latency.
    rewrite_candidates_standard: int = Field(default=2, alias="REWRITE_CANDIDATES_STANDARD")
    rewrite_candidates_strong: int = Field(default=3, alias="REWRITE_CANDIDATES_STRONG")
    retention_hours: int = Field(default=1, alias="RETENTION_HOURS")
    # How often the background lifespan loop sweeps expired documents/tasks so
    # sensitive data is reclaimed even when the server is idle (no new uploads).
    cleanup_interval_seconds: int = Field(default=300, alias="CLEANUP_INTERVAL_SECONDS")
    agent_runtime_enabled: bool = Field(default=False, alias="AGENT_RUNTIME_ENABLED")
    agent_db_path: Path = Field(
        default=Path("backend/data/agent_runs.sqlite3"), alias="AGENT_DB_PATH"
    )
    agent_data_dir: Path = Field(
        default=Path("backend/data/agent_artifacts"), alias="AGENT_DATA_DIR"
    )
    agent_planner: str = Field(default="deterministic", alias="AGENT_PLANNER")
    agent_planner_base_url: str = Field(default="", alias="AGENT_PLANNER_BASE_URL")
    agent_planner_api_key: str = Field(default="", alias="AGENT_PLANNER_API_KEY")
    agent_planner_model: str = Field(default="", alias="AGENT_PLANNER_MODEL")
    agent_max_steps: int = Field(default=40, ge=1, le=40, alias="AGENT_MAX_STEPS")
    agent_max_planner_calls: int = Field(
        default=20, ge=1, le=20, alias="AGENT_MAX_PLANNER_CALLS"
    )
    agent_max_replans: int = Field(default=5, ge=0, le=5, alias="AGENT_MAX_REPLANS")
    agent_max_no_progress: int = Field(
        default=3, ge=1, le=3, alias="AGENT_MAX_NO_PROGRESS"
    )
    agent_max_wall_seconds: int = Field(
        default=900, ge=10, le=900, alias="AGENT_MAX_WALL_SECONDS"
    )
    agent_audit_retention_hours: int | None = Field(
        default=None, ge=0, alias="AGENT_AUDIT_RETENTION_HOURS"
    )

    @field_validator("agent_db_path", "agent_data_dir", mode="after")
    @classmethod
    def _resolve_agent_path(cls, value: Path) -> Path:
        repo_root = Path(__file__).resolve().parents[2]
        return value if value.is_absolute() else (repo_root / value).resolve()

    @field_validator("agent_audit_retention_hours", mode="before")
    @classmethod
    def _empty_agent_retention_is_none(cls, value: int | str | None) -> int | str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("rewrite_candidates_standard", "rewrite_candidates_strong", mode="before")
    @classmethod
    def _clamp_candidate_count(cls, value: int | str) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = 1
        return max(1, min(3, parsed))

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        populate_by_name=True,
        extra="ignore",
    )


_RUNTIME_OVERRIDES: dict[str, Any] = {}


@lru_cache
def get_settings() -> Settings:
    return Settings(**_RUNTIME_OVERRIDES)


def update_runtime_settings(**values: Any) -> Settings:
    """Apply local runtime settings entered from the app settings panel.

    These overrides live in backend memory only. They let a local user connect a
    provider without rebuilding the frontend or writing secrets into frontend
    code.
    """
    for key, value in values.items():
        if value is not None:
            field = Settings.model_fields.get(key)
            override_key = field.alias if field and field.alias else key
            _RUNTIME_OVERRIDES[override_key] = value
    get_settings.cache_clear()
    return get_settings()


def clear_runtime_settings() -> None:
    _RUNTIME_OVERRIDES.clear()
    get_settings.cache_clear()
