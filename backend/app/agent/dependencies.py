"""Settings-derived factories for the bounded agent runtime."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agent.artifacts import AgentArtifactStore
from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.agent.planners.model import get_planner
from app.agent.policy import AgentPolicy
from app.agent.repository import AgentRepository
from app.agent.runner import TERMINAL_STATUSES, AgentRunner
from app.agent.tools.registry import build_tool_registry
from app.config import get_settings
from app.providers.factory import get_provider
from app.services.store import register_active_agent_lookup, register_document_delete_hook


_repository: AgentRepository | None = None
_repository_path: Path | None = None
_artifact_store: AgentArtifactStore | None = None
_artifact_dir: Path | None = None


def clear_agent_dependencies() -> None:
    global _repository, _repository_path, _artifact_store, _artifact_dir
    _repository = None
    _repository_path = None
    _artifact_store = None
    _artifact_dir = None


def get_agent_repository() -> AgentRepository:
    global _repository, _repository_path
    path = get_settings().agent_db_path
    if _repository is None or _repository_path != path:
        _repository = AgentRepository(path)
        _repository_path = path
    _repository.initialize()
    return _repository


def get_artifact_store() -> AgentArtifactStore:
    global _artifact_store, _artifact_dir
    directory = get_settings().agent_data_dir
    if _artifact_store is None or _artifact_dir != directory:
        _artifact_store = AgentArtifactStore(directory)
        _artifact_dir = directory
    return _artifact_store


def get_agent_runner() -> AgentRunner:
    settings = get_settings()
    return AgentRunner(
        repository=get_agent_repository(),
        artifact_store=get_artifact_store(),
        planner=get_planner(settings),
        policy=AgentPolicy(),
        registry=build_tool_registry(),
        provider=get_provider(),
        rewrite_concurrency=max(1, int(settings.rewrite_concurrency)),
    )


def _lookup_active_agent_run(doc_id: str) -> str | None:
    run = get_agent_repository().find_active_run_for_document(doc_id)
    return None if run is None else run.run_id


def _delete_agent_state(doc_id: str) -> None:
    get_artifact_store().delete(doc_id)
    get_agent_repository().delete_run_links_for_document(doc_id)


def bind_agent_runtime_hooks() -> None:
    register_active_agent_lookup(_lookup_active_agent_run)
    register_document_delete_hook(_delete_agent_state)


def recover_stale_agent_runs(
    *,
    now: datetime | None = None,
    provider: Any | None = None,
) -> list[AgentRunSnapshot]:
    """Pause runs whose leases died with the previous process.

    ``provider`` is accepted so tests can prove recovery never resumes external
    calls. The production path never uses it.
    """
    del provider
    repo = get_agent_repository()
    clock = now or datetime.now(timezone.utc)
    recovered: list[AgentRunSnapshot] = []
    for run in repo.list_stale_active_runs(clock):
        if run.status in TERMINAL_STATUSES or run.status == "paused":
            if run.lease_owner:
                repo.release_lease(run.run_id, run.lease_owner)
            continue
        event_time = max(clock, run.updated_at)
        paused = repo.append_event(
            AgentEvent(
                run_id=run.run_id,
                sequence=run.last_sequence + 1,
                step_id=f"recover-{run.last_sequence + 1}",
                event_type="run.paused",
                summary="Run paused after service restart.",
                payload={"reason": "service_restart"},
                created_at=event_time,
            ),
            run.version,
        )
        if paused.lease_owner:
            repo.release_lease(paused.run_id, paused.lease_owner)
        recovered.append(repo.get_run(run.run_id) or paused)
    return recovered
