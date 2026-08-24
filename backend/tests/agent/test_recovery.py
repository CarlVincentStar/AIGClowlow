from datetime import datetime, timedelta, timezone

from app.agent.dependencies import get_agent_repository, recover_stale_agent_runs
from app.agent.domain import AgentRunSnapshot
from app.config import update_runtime_settings
from app.models.provider import RewriteResult


UTC = timezone.utc


class RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def rewrite(self, text, language, strength, options):
        self.calls.append(text)
        return RewriteResult(rewritten_text=text, raw={}, provider="test")


def test_startup_pauses_stale_run_without_resuming_external_calls():
    update_runtime_settings(agent_runtime_enabled=True)
    repo = get_agent_repository()
    now = datetime.now(UTC)
    repo.create_run(
        AgentRunSnapshot(
            run_id="stale-run",
            doc_id="doc-1",
            goal="recover safely",
            status="executing",
            constraints={
                "language": "zh",
                "strength": "standard",
                "authorized_editable_ids": [1],
            },
            budget={"max_provider_calls": 3},
            planner="deterministic",
            lease_owner="dead-worker",
            lease_expires_at=now - timedelta(seconds=5),
            heartbeat_at=now - timedelta(seconds=20),
            created_at=now - timedelta(minutes=2),
            updated_at=now - timedelta(minutes=1),
        )
    )
    provider = RecordingProvider()
    recovered = recover_stale_agent_runs(now=now, provider=provider)
    run = repo.get_run("stale-run")
    assert recovered[0].run_id == "stale-run"
    assert run.status == "paused"
    assert run.terminal_reason == "service_restart"
    assert provider.calls == []
