from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.agent.artifacts import AgentArtifactStore, ArtifactError
from app.agent.domain import AgentEvent, AgentRunSnapshot, PlannerDecision, RunUsage
from app.agent.planners.base import PlannerContext
from app.agent.planners.deterministic import DeterministicPlanner
from app.agent.planners.model import PlannerOutputError
from app.agent.policy import AgentPolicy
from app.agent.reducer import reduce_event
from app.agent.repository import AgentRepository, RepositoryError
from app.agent.runner import (
    CHECKPOINT_RESOLUTIONS,
    AgentRunner,
    DurableProviderCallGate,
)
from app.agent.tools.registry import build_tool_registry
from app.models.document import Document, QualityReport, Segment
from app.models.provider import RewriteResult
from app.services.segment_executor import (
    ProviderCallBudgetExhausted,
    ProviderCallCancelled,
    QualityCheckFailed,
)
from app.services.store import clear_store, get_document, get_source_bytes, save_document
from app.services.style_controls import build_style_prompt


UTC = timezone.utc


class RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        self.calls.append(
            {
                "language": language,
                "strength": strength,
                "candidate_count": options.get("candidate_count"),
            }
        )
        return RewriteResult(
            rewritten_text=f"{text}（已安全改写）",
            raw={"provider-secret": "must-never-be-persisted"},
            provider="test-provider",
        )


async def passing_executor(**kwargs: Any) -> RewriteResult:
    await kwargs["before_provider_call"]()
    result = await kwargs["provider"].rewrite(
        kwargs["segment"].text,
        language=kwargs["language"],
        strength=kwargs["strength"],
        options={"candidate_count": kwargs["candidate_count_override"]},
    )
    kwargs["segment"].quality_report = QualityReport(
        action="pass",
        evidence_level="provider_review",
        meaning_check_status="passed",
        integrity_status="passed",
    )
    return result


async def hard_failure_executor(**kwargs: Any) -> RewriteResult:
    raise QualityCheckFailed("private hard failure detail")


class AlwaysInvalidPlanner:
    name = "invalid-test-planner"

    def __init__(self) -> None:
        self.calls: list[str | None] = []

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        self.calls.append(context.validation_error)
        raise PlannerOutputError("provider raw response and secret")


class RepeatingInspectPlanner:
    name = "repeating-inspect"

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        return PlannerDecision(
            action="call_tool",
            tool_name="document.inspect",
            arguments={},
            reason_summary="Inspect the same bounded structure.",
            expected_observation="The same bounded facts.",
        )


class RepeatingDiagnosticsPlanner:
    name = "repeating-diagnostics"

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        return PlannerDecision(
            action="call_tool",
            tool_name="diagnostics.run",
            arguments={},
            reason_summary="Repeat the same bounded diagnostics.",
            expected_observation="The same bounded evidence.",
        )


class InvalidThenValidPlanner:
    name = "invalid-then-valid"

    def __init__(self) -> None:
        self.calls = 0

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        self.calls += 1
        if self.calls == 1:
            return {"action": "call_tool"}  # type: ignore[return-value]
        return PlannerDecision(
            action="finish",
            reason_summary="Repaired bounded decision.",
            expected_observation="Final review checkpoint.",
        )


class SecretSummaryPlanner:
    name = "secret-summary"

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        return PlannerDecision(
            action="finish",
            reason_summary='{"api_key":"json-secret-planner-token"}',
            expected_observation="Authorization: Basic basic-secret-planner-token",
        )


class RewriteThenFinishPlanner:
    name = "rewrite-then-finish"

    def __init__(self) -> None:
        self.calls = 0

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        self.calls += 1
        if self.calls == 1:
            return PlannerDecision(
                action="call_tool",
                tool_name="rewrite.generate_candidates",
                arguments={"segment_ids": [1], "candidate_count": 1},
                reason_summary="Rewrite the frozen segment.",
                expected_observation="One bounded mutation.",
            )
        return PlannerDecision(
            action="finish",
            reason_summary="Bounded rewriting is complete.",
            expected_observation="A final review checkpoint.",
        )


class FailingSaveArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        raise ArtifactError("private storage detail")

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


class FailSecondSaveArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate
        self.save_calls = 0

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        self.save_calls += 1
        if self.save_calls == 2:
            raise ArtifactError("second save must not be required")
        self.delegate.save(
            document,
            source_bytes,
            commit_guard=commit_guard,
            commit_fence=commit_fence,
        )

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


class PersistThenBecomeUnreadableArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate
        self.save_calls = 0

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        self.save_calls += 1
        self.delegate.save(
            document,
            source_bytes,
            commit_guard=commit_guard,
            commit_fence=commit_fence,
        )
        raise ArtifactError("commit acknowledgement was lost")

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        if self.save_calls:
            raise ArtifactError("canonical snapshot cannot be verified")
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


class BlockingSaveArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate
        self.entered = threading.Event()
        self.release = threading.Event()

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        self.entered.set()
        if not self.release.wait(timeout=3):
            raise ArtifactError("test save release timed out")
        self.delegate.save(
            document,
            source_bytes,
            commit_guard=commit_guard,
            commit_fence=commit_fence,
        )

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


class BlockingLoadArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate
        self.block_enabled = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        self.delegate.save(
            document,
            source_bytes,
            commit_guard=commit_guard,
            commit_fence=commit_fence,
        )

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        if self.block_enabled:
            self.entered.set()
            if not self.release.wait(timeout=3):
                raise ArtifactError("test load release timed out")
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


class LeaseRaceArtifactStore:
    def __init__(self, delegate: AgentArtifactStore) -> None:
        self.delegate = delegate
        self.entered = threading.Event()
        self.release = threading.Event()

    def save(
        self,
        document: Document,
        source_bytes: bytes | None = None,
        *,
        commit_guard: Any = None,
        commit_fence: Any = None,
    ) -> None:
        self.entered.set()
        if not self.release.wait(timeout=3):
            raise ArtifactError("test save release timed out")
        if commit_guard is None and commit_fence is None:
            self.delegate.save(document, source_bytes)
        else:
            self.delegate.save(
                document,
                source_bytes,
                commit_guard=commit_guard,
                commit_fence=commit_fence,
            )

    def load(self, doc_id: str) -> tuple[Document, bytes | None]:
        return self.delegate.load(doc_id)

    def load_run_controls(self, doc_id: str, run_id: str) -> dict[str, str]:
        return self.delegate.load_run_controls(doc_id, run_id)


@dataclass
class AgentFixture:
    repo: AgentRepository
    artifacts: AgentArtifactStore
    provider: RecordingProvider
    runner: AgentRunner
    root: Path

    def create_run(
        self,
        *,
        run_id: str = "run-1",
        doc_id: str = "doc-1",
        planner: str = "deterministic",
        candidate_count: int = 1,
        max_provider_calls: int = 10,
        max_no_progress: int = 3,
        max_planner_calls: int = 20,
        max_replans: int = 5,
        segment_ids: tuple[int, ...] = (1,),
        usage: RunUsage | None = None,
    ) -> str:
        document = Document(
            doc_id=doc_id,
            filename="private.docx",
            language="zh",
            segments=[
                Segment(
                    seg_id=segment_id,
                    type="paragraph",
                    text=f"私密正文{segment_id}，仅用于运行器测试。",
                )
                for segment_id in segment_ids
            ],
        )
        source = b"PK\x03\x04private-source-bytes"
        save_document(document, source)
        self.artifacts.save(document, source)
        self.artifacts.save_run_controls(
            doc_id,
            run_id,
            {
                "style_prompt": build_style_prompt(
                    "academic_natural", "balanced", None
                )
            },
        )
        now = datetime.now(UTC)
        snapshot = AgentRunSnapshot(
            run_id=run_id,
            doc_id=doc_id,
            goal="在不改变事实的前提下优化表达",
            constraints={
                "language": "zh",
                "strength": "standard",
                "candidate_count": candidate_count,
                "authorized_editable_ids": list(segment_ids),
            },
            budget={
                "max_provider_calls": max_provider_calls,
                "max_no_progress": max_no_progress,
                "max_planner_calls": max_planner_calls,
                "max_replans": max_replans,
            },
            planner=planner,
            artifact_ref=f"artifact://{doc_id}",
            usage=usage or RunUsage(),
            created_at=now,
            updated_at=now,
        )
        self.repo.create_run(snapshot)
        self.repo.append_event(
            AgentEvent(
                run_id=run_id,
                sequence=1,
                step_id="run-created",
                event_type="run.created",
                summary="Run created.",
                created_at=now,
            ),
            expected_version=0,
        )
        return run_id


@pytest.fixture(autouse=True)
def _clear_document_store():
    clear_store()
    yield
    clear_store()


@pytest.fixture
def agent_fixture(tmp_path: Path) -> AgentFixture:
    repo = AgentRepository(tmp_path / "agent.sqlite3")
    repo.initialize()
    artifacts = AgentArtifactStore(tmp_path / "artifacts")
    provider = RecordingProvider()
    runner = AgentRunner(
        repository=repo,
        artifact_store=artifacts,
        planner=DeterministicPlanner(),
        policy=AgentPolicy(),
        registry=build_tool_registry(),
        provider=provider,
        segment_executor=passing_executor,
        rewrite_concurrency=4,
    )
    return AgentFixture(repo, artifacts, provider, runner, tmp_path)


@pytest.mark.asyncio
async def test_runner_reaches_final_review_with_ordered_public_events(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    assert run.status == "awaiting_human"
    assert run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "final_review"
    events = agent_fixture.repo.list_events(run_id)
    types = [event.event_type for event in events]
    assert types[0] == "run.created"
    assert "tool.completed" in types
    assert types[-1] == "checkpoint.requested"
    serialized = str([event.model_dump(mode="json") for event in events])
    assert "私密正文" not in serialized
    assert "provider-secret" not in serialized
    assert run.usage.provider_calls == len(agent_fixture.provider.calls) == 1
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 1


@pytest.mark.asyncio
async def test_runner_restores_document_and_source_bytes_from_artifact(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    clear_store()

    await agent_fixture.runner.advance_once(run_id)

    assert get_document("doc-1") is not None
    assert get_source_bytes("doc-1") == b"PK\x03\x04private-source-bytes"


@pytest.mark.asyncio
async def test_advance_once_releases_lease_and_returns_repository_snapshot(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()

    returned = await agent_fixture.runner.advance_once(run_id)
    stored = agent_fixture.repo.get_run(run_id)

    assert stored is not None
    assert returned == stored
    assert returned.lease_owner is None
    assert returned.lease_expires_at is None
    assert returned.heartbeat_at is None


@pytest.mark.asyncio
async def test_release_lease_failure_appends_stable_run_failed_without_recursion(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    run_id = agent_fixture.create_run()
    original_release = agent_fixture.repo.release_lease
    calls = 0

    def fail_once(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RepositoryError("private release SQL and path")
        original_release(*args, **kwargs)

    monkeypatch.setattr(agent_fixture.repo, "release_lease", fail_once)

    returned = await agent_fixture.runner.advance_once(run_id)

    assert calls == 1
    assert returned.status == "failed"
    assert returned.terminal_reason == "lease_release_failed"
    assert returned.lease_owner is not None
    raw = str(
        [
            event.model_dump(mode="json")
            for event in agent_fixture.repo.list_events(run_id)
        ]
    )
    assert "private release" not in raw


@pytest.mark.asyncio
async def test_runner_stops_at_hard_failure_checkpoint(agent_fixture: AgentFixture):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.segment_executor = hard_failure_executor

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.status == "awaiting_human"
    assert run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "integrity_failure"


@pytest.mark.asyncio
async def test_invalid_planner_output_gets_one_repair_then_checkpoint(
    agent_fixture: AgentFixture,
):
    planner = AlwaysInvalidPlanner()
    agent_fixture.runner.planner = planner
    run_id = agent_fixture.create_run(planner=planner.name)

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "planner_invalid_output"
    assert planner.calls == [None, "planner_output_invalid"]
    assert run.usage.planner_calls == 2
    assert agent_fixture.repo.count_planner_call_reservations(run_id) == 2
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 0
    raw = str([event.model_dump(mode="json") for event in agent_fixture.repo.list_events(run_id)])
    assert "provider raw response" not in raw


@pytest.mark.asyncio
async def test_legacy_planner_usage_plus_pending_repair_cannot_exceed_budget(
    agent_fixture: AgentFixture,
):
    planner = AlwaysInvalidPlanner()
    agent_fixture.runner.planner = planner
    run_id = agent_fixture.create_run(
        planner=planner.name,
        max_planner_calls=6,
        usage=RunUsage(planner_calls=5),
    )

    blocked = await agent_fixture.runner.advance_once(run_id)

    assert blocked.status == "awaiting_human"
    assert blocked.open_checkpoint is not None
    assert blocked.open_checkpoint.kind == "planner_invalid_output"
    assert blocked.open_checkpoint.details == {"repair_attempted": False}
    assert planner.calls == [None]
    assert blocked.usage.planner_calls == 6
    assert agent_fixture.repo.count_planner_call_reservations(run_id) == 1


@pytest.mark.asyncio
async def test_invalid_returned_decision_uses_same_single_repair_path(
    agent_fixture: AgentFixture,
):
    planner = InvalidThenValidPlanner()
    agent_fixture.runner.planner = planner
    run_id = agent_fixture.create_run(planner=planner.name)

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "final_review"
    assert planner.calls == 2
    assert run.usage.planner_calls == 2
    assert agent_fixture.repo.count_planner_call_reservations(run_id) == 2
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 0


@pytest.mark.asyncio
async def test_no_progress_limit_becomes_checkpoint(agent_fixture: AgentFixture):
    agent_fixture.runner.planner = RepeatingInspectPlanner()
    run_id = agent_fixture.create_run(
        planner="repeating-inspect",
        max_no_progress=2,
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "no_progress"
    assert run.usage.consecutive_no_progress == 2


@pytest.mark.asyncio
async def test_repeated_identical_evidence_is_not_counted_as_progress(
    agent_fixture: AgentFixture,
):
    agent_fixture.runner.planner = RepeatingDiagnosticsPlanner()
    run_id = agent_fixture.create_run(
        planner="repeating-diagnostics",
        max_no_progress=2,
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "no_progress"
    assert run.usage.consecutive_no_progress == 2


@pytest.mark.asyncio
async def test_planner_budget_exhaustion_becomes_checkpoint_without_extra_call(
    agent_fixture: AgentFixture,
):
    planner = RepeatingInspectPlanner()
    agent_fixture.runner.planner = planner
    run_id = agent_fixture.create_run(
        planner="repeating-inspect",
        max_planner_calls=1,
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "budget_exhausted"
    assert run.usage.planner_calls == 1


@pytest.mark.asyncio
async def test_pause_stops_at_safe_boundary_and_resume_returns_to_planning(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()

    paused = agent_fixture.runner.request_pause(run_id)
    assert paused.pause_requested is True
    paused = await agent_fixture.runner.run_until_blocked(run_id)
    assert paused.status == "paused"
    assert agent_fixture.provider.calls == []

    resumed = await agent_fixture.runner.resume(run_id)
    assert resumed.status == "planning"
    assert resumed.pause_requested is False


@pytest.mark.asyncio
async def test_cancel_prevents_new_provider_calls(agent_fixture: AgentFixture):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.request_cancel(run_id)

    run = await agent_fixture.runner.run_until_blocked(run_id)

    assert run.status == "cancelled"
    assert agent_fixture.provider.calls == []
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 0


@pytest.mark.asyncio
async def test_durable_gate_is_atomic_under_concurrency_and_counts_reservations(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run(max_provider_calls=3)
    owner = "gate-worker"
    now = datetime.now(UTC)
    assert agent_fixture.repo.acquire_lease(run_id, owner, now, 30)
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    run = agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="gate-step",
            event_type="plan.proposed",
            summary="Plan proposed.",
            payload={
                "decision": {
                    "schema_version": "1",
                    "action": "call_tool",
                    "tool_name": "rewrite.generate_candidates",
                    "arguments": {"segment_ids": [1], "candidate_count": 1},
                    "reason_summary": "Bounded.",
                    "expected_observation": "Bounded.",
                }
            },
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )
    run = agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="gate-step",
            event_type="policy.approved",
            summary="Policy approved.",
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )
    gate = DurableProviderCallGate(
        repository=agent_fixture.repo,
        run_id=run_id,
        owner=owner,
        step_id="gate-step",
    )

    outcomes = await asyncio.gather(
        *(gate() for _ in range(12)), return_exceptions=True
    )

    assert sum(item is None for item in outcomes) == 3
    assert sum(isinstance(item, ProviderCallBudgetExhausted) for item in outcomes) == 9
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 3


@pytest.mark.asyncio
async def test_durable_gate_rechecks_cancel_before_each_new_reservation(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run(max_provider_calls=3)
    owner = "cancel-gate-worker"
    now = datetime.now(UTC)
    assert agent_fixture.repo.acquire_lease(run_id, owner, now, 30)
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    run = agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="cancel-step",
            event_type="plan.proposed",
            summary="Plan.",
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )
    agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="cancel-step",
            event_type="policy.approved",
            summary="Approved.",
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )
    gate = DurableProviderCallGate(
        repository=agent_fixture.repo,
        run_id=run_id,
        owner=owner,
        step_id="cancel-step",
    )
    await gate()
    agent_fixture.runner.request_cancel(run_id)

    with pytest.raises(ProviderCallCancelled):
        await gate()

    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 1


@pytest.mark.asyncio
async def test_durable_gate_rejects_wrong_step_owner_and_expired_lease(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run(max_provider_calls=3)
    owner = "fenced-worker"
    now = datetime.now(UTC)
    assert agent_fixture.repo.acquire_lease(run_id, owner, now, 30)
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    run = agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="right-step",
            event_type="plan.proposed",
            summary="Plan.",
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )
    agent_fixture.repo.append_event_guarded(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="right-step",
            event_type="policy.approved",
            summary="Approved.",
            created_at=now,
        ),
        run.version,
        owner,
        now,
    )

    for gate in (
        DurableProviderCallGate(
            repository=agent_fixture.repo,
            run_id=run_id,
            owner=owner,
            step_id="wrong-step",
        ),
        DurableProviderCallGate(
            repository=agent_fixture.repo,
            run_id=run_id,
            owner="wrong-owner",
            step_id="right-step",
        ),
    ):
        with pytest.raises(Exception) as caught:
            await gate()
        assert type(caught.value).__name__ == "ProviderCallRejected"

    expired = DurableProviderCallGate(
        repository=agent_fixture.repo,
        run_id=run_id,
        owner=owner,
        step_id="right-step",
        clock=lambda: now.replace(year=now.year + 1),
    )
    with pytest.raises(Exception) as caught:
        await expired()
    assert type(caught.value).__name__ == "ProviderCallRejected"
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 0


@pytest.mark.asyncio
async def test_pause_between_candidate_calls_blocks_the_next_call_and_pauses(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run(candidate_count=2, max_provider_calls=2)

    async def pausing_executor(**kwargs: Any) -> RewriteResult:
        await kwargs["before_provider_call"]()
        result = await kwargs["provider"].rewrite(
            kwargs["segment"].text,
            kwargs["language"],
            kwargs["strength"],
            {"candidate_count": 2},
        )
        agent_fixture.runner.request_pause(run_id)
        await kwargs["before_provider_call"]()
        return result

    agent_fixture.runner.segment_executor = pausing_executor

    paused = await agent_fixture.runner.run_until_blocked(run_id)

    assert paused.status == "paused"
    assert len(agent_fixture.provider.calls) == 1
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 1
    assert paused.usage.provider_calls == 1


@pytest.mark.asyncio
async def test_periodic_heartbeat_prevents_takeover_during_long_provider_call(
    tmp_path: Path,
):
    now_box = [datetime.now(UTC)]
    repo = AgentRepository(tmp_path / "lease.sqlite3", clock=lambda: now_box[0])
    repo.initialize()
    artifacts = AgentArtifactStore(tmp_path / "lease-artifacts")
    provider = RecordingProvider()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocked_executor(**kwargs: Any) -> RewriteResult:
        await kwargs["before_provider_call"]()
        entered.set()
        await release.wait()
        result = await kwargs["provider"].rewrite(
            kwargs["segment"].text,
            kwargs["language"],
            kwargs["strength"],
            {"candidate_count": 1},
        )
        kwargs["segment"].quality_report = QualityReport(
            action="pass",
            evidence_level="provider_review",
            meaning_check_status="passed",
            integrity_status="passed",
        )
        return result

    runner = AgentRunner(
        repository=repo,
        artifact_store=artifacts,
        planner=DeterministicPlanner(),
        policy=AgentPolicy(),
        registry=build_tool_registry(),
        provider=provider,
        segment_executor=blocked_executor,
        rewrite_concurrency=1,
        clock=lambda: now_box[0],
        lease_heartbeat_interval_seconds=0.01,
    )
    fixture = AgentFixture(repo, artifacts, provider, runner, tmp_path)
    run_id = fixture.create_run()
    task = asyncio.create_task(runner.run_until_blocked(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)

    anchor = fixture.repo.get_run(run_id).created_at
    for seconds in (10, 20, 31):
        now_box[0] = anchor + timedelta(seconds=seconds)
        await asyncio.sleep(0.025)

    assert not repo.acquire_lease(run_id, "takeover-worker", now_box[0], 30)
    release.set()
    blocked = await asyncio.wait_for(task, timeout=2)

    assert blocked.status == "awaiting_human"
    assert len(provider.calls) == 1
    assert repo.count_provider_call_reservations(run_id) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mutating", [False, True])
async def test_background_heartbeat_prevents_takeover_during_blocking_artifact_save(
    agent_fixture: AgentFixture, mutating: bool
):
    now_box = [datetime.now(UTC)]
    agent_fixture.repo._clock = lambda: now_box[0]
    agent_fixture.runner._clock = lambda: now_box[0]
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    agent_fixture.runner.planner = (
        RewriteThenFinishPlanner() if mutating else RepeatingInspectPlanner()
    )
    run_id = agent_fixture.create_run(
        planner=("rewrite-then-finish" if mutating else "repeating-inspect")
    )
    store = BlockingSaveArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store
    takeover: list[bool] = []

    def contend() -> None:
        assert store.entered.wait(timeout=2)
        anchor = agent_fixture.repo.get_run(run_id).created_at
        for seconds in (10, 20, 31):
            now_box[0] = anchor + timedelta(seconds=seconds)
            time.sleep(0.04)
        takeover.append(
            agent_fixture.repo.acquire_lease(
                run_id, "artifact-takeover", now_box[0], 30
            )
        )
        store.release.set()

    contender = threading.Thread(target=contend)
    contender.start()
    returned = await agent_fixture.runner.advance_once(run_id)
    contender.join(timeout=2)

    assert takeover == [False]
    assert returned.status == "planning"
    assert any(
        event.event_type == "tool.completed"
        for event in agent_fixture.repo.list_events(run_id)
    )
    if mutating:
        assert returned.usage.provider_calls == 1


@pytest.mark.asyncio
async def test_background_heartbeat_covers_blocking_final_artifact_restore(
    agent_fixture: AgentFixture,
):
    now_box = [datetime.now(UTC)]
    agent_fixture.repo._clock = lambda: now_box[0]
    agent_fixture.runner._clock = lambda: now_box[0]
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    store = BlockingLoadArtifactStore(agent_fixture.artifacts)

    class ClearThenFinishPlanner:
        name = "clear-then-finish"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            clear_store()
            store.block_enabled = True
            return PlannerDecision(
                action="finish",
                reason_summary="Restore before final review.",
                expected_observation="A bounded checkpoint.",
            )

    agent_fixture.runner.planner = ClearThenFinishPlanner()
    run_id = agent_fixture.create_run(planner="clear-then-finish")
    agent_fixture.runner.artifact_store = store
    takeover: list[bool] = []

    def contend() -> None:
        assert store.entered.wait(timeout=2)
        anchor = agent_fixture.repo.get_run(run_id).created_at
        for seconds in (10, 20, 31):
            now_box[0] = anchor + timedelta(seconds=seconds)
            time.sleep(0.04)
        takeover.append(
            agent_fixture.repo.acquire_lease(
                run_id, "restore-takeover", now_box[0], 30
            )
        )
        store.release.set()

    contender = threading.Thread(target=contend)
    contender.start()
    returned = await agent_fixture.runner.advance_once(run_id)
    contender.join(timeout=2)

    assert takeover == [False]
    assert returned.status == "awaiting_human"
    assert returned.open_checkpoint is not None
    assert returned.open_checkpoint.kind == "final_review"


@pytest.mark.asyncio
async def test_heartbeat_loss_during_blocking_artifact_save_fences_old_outcome(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    agent_fixture.runner.planner = RewriteThenFinishPlanner()
    run_id = agent_fixture.create_run(planner="rewrite-then-finish")
    store = BlockingSaveArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store
    original_heartbeat = agent_fixture.repo.heartbeat

    def lose_during_save(*args: Any, **kwargs: Any) -> bool:
        if store.entered.is_set():
            return False
        return original_heartbeat(*args, **kwargs)

    monkeypatch.setattr(
        agent_fixture.repo, "heartbeat", lose_during_save
    )

    def release_save() -> None:
        assert store.entered.wait(timeout=2)
        time.sleep(0.05)
        store.release.set()

    releaser = threading.Thread(target=release_save)
    releaser.start()
    with pytest.raises(Exception) as caught:
        await agent_fixture.runner.advance_once(run_id)
    releaser.join(timeout=2)

    assert type(caught.value).__name__ == "LeaseLost"
    assert not any(
        event.event_type in {"tool.completed", "tool.failed"}
        for event in agent_fixture.repo.list_events(run_id)
    )
    monkeypatch.setattr(agent_fixture.repo, "heartbeat", original_heartbeat)

    recovered = await agent_fixture.runner.advance_once(run_id)

    assert recovered.status == "awaiting_human"
    assert recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_side_effect"
    assert recovered.usage.provider_calls == 1


@pytest.mark.asyncio
async def test_lost_lease_old_writer_cannot_promote_over_new_owner_artifact(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    now_box = [datetime.now(UTC)]
    agent_fixture.repo._clock = lambda: now_box[0]
    agent_fixture.runner._clock = lambda: now_box[0]
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    agent_fixture.runner.planner = RewriteThenFinishPlanner()
    run_id = agent_fixture.create_run(planner="rewrite-then-finish")
    store = LeaseRaceArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store
    original_heartbeat = agent_fixture.repo.heartbeat
    heartbeat_lost = threading.Event()

    def observe_lost_heartbeat(*args: Any, **kwargs: Any) -> bool:
        held = original_heartbeat(*args, **kwargs)
        if store.entered.is_set() and not held:
            heartbeat_lost.set()
        return held

    monkeypatch.setattr(
        agent_fixture.repo, "heartbeat", observe_lost_heartbeat
    )
    takeover: list[bool] = []
    new_owner_document, _ = agent_fixture.artifacts.load("doc-1")
    new_owner_document.segments[0].rewritten = "new-owner-canonical"
    new_owner_document.segments[0].status = "done"
    new_owner_source = b"PK\x03\x04new-owner-source"

    def take_over_and_publish() -> None:
        assert store.entered.wait(timeout=2)
        anchor = agent_fixture.repo.get_run(run_id).created_at
        now_box[0] = anchor + timedelta(seconds=31)
        assert heartbeat_lost.wait(timeout=2)
        takeover.append(
            agent_fixture.repo.acquire_lease(
                run_id, "new-artifact-owner", now_box[0], 30
            )
        )
        agent_fixture.artifacts.save(new_owner_document, new_owner_source)
        store.release.set()

    controller = threading.Thread(target=take_over_and_publish)
    controller.start()
    outcome = await asyncio.gather(
        agent_fixture.runner.advance_once(run_id), return_exceptions=True
    )
    controller.join(timeout=2)

    assert takeover == [True]
    assert type(outcome[0]).__name__ == "LeaseLost"
    canonical, canonical_source = agent_fixture.artifacts.load("doc-1")
    assert canonical == new_owner_document
    assert canonical_source == new_owner_source
    assert not any(
        event.event_type in {"tool.completed", "tool.failed"}
        for event in agent_fixture.repo.list_events(run_id)
    )


@pytest.mark.asyncio
async def test_outer_cancel_waits_for_blocking_artifact_save_while_lease_stays_live(
    agent_fixture: AgentFixture,
):
    now_box = [datetime.now(UTC)]
    agent_fixture.repo._clock = lambda: now_box[0]
    agent_fixture.runner._clock = lambda: now_box[0]
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    agent_fixture.runner.planner = RepeatingInspectPlanner()
    run_id = agent_fixture.create_run(planner="repeating-inspect")
    store = BlockingSaveArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    takeover: list[bool] = []

    def cancel_and_contend() -> None:
        assert store.entered.wait(timeout=2)
        loop.call_soon_threadsafe(task.cancel)
        anchor = agent_fixture.repo.get_run(run_id).created_at
        for seconds in (10, 20, 31):
            now_box[0] = anchor + timedelta(seconds=seconds)
            time.sleep(0.04)
        takeover.append(
            agent_fixture.repo.acquire_lease(
                run_id, "cancel-takeover", now_box[0], 30
            )
        )
        store.release.set()

    controller = threading.Thread(target=cancel_and_contend)
    controller.start()
    with pytest.raises(asyncio.CancelledError):
        await task
    controller.join(timeout=2)

    assert takeover == [False]
    assert not any(
        event.event_type in {"tool.completed", "tool.failed"}
        for event in agent_fixture.repo.list_events(run_id)
    )
    first, first_source = agent_fixture.artifacts.load("doc-1")
    await asyncio.sleep(0.05)
    second, second_source = agent_fixture.artifacts.load("doc-1")
    assert first == second
    assert first_source == second_source

    recovered = await agent_fixture.runner.advance_once(run_id)
    assert recovered.status == "awaiting_human"
    assert recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_side_effect"


@pytest.mark.asyncio
async def test_repeated_cancel_drains_sync_artifact_write_before_releasing_lease(
    agent_fixture: AgentFixture,
):
    now_box = [datetime.now(UTC)]
    agent_fixture.repo._clock = lambda: now_box[0]
    agent_fixture.runner._clock = lambda: now_box[0]
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    agent_fixture.runner.planner = RepeatingInspectPlanner()
    run_id = agent_fixture.create_run(planner="repeating-inspect")
    store = BlockingSaveArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    takeover: list[bool] = []
    completed_before_release: list[bool] = []
    before_threads = {
        thread.ident
        for thread in threading.enumerate()
        if thread.name.startswith("agent-heartbeat-")
    }

    def cancel_repeatedly_and_contend() -> None:
        assert store.entered.wait(timeout=2)
        anchor = agent_fixture.repo.get_run(run_id).created_at
        for seconds in (10, 20, 31):
            loop.call_soon_threadsafe(task.cancel)
            now_box[0] = anchor + timedelta(seconds=seconds)
            time.sleep(0.04)
        completed_before_release.append(task.done())
        takeover.append(
            agent_fixture.repo.acquire_lease(
                run_id, "multi-cancel-takeover", now_box[0], 30
            )
        )
        store.release.set()

    controller = threading.Thread(target=cancel_repeatedly_and_contend)
    controller.start()
    with pytest.raises(asyncio.CancelledError):
        await task
    controller.join(timeout=2)
    await asyncio.sleep(0.05)

    assert completed_before_release == [False]
    assert takeover == [False]
    after_threads = {
        thread.ident
        for thread in threading.enumerate()
        if thread.name.startswith("agent-heartbeat-")
    }
    assert after_threads <= before_threads


@pytest.mark.asyncio
@pytest.mark.parametrize("repair_call", [False, True])
async def test_periodic_heartbeat_prevents_takeover_during_long_planner_call(
    tmp_path: Path, repair_call: bool
):
    now_box = [datetime.now(UTC)]
    repo = AgentRepository(tmp_path / "planner-lease.sqlite3", clock=lambda: now_box[0])
    repo.initialize()
    artifacts = AgentArtifactStore(tmp_path / "planner-lease-artifacts")
    provider = RecordingProvider()
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingPlanner:
        name = "blocking-repair-planner" if repair_call else "blocking-planner"

        def __init__(self) -> None:
            self.calls = 0

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            self.calls += 1
            if repair_call and self.calls == 1:
                raise PlannerOutputError("invalid structured output")
            entered.set()
            await release.wait()
            return PlannerDecision(
                action="finish",
                reason_summary="Bounded planning is complete.",
                expected_observation="A final review checkpoint.",
            )

    planner = BlockingPlanner()
    runner = AgentRunner(
        repository=repo,
        artifact_store=artifacts,
        planner=planner,
        policy=AgentPolicy(),
        registry=build_tool_registry(),
        provider=provider,
        segment_executor=passing_executor,
        rewrite_concurrency=1,
        clock=lambda: now_box[0],
        lease_heartbeat_interval_seconds=0.01,
    )
    fixture = AgentFixture(repo, artifacts, provider, runner, tmp_path)
    run_id = fixture.create_run(planner=planner.name)
    task = asyncio.create_task(runner.advance_once(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)

    anchor = repo.get_run(run_id).created_at
    for seconds in (10, 20, 31):
        now_box[0] = anchor + timedelta(seconds=seconds)
        await asyncio.sleep(0.025)
    takeover = repo.acquire_lease(run_id, "planner-takeover", now_box[0], 30)
    release.set()
    outcome = await asyncio.gather(task, return_exceptions=True)

    assert takeover is False
    assert not isinstance(outcome[0], BaseException)
    blocked = repo.get_run(run_id)
    assert blocked is not None and blocked.open_checkpoint is not None
    assert blocked.open_checkpoint.kind == "final_review"
    assert blocked.usage.planner_calls == (2 if repair_call else 1)


@pytest.mark.asyncio
async def test_lost_planner_lease_cancels_and_awaits_planner(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    class BlockingPlanner:
        name = "lease-lost-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
            raise AssertionError("unreachable")

    agent_fixture.runner.planner = BlockingPlanner()
    agent_fixture.runner._lease_heartbeat_interval = 0.01
    run_id = agent_fixture.create_run(
        planner="lease-lost-planner", max_planner_calls=1
    )
    original_heartbeat = agent_fixture.repo.heartbeat

    def lose_after_planner_enters(*args: Any, **kwargs: Any) -> bool:
        if entered.is_set():
            return False
        return original_heartbeat(*args, **kwargs)

    monkeypatch.setattr(agent_fixture.repo, "heartbeat", lose_after_planner_enters)

    with pytest.raises(Exception) as caught:
        await asyncio.wait_for(agent_fixture.runner.advance_once(run_id), timeout=1)

    assert type(caught.value).__name__ == "LeaseLost"
    await asyncio.wait_for(cancelled.wait(), timeout=1)
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    assert run.usage.planner_calls == 0
    assert agent_fixture.repo.count_planner_call_reservations(run_id) == 1
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 1
    assert not any(
        event.event_type == "plan.proposed"
        for event in agent_fixture.repo.list_events(run_id)
    )

    monkeypatch.setattr(agent_fixture.repo, "heartbeat", original_heartbeat)
    recovered = await agent_fixture.runner.advance_once(run_id)

    assert recovered.status == "awaiting_human"
    assert recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_planner_call"
    assert recovered.usage.planner_calls == 1
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 0


@pytest.mark.asyncio
async def test_cancelled_runner_recovers_pending_planner_attempt_without_replay(
    agent_fixture: AgentFixture,
):
    entered = asyncio.Event()
    planner_cancelled = asyncio.Event()
    calls = 0

    class BlockingPlanner:
        name = "cancelled-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            nonlocal calls
            calls += 1
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                planner_cancelled.set()
            raise AssertionError("unreachable")

    agent_fixture.runner.planner = BlockingPlanner()
    run_id = agent_fixture.create_run(
        planner="cancelled-planner", max_planner_calls=1
    )
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 1

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(planner_cancelled.wait(), timeout=1)

    recovered = await agent_fixture.runner.advance_once(run_id)

    assert calls == 1
    assert recovered.status == "awaiting_human"
    assert recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_planner_call"
    assert recovered.usage.planner_calls == 1
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("control", "expected_status"),
    [("cancel", "cancelled"), ("pause", "paused")],
)
async def test_pending_planner_attempt_reconciles_directly_to_control_boundary(
    agent_fixture: AgentFixture, control: str, expected_status: str
):
    entered = asyncio.Event()
    calls = 0

    class BlockingPlanner:
        name = "controlled-pending-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            nonlocal calls
            calls += 1
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    agent_fixture.runner.planner = BlockingPlanner()
    run_id = agent_fixture.create_run(
        planner="controlled-pending-planner", max_planner_calls=1
    )
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    if control == "cancel":
        agent_fixture.runner.request_cancel(run_id)
    else:
        agent_fixture.runner.request_pause(run_id)

    controlled = await agent_fixture.runner.advance_once(run_id)

    assert calls == 1
    assert controlled.status == expected_status
    assert controlled.open_checkpoint is None
    assert controlled.usage.planner_calls == 1
    assert agent_fixture.repo.count_planner_call_reservations(
        run_id, pending_only=True
    ) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("max_planner_calls", "expected_kind", "expected_usage"),
    [(2, "final_review", 2), (1, "budget_exhausted", 1)],
)
async def test_paused_pending_planner_resumes_with_a_fresh_step_identity(
    agent_fixture: AgentFixture,
    max_planner_calls: int,
    expected_kind: str,
    expected_usage: int,
):
    entered = asyncio.Event()

    class BlockingPlanner:
        name = "pause-then-resume-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    class FinishPlanner:
        name = "pause-then-resume-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            return PlannerDecision(
                action="finish",
                reason_summary="Resume with a fresh bounded step.",
                expected_observation="Final review.",
            )

    agent_fixture.runner.planner = BlockingPlanner()
    run_id = agent_fixture.create_run(
        planner="pause-then-resume-planner",
        max_planner_calls=max_planner_calls,
    )
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    agent_fixture.runner.request_pause(run_id)
    paused = await agent_fixture.runner.advance_once(run_id)
    assert paused.status == "paused"

    await agent_fixture.runner.resume(run_id)
    agent_fixture.runner.planner = FinishPlanner()
    resumed = await agent_fixture.runner.advance_once(run_id)

    assert resumed.status == "awaiting_human"
    assert resumed.open_checkpoint is not None
    assert resumed.open_checkpoint.kind == expected_kind
    assert resumed.usage.planner_calls == expected_usage
    assert (
        agent_fixture.repo.count_planner_call_reservations(run_id)
        == expected_usage
    )
    planner_steps = {
        event.step_id
        for event in agent_fixture.repo.list_events(run_id)
        if event.event_type in {"run.paused", "plan.proposed"}
        and event.payload.get("planner_calls")
    }
    assert planner_steps == {
        f"step-{ordinal}" for ordinal in range(1, expected_usage + 1)
    }


@pytest.mark.asyncio
async def test_interrupted_planner_checkpoint_can_continue_on_a_fresh_step(
    agent_fixture: AgentFixture,
):
    entered = asyncio.Event()

    class BlockingPlanner:
        name = "checkpoint-then-continue-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    class FinishPlanner:
        name = "checkpoint-then-continue-planner"

        async def propose(self, context: PlannerContext) -> PlannerDecision:
            return PlannerDecision(
                action="finish",
                reason_summary="Continue after explicit human review.",
                expected_observation="Final review.",
            )

    agent_fixture.runner.planner = BlockingPlanner()
    run_id = agent_fixture.create_run(
        planner="checkpoint-then-continue-planner", max_planner_calls=2
    )
    task = asyncio.create_task(agent_fixture.runner.advance_once(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    checkpointed = await agent_fixture.runner.advance_once(run_id)
    assert checkpointed.open_checkpoint is not None
    assert checkpointed.open_checkpoint.kind == "interrupted_planner_call"

    agent_fixture.runner.resolve_checkpoint(
        run_id,
        checkpointed.open_checkpoint.checkpoint_id,
        "continue_without_failed_segments",
    )
    agent_fixture.runner.planner = FinishPlanner()
    continued = await agent_fixture.runner.advance_once(run_id)

    assert continued.status == "awaiting_human"
    assert continued.open_checkpoint is not None
    assert continued.open_checkpoint.kind == "final_review"
    assert continued.usage.planner_calls == 2
    assert agent_fixture.repo.count_planner_call_reservations(run_id) == 2


@pytest.mark.asyncio
async def test_control_race_reloads_before_tool_outcome_and_commits_reservation(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    run_id = agent_fixture.create_run()
    original = agent_fixture.repo.append_tool_outcome_guarded
    raced = False

    def append_with_cancel_race(*args: Any, **kwargs: Any):
        nonlocal raced
        if not raced and agent_fixture.repo.count_provider_call_reservations(
            run_id, pending_only=True
        ):
            raced = True
            agent_fixture.runner.request_cancel(run_id)
        return original(*args, **kwargs)

    monkeypatch.setattr(
        agent_fixture.repo, "append_tool_outcome_guarded", append_with_cancel_race
    )

    cancelled = await agent_fixture.runner.run_until_blocked(run_id)

    assert raced is True
    assert cancelled.status == "cancelled"
    assert cancelled.usage.provider_calls == 1
    assert agent_fixture.repo.count_provider_call_reservations(
        run_id, pending_only=True
    ) == 0
    types = [event.event_type for event in agent_fixture.repo.list_events(run_id)]
    assert "tool.completed" in types
    assert types.index("tool.completed") < types.index("run.cancelled")


@pytest.mark.asyncio
async def test_inflight_started_side_effect_requests_human_instead_of_replay(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    decision = PlannerDecision(
        action="call_tool",
        tool_name="document.inspect",
        arguments={},
        reason_summary="Inspect.",
        expected_observation="Facts.",
    )
    run = agent_fixture.repo.append_event(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="crashed-step",
            event_type="plan.proposed",
            summary="Plan proposed.",
            payload={"decision": decision.model_dump(mode="json")},
        ),
        run.version,
    )
    run = agent_fixture.repo.append_event(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="crashed-step",
            event_type="policy.approved",
            summary="Approved.",
        ),
        run.version,
    )
    agent_fixture.repo.append_event(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="crashed-step",
            event_type="tool.started",
            summary="Tool started.",
            payload={"tool_name": "document.inspect"},
            idempotency_key="tool-crashed-step",
        ),
        run.version,
    )
    owner = "crashed-worker"
    now = datetime.now(UTC)
    assert agent_fixture.repo.acquire_lease(run_id, owner, now, 30)
    await DurableProviderCallGate(
        repository=agent_fixture.repo,
        run_id=run_id,
        owner=owner,
        step_id="crashed-step",
    )()
    agent_fixture.repo.release_lease(run_id, owner)

    await agent_fixture.runner.run_until_blocked(run_id)

    recovered = agent_fixture.repo.get_run(run_id)
    assert recovered is not None and recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_side_effect"
    assert agent_fixture.provider.calls == []
    assert [event.event_type for event in agent_fixture.repo.list_events(run_id)].count(
        "tool.started"
    ) == 1
    assert recovered.usage.provider_calls == 1
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 1


@pytest.mark.asyncio
async def test_inflight_recovery_fails_without_synthetic_outcome_when_artifact_missing(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    decision = PlannerDecision(
        action="call_tool",
        tool_name="document.inspect",
        arguments={},
        reason_summary="Inspect.",
        expected_observation="Facts.",
    )
    for event_type, payload, key in (
        (
            "plan.proposed",
            {"decision": decision.model_dump(mode="json")},
            None,
        ),
        ("policy.approved", {}, None),
        ("tool.started", {"tool_name": "document.inspect"}, "missing-artifact-key"),
    ):
        run = agent_fixture.repo.append_event(
            AgentEvent(
                run_id=run_id,
                sequence=run.last_sequence + 1,
                step_id="missing-artifact-step",
                event_type=event_type,
                summary=event_type,
                payload=payload,
                idempotency_key=key,
            ),
            run.version,
        )
    clear_store()
    assert agent_fixture.artifacts.delete("doc-1") is True

    failed = await agent_fixture.runner.advance_once(run_id)

    assert failed.status == "failed"
    assert failed.terminal_reason == "artifact_or_document_unavailable"
    events = agent_fixture.repo.list_events(run_id)
    assert events[-1].event_type == "run.failed"
    assert not any(
        event.step_id == "missing-artifact-step"
        and event.event_type in {"tool.completed", "tool.failed"}
        for event in events
    )


@pytest.mark.asyncio
async def test_paused_recovery_preserves_unknown_side_effect_checkpoint(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    for event_type in ("plan.proposed", "policy.approved", "tool.started"):
        payload = (
            {
                "decision": PlannerDecision(
                    action="call_tool",
                    tool_name="rewrite.generate_candidates",
                    arguments={"segment_ids": [1], "candidate_count": 1},
                    reason_summary="Generate.",
                    expected_observation="Evidence.",
                ).model_dump(mode="json")
            }
            if event_type == "plan.proposed"
            else (
                {"tool_name": "rewrite.generate_candidates"}
                if event_type == "tool.started"
                else {}
            )
        )
        run = agent_fixture.repo.append_event(
            AgentEvent(
                run_id=run_id,
                sequence=run.last_sequence + 1,
                step_id="paused-crash-step",
                event_type=event_type,
                summary=event_type,
                payload=payload,
                idempotency_key=(
                    "paused-crash-key" if event_type == "tool.started" else None
                ),
            ),
            run.version,
        )
    owner = "paused-crash-worker"
    now = datetime.now(UTC)
    assert agent_fixture.repo.acquire_lease(run_id, owner, now, 30)
    await DurableProviderCallGate(
        repository=agent_fixture.repo,
        run_id=run_id,
        owner=owner,
        step_id="paused-crash-step",
    )()
    agent_fixture.repo.release_lease(run_id, owner)
    agent_fixture.runner.request_pause(run_id)

    paused = await agent_fixture.runner.run_until_blocked(run_id)

    assert paused.status == "paused"
    assert paused.open_checkpoint is not None
    assert paused.open_checkpoint.kind == "interrupted_side_effect"
    assert paused.usage.provider_calls == 1
    assert agent_fixture.repo.count_provider_call_reservations(
        run_id, pending_only=True
    ) == 0
    resumed = await agent_fixture.runner.resume(run_id)
    assert resumed.status == "awaiting_human"


@pytest.mark.asyncio
async def test_cancelling_runner_cancels_tool_and_recovers_without_replay(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    entered = asyncio.Event()
    tool_cancelled = asyncio.Event()

    async def blocked_executor(**kwargs: Any) -> RewriteResult:
        await kwargs["before_provider_call"]()
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            tool_cancelled.set()
        raise AssertionError("unreachable")

    agent_fixture.runner.segment_executor = blocked_executor
    task = asyncio.create_task(agent_fixture.runner.run_until_blocked(run_id))
    await asyncio.wait_for(entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(tool_cancelled.wait(), timeout=1)
    reservations = agent_fixture.repo.count_provider_call_reservations(run_id)
    stored_document, _ = agent_fixture.artifacts.load("doc-1")
    live_document = get_document("doc-1")

    assert reservations == 1
    assert agent_fixture.provider.calls == []
    assert stored_document.segments[0].status == "pending"
    assert live_document is not None
    assert live_document.segments[0].status == "pending"

    recovered = await agent_fixture.runner.run_until_blocked(run_id)
    assert recovered.open_checkpoint is not None
    assert recovered.open_checkpoint.kind == "interrupted_side_effect"
    assert recovered.usage.provider_calls == 1
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == reservations


@pytest.mark.asyncio
async def test_artifact_persistence_failure_is_fatal(agent_fixture: AgentFixture):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.artifact_store = FailingSaveArtifactStore(
        agent_fixture.artifacts
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.status == "failed"
    assert run.terminal_reason == "artifact_persistence_failed"
    assert "private storage detail" not in str(
        [event.model_dump(mode="json") for event in agent_fixture.repo.list_events(run_id)]
    )


@pytest.mark.asyncio
async def test_runner_accepts_tool_owned_artifact_proof_without_second_save(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.planner = RewriteThenFinishPlanner()
    store = FailSecondSaveArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store

    blocked = await agent_fixture.runner.run_until_blocked(run_id)

    assert blocked.status == "awaiting_human"
    assert blocked.open_checkpoint is not None
    assert blocked.open_checkpoint.kind == "final_review"
    assert store.save_calls == 1
    stored, source = agent_fixture.artifacts.load("doc-1")
    assert stored.segments[0].status == "done"
    assert stored.segments[0].rewritten
    assert source == b"PK\x03\x04private-source-bytes"
    assert any(
        event.event_type == "tool.completed"
        for event in agent_fixture.repo.list_events(run_id)
    )


@pytest.mark.asyncio
async def test_runner_freezes_source_package_from_canonical_artifact(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.planner = RewriteThenFinishPlanner()
    document = get_document("doc-1")
    assert document is not None
    save_document(document, b"tampered-volatile-source")

    blocked = await agent_fixture.runner.run_until_blocked(run_id)

    assert blocked.status == "awaiting_human"
    stored, source = agent_fixture.artifacts.load("doc-1")
    assert stored.segments[0].status == "done"
    assert source == b"PK\x03\x04private-source-bytes"


@pytest.mark.asyncio
async def test_unverifiable_artifact_failure_does_not_record_false_tool_outcome(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.planner = RewriteThenFinishPlanner()
    store = PersistThenBecomeUnreadableArtifactStore(agent_fixture.artifacts)
    agent_fixture.runner.artifact_store = store

    failed = await agent_fixture.runner.run_until_blocked(run_id)

    assert failed.status == "failed"
    assert failed.terminal_reason == "artifact_persistence_failed"
    events = agent_fixture.repo.list_events(run_id)
    assert not any(
        event.event_type in {"tool.completed", "tool.failed"} for event in events
    )
    assert events[-1].event_type == "run.failed"
    # No false tool outcome is written, but the fatal event atomically
    # reconciles the real attempt into replayable usage.
    assert failed.usage.provider_calls == 1
    assert events[-1].payload["provider_calls"] == 1
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 1
    assert agent_fixture.repo.count_provider_call_reservations(
        run_id, pending_only=True
    ) == 0


@pytest.mark.asyncio
async def test_read_tool_artifact_persistence_failure_is_fatal(
    agent_fixture: AgentFixture,
):
    """Every tool result crosses the durable artifact boundary, not just rewrites."""

    run_id = agent_fixture.create_run()
    agent_fixture.runner.planner = RepeatingInspectPlanner()
    agent_fixture.runner.artifact_store = FailingSaveArtifactStore(
        agent_fixture.artifacts
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.status == "failed"
    assert run.terminal_reason == "artifact_persistence_failed"
    events = agent_fixture.repo.list_events(run_id)
    assert [event.event_type for event in events][-2:] == [
        "tool.failed",
        "run.failed",
    ]
    assert events[-2].payload["error"]["code"] == "artifact_persistence_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault_point",
    ["append_event_guarded", "heartbeat", "append_tool_outcome_guarded"],
)
async def test_one_time_repository_failure_appends_stable_run_failed(
    agent_fixture: AgentFixture,
    monkeypatch: pytest.MonkeyPatch,
    fault_point: str,
):
    run_id = agent_fixture.create_run()

    original = getattr(agent_fixture.repo, fault_point)
    failed = False

    def fail_once(*args: Any, **kwargs: Any):
        nonlocal failed
        should_fail = fault_point != "append_tool_outcome_guarded" or (
            agent_fixture.repo.count_provider_call_reservations(
                run_id, pending_only=True
            )
            > 0
        )
        if not failed and should_fail:
            failed = True
            raise RepositoryError("private sqlite path and query detail")
        return original(*args, **kwargs)

    monkeypatch.setattr(agent_fixture.repo, fault_point, fail_once)

    if fault_point == "append_tool_outcome_guarded":
        await agent_fixture.runner.run_until_blocked(run_id)
    else:
        await agent_fixture.runner.advance_once(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert failed is True
    assert run is not None and run.status == "failed"
    assert run.terminal_reason == "repository_persistence_failed"
    if fault_point == "append_tool_outcome_guarded":
        assert run.usage.provider_calls == 1
        assert agent_fixture.repo.count_provider_call_reservations(
            run_id, pending_only=True
        ) == 0
        outcome = next(
            event
            for event in agent_fixture.repo.list_events(run_id)
            if event.event_type in {"tool.completed", "tool.failed"}
            and event.payload.get("provider_calls") == 1
        )
        assert outcome.event_type == "tool.completed"
        assert outcome.payload["mutations"] == [
            {"entity": "segment", "id": 1, "status": "done"}
        ]
    raw = str(
        [event.model_dump(mode="json") for event in agent_fixture.repo.list_events(run_id)]
    )
    assert "private sqlite" not in raw


@pytest.mark.asyncio
async def test_provider_gate_repository_failure_is_fatal(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    run_id = agent_fixture.create_run()

    def fail_reservation(*args: Any, **kwargs: Any) -> int:
        raise RepositoryError("sqlite path and private detail")

    monkeypatch.setattr(
        agent_fixture.repo, "reserve_provider_call", fail_reservation
    )

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.status == "failed"
    assert run.terminal_reason == "provider_gate_storage_failed"
    assert "sqlite path" not in str(
        [event.model_dump(mode="json") for event in agent_fixture.repo.list_events(run_id)]
    )


@pytest.mark.asyncio
async def test_frozen_candidate_count_reaches_tool_context_and_executor(
    agent_fixture: AgentFixture,
):
    seen: list[int] = []

    async def two_candidate_executor(**kwargs: Any) -> RewriteResult:
        seen.append(kwargs["candidate_count_override"])
        result = None
        for _ in range(kwargs["candidate_count_override"]):
            await kwargs["before_provider_call"]()
            result = await kwargs["provider"].rewrite(
                kwargs["segment"].text,
                kwargs["language"],
                kwargs["strength"],
                {"candidate_count": kwargs["candidate_count_override"]},
            )
        kwargs["segment"].quality_report = QualityReport(
            action="pass",
            evidence_level="provider_review",
            meaning_check_status="passed",
            integrity_status="passed",
        )
        assert result is not None
        return result

    agent_fixture.runner.segment_executor = two_candidate_executor
    run_id = agent_fixture.create_run(candidate_count=2, max_provider_calls=2)

    await agent_fixture.runner.run_until_blocked(run_id)

    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert run.open_checkpoint.kind == "final_review"
    assert seen == [2]
    assert len(agent_fixture.provider.calls) == 2
    assert run.usage.provider_calls == 2


@pytest.mark.asyncio
async def test_legacy_provider_usage_plus_pending_calls_cannot_exceed_budget(
    agent_fixture: AgentFixture,
):
    async def candidates_then_retry_executor(**kwargs: Any) -> RewriteResult:
        result = None
        for _ in range(3):
            await kwargs["before_provider_call"]()
            result = await kwargs["provider"].rewrite(
                kwargs["segment"].text,
                kwargs["language"],
                kwargs["strength"],
                {"candidate_count": 2},
            )
        assert result is not None
        return result

    agent_fixture.runner.segment_executor = candidates_then_retry_executor
    run_id = agent_fixture.create_run(
        candidate_count=2,
        max_provider_calls=7,
        usage=RunUsage(provider_calls=5),
    )

    blocked = await agent_fixture.runner.run_until_blocked(run_id)

    assert len(agent_fixture.provider.calls) == 2
    assert blocked.usage.provider_calls == 7
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == 2


@pytest.mark.asyncio
async def test_replaying_terminal_run_has_no_duplicate_side_effects(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    await agent_fixture.runner.run_until_blocked(run_id)
    checkpoint = agent_fixture.repo.get_run(run_id).open_checkpoint
    assert checkpoint is not None
    terminal = agent_fixture.runner.resolve_checkpoint(
        run_id, checkpoint.checkpoint_id, "enter_manual_review"
    )
    call_count = len(agent_fixture.provider.calls)

    replay = await agent_fixture.runner.run_until_blocked(run_id)

    assert replay.status == "completed"
    assert len(agent_fixture.provider.calls) == call_count
    assert agent_fixture.repo.count_provider_call_reservations(run_id) == call_count

    initial = replay.model_copy(
        update={
            "status": "queued",
            "usage": RunUsage(),
            "version": 0,
            "last_sequence": 0,
            "plan_revision": 0,
            "current_step_id": None,
            "terminal_reason": None,
            "open_checkpoint": None,
            "pause_requested": False,
            "cancel_requested": False,
            "lease_owner": None,
            "lease_expires_at": None,
            "heartbeat_at": None,
            "updated_at": replay.created_at,
        }
    )
    reduced = initial
    for event in agent_fixture.repo.list_events(run_id):
        reduced = reduce_event(reduced, event)
    assert reduced.model_dump(mode="json") == replay.model_copy(
        update={
            "lease_owner": None,
            "lease_expires_at": None,
            "heartbeat_at": None,
        }
    ).model_dump(mode="json")


@pytest.mark.asyncio
async def test_final_review_resolution_derives_completed_with_errors(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    await agent_fixture.runner.run_until_blocked(run_id)
    document = get_document("doc-1")
    assert document is not None
    document.segments[0].status = "failed"
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None

    resolved = agent_fixture.runner.resolve_checkpoint(
        run_id, run.open_checkpoint.checkpoint_id, "enter_manual_review"
    )

    assert resolved.status == "completed_with_errors"
    assert resolved.constraints.authorized_editable_ids == (1,)
    assert document.segments[0].accepted is None


@pytest.mark.asyncio
async def test_final_review_treats_any_incomplete_authorized_segment_as_error(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    await agent_fixture.runner.run_until_blocked(run_id)
    document = get_document("doc-1")
    run = agent_fixture.repo.get_run(run_id)
    assert document is not None
    assert run is not None and run.open_checkpoint is not None
    document.segments[0].status = "pending"

    resolved = agent_fixture.runner.resolve_checkpoint(
        run_id, run.open_checkpoint.checkpoint_id, "enter_manual_review"
    )

    assert resolved.status == "completed_with_errors"


@pytest.mark.asyncio
async def test_terminal_cancel_clears_checkpoint_and_control_flags(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    awaiting = await agent_fixture.runner.run_until_blocked(run_id)
    assert awaiting.open_checkpoint is not None
    agent_fixture.runner.request_pause(run_id)
    agent_fixture.runner.request_cancel(run_id)

    cancelled = await agent_fixture.runner.advance_once(run_id)

    assert cancelled.status == "cancelled"
    assert cancelled.open_checkpoint is None
    assert cancelled.pause_requested is False
    assert cancelled.cancel_requested is False


@pytest.mark.asyncio
async def test_cancel_wins_race_with_final_checkpoint_resolution(
    agent_fixture: AgentFixture, monkeypatch: pytest.MonkeyPatch
):
    run_id = agent_fixture.create_run()
    awaiting = await agent_fixture.runner.run_until_blocked(run_id)
    assert awaiting.open_checkpoint is not None
    original = agent_fixture.runner._resolution_facts

    def resolve_after_cancel(run: AgentRunSnapshot, resolution: str):
        agent_fixture.runner.request_cancel(run_id)
        return original(run, resolution)

    monkeypatch.setattr(
        agent_fixture.runner, "_resolution_facts", resolve_after_cancel
    )

    terminal = agent_fixture.runner.resolve_checkpoint(
        run_id, awaiting.open_checkpoint.checkpoint_id, "enter_manual_review"
    )

    assert terminal.status == "cancelled"
    assert terminal.open_checkpoint is None
    assert terminal.cancel_requested is False
    assert terminal.pause_requested is False
    assert [
        event.event_type for event in agent_fixture.repo.list_events(run_id)
    ][-2:] == ["run.cancel_requested", "run.cancelled"]


@pytest.mark.asyncio
async def test_terminal_checkpoint_resolution_clears_pending_pause_flag(
    agent_fixture: AgentFixture,
):
    run_id = agent_fixture.create_run()
    awaiting = await agent_fixture.runner.run_until_blocked(run_id)
    assert awaiting.open_checkpoint is not None
    paused_requested = agent_fixture.runner.request_pause(run_id)
    assert paused_requested.pause_requested is True

    terminal = agent_fixture.runner.resolve_checkpoint(
        run_id, awaiting.open_checkpoint.checkpoint_id, "enter_manual_review"
    )

    assert terminal.status == "completed"
    assert terminal.open_checkpoint is None
    assert terminal.cancel_requested is False
    assert terminal.pause_requested is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "resolution", ["keep_original", "continue_without_failed_segments"]
)
async def test_nonretry_resolution_makes_bounded_progress_to_final_review(
    agent_fixture: AgentFixture, resolution: str
):
    run_id = agent_fixture.create_run()
    agent_fixture.runner.segment_executor = hard_failure_executor
    await agent_fixture.runner.run_until_blocked(run_id)
    checkpoint = agent_fixture.repo.get_run(run_id).open_checkpoint
    document = get_document("doc-1")
    assert checkpoint is not None and document is not None
    assert "retry_selected_within_budget" not in checkpoint.allowed_resolutions
    before_text = document.segments[0].text
    before_scope = agent_fixture.repo.get_run(run_id).constraints

    resumed = agent_fixture.runner.resolve_checkpoint(
        run_id, checkpoint.checkpoint_id, resolution
    )
    assert resumed.status == "planning"
    final_review = await agent_fixture.runner.run_until_blocked(run_id)

    assert final_review.open_checkpoint is not None
    assert final_review.open_checkpoint.kind == "final_review"
    assert final_review.constraints == before_scope
    assert document.segments[0].text == before_text
    assert document.segments[0].accepted is None
    assert len(agent_fixture.provider.calls) == 0


@pytest.mark.asyncio
async def test_retry_resolution_retries_only_retryable_frozen_scope(
    agent_fixture: AgentFixture,
):
    attempts = 0

    async def retryable_then_pass(**kwargs: Any) -> RewriteResult:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("private provider failure")
        return await passing_executor(**kwargs)

    agent_fixture.runner.segment_executor = retryable_then_pass
    run_id = agent_fixture.create_run(max_provider_calls=2)
    await agent_fixture.runner.run_until_blocked(run_id)
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None and run.open_checkpoint is not None
    assert "retry_selected_within_budget" in run.open_checkpoint.allowed_resolutions

    resumed = agent_fixture.runner.resolve_checkpoint(
        run_id,
        run.open_checkpoint.checkpoint_id,
        "retry_selected_within_budget",
    )
    final_review = await agent_fixture.runner.run_until_blocked(run_id)

    assert resumed.status == "planning"
    assert final_review.open_checkpoint is not None
    assert final_review.open_checkpoint.kind == "final_review"
    assert attempts == 2
    retry_events = [
        event
        for event in agent_fixture.repo.list_events(run_id)
        if event.event_type == "plan.proposed"
        and event.payload.get("decision", {}).get("tool_name")
        == "rewrite.retry_segments"
    ]
    assert len(retry_events) == 1
    assert retry_events[0].payload["decision"]["arguments"]["segment_ids"] == [1]


def test_checkpoint_resolution_allowlist_is_exact_and_scope_is_immutable(
    agent_fixture: AgentFixture,
):
    assert CHECKPOINT_RESOLUTIONS == frozenset(
        {
            "keep_original",
            "retry_selected_within_budget",
            "continue_without_failed_segments",
            "end_run_for_manual_review",
            "enter_manual_review",
        }
    )
    run_id = agent_fixture.create_run()
    run = agent_fixture.repo.get_run(run_id)
    assert run is not None
    run = agent_fixture.repo.append_event(
        AgentEvent(
            run_id=run_id,
            sequence=run.last_sequence + 1,
            step_id="checkpoint-step",
            event_type="checkpoint.requested",
            summary="Review requested.",
            payload={
                "checkpoint_id": "cp-bounded",
                "kind": "integrity_failure",
                "reason": "Review is required.",
                "allowed_resolutions": [
                    "keep_original",
                    "end_run_for_manual_review",
                ],
            },
        ),
        run.version,
    )
    before = run.constraints.model_dump(mode="json")

    with pytest.raises(ValueError):
        agent_fixture.runner.resolve_checkpoint(run_id, "cp-bounded", "approve")
    with pytest.raises(ValueError):
        agent_fixture.runner.resolve_checkpoint(run_id, "other", "keep_original")
    resolved = agent_fixture.runner.resolve_checkpoint(
        run_id, "cp-bounded", "keep_original"
    )

    assert resolved.status == "planning"
    assert resolved.constraints.model_dump(mode="json") == before
    assert resolved.open_checkpoint is None


@pytest.mark.asyncio
async def test_plan_event_redacts_credential_shaped_summary_values(
    agent_fixture: AgentFixture,
):
    agent_fixture.runner.planner = SecretSummaryPlanner()
    run_id = agent_fixture.create_run(planner="secret-summary")

    await agent_fixture.runner.run_until_blocked(run_id)

    raw = str(
        [event.model_dump(mode="json") for event in agent_fixture.repo.list_events(run_id)]
    )
    assert "json-secret-planner-token" not in raw
    assert "basic-secret-planner-token" not in raw
    assert "[REDACTED]" in raw
