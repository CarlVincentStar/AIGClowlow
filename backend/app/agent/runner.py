"""Lease-protected, event-sourced execution for one bounded agent run."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime, timezone
from math import isfinite
from typing import Any, TypeVar

from pydantic import ValidationError

from app.models.document import Document
from app.providers.base import RewriteProvider
from app.services.segment_executor import (
    ProviderCallBudgetExhausted,
    ProviderCallCancelled,
    ProviderCallRejected,
    ProviderCallStorageFailed,
    rewrite_segment_with_retry,
)
from app.services.store import get_document, get_source_bytes, save_document

from .artifacts import AgentArtifactStore, ArtifactError
from .domain import AgentEvent, AgentRunSnapshot, PlannerDecision, ToolResult
from .planners.base import Planner, PlannerContext
from .planners.model import PlannerOutputError
from .policy import AgentPolicy, PolicyContext, PolicyResult
from .repository import (
    AgentRepository,
    ConcurrentUpdate,
    LeaseLost,
    PlannerReservationBudgetExhausted,
    PlannerReservationCancelled,
    PlannerReservationRejected,
    ProviderReservationBudgetExhausted,
    ProviderReservationCancelled,
    ProviderReservationRejected,
    RepositoryError,
    RunNotFound,
)
from .tools.contracts import SegmentExecutor, ToolContext
from .tools.registry import ToolRegistry


TERMINAL_STATUSES = frozenset(
    {"completed", "completed_with_errors", "cancelled", "failed"}
)
CHECKPOINT_RESOLUTIONS = frozenset(
    {
        "keep_original",
        "retry_selected_within_budget",
        "continue_without_failed_segments",
        "end_run_for_manual_review",
        "enter_manual_review",
    }
)
_LEASE_SECONDS = 30
_RECENT_EVENT_LIMIT = 40
_MAX_COMMAND_RETRIES = 5
_AwaitedResult = TypeVar("_AwaitedResult")


class RunnerError(RuntimeError):
    """Base class for stable runner control failures."""


class RunnerStalled(RunnerError):
    """One runner turn committed no event and did not reach a boundary."""


class LeaseUnavailable(RunnerError):
    """Another live worker owns the run."""


class DocumentUnavailable(RunnerError):
    """The run document cannot be recovered from bounded storage."""


class _LeaseCommitGuard:
    """Sticky lease authority shared by heartbeat and artifact promotion."""

    def __init__(
        self,
        renew: Callable[[], None],
        commit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._renew = renew
        self._commit = commit
        self._lock = threading.Lock()
        self._failure: BaseException | None = None

    def check_and_renew(self) -> None:
        with self._lock:
            if self._failure is not None:
                raise self._failure
            try:
                self._renew()
            except BaseException as exc:
                self._failure = exc
                raise

    def commit_mutation(self, operation: Callable[[], None]) -> None:
        with self._lock:
            if self._failure is not None:
                raise self._failure
            try:
                if self._commit is None:
                    self._renew()
                    operation()
                else:
                    self._commit(operation)
            except BaseException as exc:
                self._failure = exc
                raise

    @property
    def failure(self) -> BaseException | None:
        with self._lock:
            return self._failure


class _ArtifactPersistenceBoundary:
    """Track an exact runner-owned artifact commit without exposing a receipt."""

    def __init__(
        self,
        delegate: AgentArtifactStore,
        *,
        doc_id: str,
        source_bytes: bytes | None,
        commit_guard: Callable[[], None],
        commit_fence: Callable[[Callable[[], None]], None],
    ) -> None:
        self._delegate = delegate
        self._doc_id = doc_id
        self._source_bytes = source_bytes
        self._commit_guard = commit_guard
        self._commit_fence = commit_fence
        self._persisted_document: Document | None = None

    def save(
        self, document: Document, source_bytes: bytes | None = None
    ) -> None:
        if document.doc_id != self._doc_id:
            raise ArtifactError("document identity is invalid")
        # The tool cannot replace the frozen source package.  A successful
        # return is the private proof used by the runner to avoid a second,
        # failure-prone commit of the same mutation.
        self._delegate.save(
            document,
            self._source_bytes,
            commit_guard=self._commit_guard,
            commit_fence=self._commit_fence,
        )
        self._persisted_document = document.model_copy(deep=True)

    def proves(self, document: Document) -> bool:
        return (
            self._persisted_document is not None
            and self._persisted_document == document
        )

    def verifies_recoverable(self, document: Document) -> bool:
        try:
            restored, source = self._delegate.load(self._doc_id)
        except Exception:
            return False
        return restored == document and source == self._source_bytes


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("runner clock must return a timezone-aware value")
    return value.astimezone(timezone.utc)


class DurableProviderCallGate:
    """Repository-owned pre-call budget, lease, and cancellation boundary."""

    def __init__(
        self,
        *,
        repository: AgentRepository,
        run_id: str,
        owner: str,
        step_id: str,
        clock: Callable[[], datetime] | None = None,
        reservation_id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._repository = repository
        self._run_id = run_id
        self._owner = owner
        self._step_id = step_id
        self._clock = clock or _utc_now
        self._reservation_id_factory = reservation_id_factory or (
            lambda: f"call-{uuid.uuid4().hex}"
        )

    async def __call__(self) -> None:
        try:
            self._repository.reserve_provider_call(
                self._run_id,
                self._owner,
                self._step_id,
                self._reservation_id_factory(),
                _aware_utc(self._clock()),
            )
        except ProviderReservationBudgetExhausted as exc:
            raise ProviderCallBudgetExhausted(
                "provider call budget exhausted"
            ) from exc
        except ProviderReservationCancelled as exc:
            raise ProviderCallCancelled("provider call cancelled") from exc
        except (ProviderReservationRejected, LeaseLost, RunNotFound) as exc:
            raise ProviderCallRejected("provider call rejected") from exc
        except Exception as exc:
            raise ProviderCallStorageFailed(
                "provider call authority storage failed"
            ) from exc


class AgentRunner:
    """Advance a run through one bounded plan/policy/tool turn at a time."""

    def __init__(
        self,
        *,
        repository: AgentRepository,
        artifact_store: AgentArtifactStore,
        planner: Planner,
        policy: AgentPolicy,
        registry: ToolRegistry,
        provider: RewriteProvider,
        segment_executor: SegmentExecutor = rewrite_segment_with_retry,
        rewrite_concurrency: int = 4,
        clock: Callable[[], datetime] | None = None,
        owner_factory: Callable[[], str] | None = None,
        lease_heartbeat_interval_seconds: int | float = 10,
    ) -> None:
        if type(rewrite_concurrency) is not int or rewrite_concurrency < 1:
            raise ValueError("rewrite_concurrency must be a positive integer")
        if (
            isinstance(lease_heartbeat_interval_seconds, bool)
            or not isinstance(lease_heartbeat_interval_seconds, (int, float))
            or not isfinite(float(lease_heartbeat_interval_seconds))
            or not 0 < lease_heartbeat_interval_seconds < _LEASE_SECONDS
        ):
            raise ValueError("lease heartbeat interval must be below the lease TTL")
        self.repository = repository
        self.artifact_store = artifact_store
        self.planner = planner
        self.policy = policy
        self.registry = registry
        self.provider = provider
        self.segment_executor = segment_executor
        self.rewrite_concurrency = rewrite_concurrency
        self._clock = clock or _utc_now
        self._owner_factory = owner_factory or (
            lambda: f"agent-{uuid.uuid4().hex}"
        )
        self._lease_heartbeat_interval = float(
            lease_heartbeat_interval_seconds
        )

    def _now(self) -> datetime:
        return _aware_utc(self._clock())

    def _event_time(self, run: AgentRunSnapshot) -> datetime:
        return max(self._now(), run.updated_at)

    @staticmethod
    def _elapsed(run: AgentRunSnapshot, now: datetime) -> float:
        return max(0.0, (now - run.created_at).total_seconds())

    def _event(
        self,
        run: AgentRunSnapshot,
        *,
        step_id: str,
        event_type: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        evidence_refs: tuple[str, ...] = (),
        idempotency_key: str | None = None,
    ) -> AgentEvent:
        created_at = self._event_time(run)
        values = dict(payload or {})
        values.setdefault("elapsed_seconds", self._elapsed(run, created_at))
        return AgentEvent(
            run_id=run.run_id,
            sequence=run.last_sequence + 1,
            step_id=step_id,
            event_type=event_type,
            summary=summary,
            payload=values,
            evidence_refs=evidence_refs,
            idempotency_key=idempotency_key,
            created_at=created_at,
        )

    def _heartbeat(self, run_id: str, owner: str) -> None:
        if not self.repository.heartbeat(
            run_id, owner, self._now(), _LEASE_SECONDS
        ):
            raise LeaseLost("run lease is no longer held")

    def _append_guarded(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
        event_type: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        evidence_refs: tuple[str, ...] = (),
        idempotency_key: str | None = None,
        tool_outcome: bool = False,
        planner_outcome: bool = False,
        run_terminal: bool = False,
    ) -> AgentRunSnapshot:
        event = self._event(
            run,
            step_id=step_id,
            event_type=event_type,
            summary=summary,
            payload=payload,
            evidence_refs=evidence_refs,
            idempotency_key=idempotency_key,
        )
        now = self._now()
        if sum((tool_outcome, planner_outcome, run_terminal)) > 1:
            raise ValueError("event can finalize only one reservation boundary")
        if tool_outcome:
            result = self.repository.append_tool_outcome_guarded(
                event, run.version, owner, now
            )
        elif planner_outcome:
            result = self.repository.append_planner_outcome_guarded(
                event, run.version, owner, now
            )
        elif run_terminal:
            result = self.repository.append_run_terminal_guarded(
                event, run.version, owner, now
            )
        else:
            result = self.repository.append_event_guarded(
                event, run.version, owner, now
            )
        self._heartbeat(run.run_id, owner)
        return result

    def _append_command(
        self,
        run_id: str,
        *,
        event_type: str,
        summary: str,
        step_prefix: str,
        payload: dict[str, Any] | None = None,
    ) -> AgentRunSnapshot:
        for _ in range(_MAX_COMMAND_RETRIES):
            run = self.repository.get_run(run_id)
            if run is None:
                raise RunNotFound(run_id)
            if run.status in TERMINAL_STATUSES:
                return run
            command_event_type = event_type
            command_summary = summary
            command_payload = payload
            if event_type == "checkpoint.resolved" and run.cancel_requested:
                # Cancellation linearized before the checkpoint resolution,
                # so the terminal cancellation boundary has priority.
                command_event_type = "run.cancelled"
                command_summary = "Run cancelled."
                command_payload = {"reason": "cancel_requested"}
            event = self._event(
                run,
                step_id=f"{step_prefix}-{run.last_sequence + 1}",
                event_type=command_event_type,
                summary=command_summary,
                payload=command_payload,
            )
            try:
                return self.repository.append_event(event, run.version)
            except ConcurrentUpdate:
                continue
        raise RunnerStalled("control event could not be committed")

    def _step_id(self, run: AgentRunSnapshot) -> str:
        return self.repository.next_planner_step_id(
            run.run_id, run.plan_revision
        )

    @staticmethod
    def _tool_idempotency_key(run_id: str, step_id: str) -> str:
        digest = hashlib.sha256(f"{run_id}:{step_id}".encode("utf-8")).hexdigest()
        return f"tool-{digest[:48]}"

    @staticmethod
    def _checkpoint_id(run: AgentRunSnapshot, kind: str) -> str:
        digest = hashlib.sha256(
            f"{run.run_id}:{run.last_sequence + 1}:{kind}".encode("utf-8")
        ).hexdigest()
        return f"cp-{digest[:32]}"

    def _document_or_restore(self, run: AgentRunSnapshot) -> Document:
        document = get_document(run.doc_id)
        if document is not None:
            if document.doc_id != run.doc_id:
                raise DocumentUnavailable("document identity is invalid")
            return document
        return self._restore_artifact_snapshot(run)

    def _restore_artifact_snapshot(self, run: AgentRunSnapshot) -> Document:
        """Replace any volatile document state with the canonical artifact."""

        try:
            restored, source = self.artifact_store.load(run.doc_id)
        except Exception as exc:
            raise DocumentUnavailable("document artifact is unavailable") from exc
        if restored.doc_id != run.doc_id:
            raise DocumentUnavailable("document identity is invalid")
        save_document(restored, source)
        return restored

    def _style_prompt(self, run: AgentRunSnapshot) -> str:
        try:
            controls = self.artifact_store.load_run_controls(
                run.doc_id, run.run_id
            )
        except Exception as exc:
            raise DocumentUnavailable("run controls are unavailable") from exc
        prompt = controls.get("style_prompt")
        if not isinstance(prompt, str) or not prompt:
            raise DocumentUnavailable("run controls are unavailable")
        return prompt

    def _canonical_source_bytes(self, run: AgentRunSnapshot) -> bytes | None:
        try:
            artifact_document, artifact_source = self.artifact_store.load(
                run.doc_id
            )
        except Exception as exc:
            raise DocumentUnavailable("document artifact is unavailable") from exc
        if artifact_document.doc_id != run.doc_id:
            raise DocumentUnavailable("document identity is invalid")
        # The retained artifact is authoritative when it has a source package;
        # a source-less imported document may still acquire the upload package
        # from the volatile store on its first bounded commit.
        return (
            artifact_source
            if artifact_source is not None
            else get_source_bytes(run.doc_id)
        )

    def _observations(self, run_id: str) -> dict[str, dict[str, Any]]:
        observations: dict[str, dict[str, Any]] = {}
        for event in self.repository.list_events(run_id, limit=1000):
            if event.event_type not in {"tool.completed", "tool.failed"}:
                continue
            tool_name = event.payload.get("tool_name")
            tool_facts = event.payload.get("facts")
            if isinstance(tool_name, str) and isinstance(tool_facts, dict):
                mutations = event.payload.get("mutations")
                observations[tool_name] = {
                    "facts": dict(tool_facts),
                    "evidence_refs": list(event.evidence_refs),
                    "mutations": list(mutations)
                    if isinstance(mutations, list)
                    else [],
                }
        return observations

    def _facts(self, run_id: str) -> dict[str, dict[str, Any]]:
        facts: dict[str, dict[str, Any]] = {}
        for event in self.repository.list_events(run_id, limit=1000):
            if event.event_type in {"tool.completed", "tool.failed"}:
                tool_name = event.payload.get("tool_name")
                tool_facts = event.payload.get("facts")
                if isinstance(tool_name, str) and isinstance(tool_facts, dict):
                    facts[tool_name] = dict(tool_facts)
                facts.pop("checkpoint.resolved", None)
            elif event.event_type == "checkpoint.resolved":
                resolution_facts = event.payload.get("facts")
                if isinstance(resolution_facts, dict):
                    facts["checkpoint.resolved"] = dict(resolution_facts)
                    classification = resolution_facts.get(
                        "quality_classification"
                    )
                    if isinstance(classification, dict):
                        facts["quality.evaluate"] = dict(classification)
        return facts

    def _recent_events(self, run_id: str) -> list[AgentEvent]:
        events = self.repository.list_events(run_id, limit=1000)
        return events[-_RECENT_EVENT_LIMIT:]

    @staticmethod
    def _latest_decision(events: list[AgentEvent]) -> PlannerDecision | None:
        for event in reversed(events):
            if event.event_type != "plan.proposed":
                continue
            decision = event.payload.get("decision")
            if not isinstance(decision, dict):
                return None
            try:
                return PlannerDecision.model_validate(decision)
            except Exception:
                return None
        return None

    def _request_checkpoint(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
        kind: str,
        reason: str,
        allowed_resolutions: tuple[str, ...],
        details: dict[str, Any] | None = None,
        planner_calls: int = 0,
        planner_outcome: bool = False,
    ) -> AgentRunSnapshot:
        if not allowed_resolutions or not set(allowed_resolutions).issubset(
            CHECKPOINT_RESOLUTIONS
        ):
            raise ValueError("checkpoint resolutions are invalid")
        payload: dict[str, Any] = {
            "checkpoint_id": self._checkpoint_id(run, kind),
            "kind": kind,
            "reason": reason,
            "allowed_resolutions": list(allowed_resolutions),
            "details": details or {},
        }
        if planner_calls:
            payload["planner_calls"] = planner_calls
        return self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type="checkpoint.requested",
            summary="Human checkpoint requested.",
            payload=payload,
            planner_outcome=planner_outcome,
        )

    def _request_budget_checkpoint(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
        code: str,
    ) -> AgentRunSnapshot:
        kind = "no_progress" if code == "no_progress_limit" else "budget_exhausted"
        return self._request_checkpoint(
            run,
            owner,
            step_id=step_id,
            kind=kind,
            reason="The bounded run requires manual review before more work.",
            allowed_resolutions=("end_run_for_manual_review",),
            details={"code": code},
        )

    def _preflight_budget_code(self, run: AgentRunSnapshot) -> str | None:
        usage = run.usage
        budget = run.budget
        if usage.steps >= budget.max_steps:
            return "step_budget_exhausted"
        if usage.planner_calls >= budget.max_planner_calls:
            return "planner_budget_exhausted"
        if usage.replans > 0 and usage.replans >= budget.max_replans:
            return "replan_budget_exhausted"
        if usage.consecutive_no_progress >= budget.max_no_progress:
            return "no_progress_limit"
        elapsed = self._elapsed(run, self._now())
        if elapsed >= budget.max_wall_seconds:
            return "wall_time_exhausted"
        return None

    async def _propose_validated(
        self, context: PlannerContext
    ) -> PlannerDecision:
        try:
            proposed = await self.planner.propose(context)
            return PlannerDecision.model_validate(proposed)
        except PlannerOutputError:
            raise
        except (ValidationError, TypeError, ValueError):
            # Do not retain the invalid value or its validation details.  The
            # repair context receives only this stable public classification.
            raise PlannerOutputError("invalid structured output") from None

    @staticmethod
    def _policy_payload(result: PolicyResult) -> dict[str, Any]:
        return asdict(result)

    @staticmethod
    def _result_payload(
        tool_name: str,
        result: ToolResult,
        *,
        progress: bool,
        provider_calls: int,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "tool_name": tool_name,
            "status": result.status,
            "facts": result.facts,
            "mutations": result.mutations,
            "progress": progress,
            "provider_calls": provider_calls,
        }
        if result.error is not None:
            payload["error"] = result.error.model_dump(mode="json")
        return payload

    @staticmethod
    def _progress(
        previous_observations: dict[str, dict[str, Any]],
        tool_name: str,
        result: ToolResult,
    ) -> bool:
        before = previous_observations.get(tool_name)
        after = {
            "facts": dict(result.facts),
            "evidence_refs": list(result.evidence_refs),
            "mutations": list(result.mutations),
        }
        return before is None or before != after

    async def _execute_with_lease_heartbeat(
        self,
        run_id: str,
        owner: str,
        operation: Awaitable[_AwaitedResult],
        *,
        lease_guard: _LeaseCommitGuard | None = None,
    ) -> _AwaitedResult:
        loop = asyncio.get_running_loop()
        stop = threading.Event()
        lease_lost = asyncio.Event()
        guard = lease_guard or _LeaseCommitGuard(
            lambda: self._heartbeat(run_id, owner)
        )

        def monitor() -> None:
            while not stop.wait(self._lease_heartbeat_interval):
                try:
                    guard.check_and_renew()
                except BaseException:
                    try:
                        loop.call_soon_threadsafe(lease_lost.set)
                    except RuntimeError:
                        pass
                    return

        operation_task = asyncio.create_task(operation)
        lease_lost_task = asyncio.create_task(lease_lost.wait())
        heartbeat_thread = threading.Thread(
            target=monitor,
            name=f"agent-heartbeat-{run_id}",
            daemon=True,
        )
        heartbeat_thread.start()
        try:
            while True:
                done, _ = await asyncio.wait(
                    {operation_task, lease_lost_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if lease_lost_task in done and guard.failure is not None:
                    operation_task.cancel()
                    await self._drain_task(operation_task)
                    failure = guard.failure
                    assert failure is not None
                    raise failure
                if operation_task in done:
                    return await operation_task
        finally:
            if not operation_task.done():
                operation_task.cancel()
            await self._drain_task(operation_task)
            stop.set()
            lease_lost_task.cancel()
            with suppress(asyncio.CancelledError):
                await lease_lost_task
            heartbeat_thread.join(timeout=6)

    @staticmethod
    async def _drain_task(task: asyncio.Task[Any]) -> None:
        """Wait for a task despite repeated cancellation of the waiter."""

        waiter = asyncio.current_task()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.done():
                    break
                if waiter is not None:
                    waiter.uncancel()
            except BaseException:
                break
        with suppress(BaseException):
            task.result()

    async def _execute_sync_with_lease_heartbeat(
        self,
        run_id: str,
        owner: str,
        operation: Callable[[], _AwaitedResult],
        *,
        lease_guard: _LeaseCommitGuard | None = None,
    ) -> _AwaitedResult:
        async def wait_for_sync_completion() -> _AwaitedResult:
            sync_task = asyncio.create_task(asyncio.to_thread(operation))
            waiter = asyncio.current_task()
            cancellation_received = False
            while not sync_task.done():
                try:
                    await asyncio.shield(sync_task)
                except asyncio.CancelledError:
                    cancellation_received = True
                    if waiter is not None:
                        waiter.uncancel()
            try:
                result = sync_task.result()
            except BaseException:
                if cancellation_received:
                    raise asyncio.CancelledError
                raise
            if cancellation_received:
                raise asyncio.CancelledError
            return result

        return await self._execute_with_lease_heartbeat(
            run_id,
            owner,
            wait_for_sync_completion(),
            lease_guard=lease_guard,
        )

    def _append_tool_outcome_with_retry(
        self,
        run_id: str,
        owner: str,
        *,
        step_id: str,
        event_type: str,
        summary: str,
        payload: dict[str, Any],
        evidence_refs: tuple[str, ...],
    ) -> AgentRunSnapshot:
        for _ in range(_MAX_COMMAND_RETRIES):
            current = self.repository.get_run(run_id)
            if current is None:
                raise RunNotFound(run_id)
            try:
                return self._append_guarded(
                    current,
                    owner,
                    step_id=step_id,
                    event_type=event_type,
                    summary=summary,
                    payload=payload,
                    evidence_refs=evidence_refs,
                    tool_outcome=True,
                )
            except ConcurrentUpdate:
                continue
        raise RunnerStalled("tool outcome could not be committed")

    async def _execute_tool(
        self,
        run: AgentRunSnapshot,
        owner: str,
        decision: PlannerDecision,
        *,
        step_id: str,
        recovered_after_approval: bool = False,
    ) -> AgentRunSnapshot:
        if decision.tool_name is None:
            raise RunnerError("approved tool decision is invalid")
        key = self._tool_idempotency_key(run.run_id, step_id)
        if self.repository.has_idempotency_key(run.run_id, key):
            return self._request_checkpoint(
                run,
                owner,
                step_id=step_id,
                kind="interrupted_side_effect",
                reason="A previous side effect cannot be proven safe to replay.",
                allowed_resolutions=(
                    "continue_without_failed_segments",
                    "end_run_for_manual_review",
                ),
                details={"tool_name": decision.tool_name},
            )
        run = self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type="tool.started",
            summary="Tool started.",
            payload={
                "tool_name": decision.tool_name,
                "recovered_after_approval": recovered_after_approval,
            },
            idempotency_key=key,
        )
        document = await self._execute_sync_with_lease_heartbeat(
            run.run_id, owner, lambda: self._document_or_restore(run)
        )
        source_bytes = await self._execute_sync_with_lease_heartbeat(
            run.run_id, owner, lambda: self._canonical_source_bytes(run)
        )
        style_prompt = await self._execute_sync_with_lease_heartbeat(
            run.run_id, owner, lambda: self._style_prompt(run)
        )
        before_observations = self._observations(run.run_id)
        lease_guard = _LeaseCommitGuard(
            lambda: self._heartbeat(run.run_id, owner),
            lambda operation: self.repository.commit_with_live_lease(
                run.run_id,
                owner,
                self._now(),
                _LEASE_SECONDS,
                operation,
            ),
        )
        artifact_boundary = _ArtifactPersistenceBoundary(
            self.artifact_store,
            doc_id=run.doc_id,
            source_bytes=source_bytes,
            commit_guard=lease_guard.check_and_renew,
            commit_fence=lease_guard.commit_mutation,
        )
        gate = DurableProviderCallGate(
            repository=self.repository,
            run_id=run.run_id,
            owner=owner,
            step_id=step_id,
            clock=self._clock,
        )
        context = ToolContext(
            run=run,
            document=document,
            provider=self.provider,
            artifact_store=artifact_boundary,
            segment_executor=self.segment_executor,
            rewrite_concurrency=self.rewrite_concurrency,
            candidate_count=run.constraints.candidate_count,
            registry=self.registry,
            before_provider_call=gate,
            style_prompt_override=style_prompt,
        )
        try:
            result = await self._execute_with_lease_heartbeat(
                run.run_id,
                owner,
                self.registry.execute(
                    decision.tool_name, dict(decision.arguments), context
                ),
                lease_guard=lease_guard,
            )
        except BaseException:
            # Tool implementations may mutate the in-memory document before an
            # await point.  If execution is cancelled or lease-fenced, restore
            # the last durable generation so a later recovery cannot observe
            # uncommitted mutations.
            with suppress(Exception):
                await self._execute_sync_with_lease_heartbeat(
                    run.run_id,
                    owner,
                    lambda: self._restore_artifact_snapshot(run),
                )
            raise

        # No tool outcome becomes durable until the exact document and frozen
        # source package are recoverable.  Mutating tools already cross this
        # boundary in order to preserve their direct-call rollback contract;
        # their private proof avoids a dangerous second save.  Read-only tools
        # establish the same boundary here.
        if not artifact_boundary.proves(document):
            try:
                await self._execute_sync_with_lease_heartbeat(
                    run.run_id,
                    owner,
                    lambda: artifact_boundary.save(document),
                    lease_guard=lease_guard,
                )
            except LeaseLost:
                raise
            except Exception:
                recoverable = await self._execute_sync_with_lease_heartbeat(
                    run.run_id,
                    owner,
                    lambda: artifact_boundary.verifies_recoverable(document),
                    lease_guard=lease_guard,
                )
                if not recoverable:
                    # Storage may have committed a different mutation before
                    # losing its acknowledgement.  Without an exact recovery
                    # proof, recording a tool outcome would be false.
                    return self._fail_run(
                        run,
                        owner,
                        code="artifact_persistence_failed",
                        step_id=step_id,
                    )
                result = ToolResult(
                    status="failed",
                    facts={},
                    mutations=[],
                    error={
                        "code": "artifact_persistence_failed",
                        "message": "document artifact could not be persisted",
                        "retryable": False,
                        "checkpoint_reason": "storage_failure",
                    },
                )

        provider_calls = self.repository.count_provider_call_reservations(
            run.run_id, step_id=step_id, pending_only=True
        )
        event_type = (
            "tool.completed"
            if result.status in {"succeeded", "partial"}
            else "tool.failed"
        )
        outcome_payload = self._result_payload(
            decision.tool_name,
            result,
            progress=self._progress(
                before_observations, decision.tool_name, result
            ),
            provider_calls=provider_calls,
        )
        try:
            current = self._append_tool_outcome_with_retry(
                run.run_id,
                owner,
                step_id=step_id,
                event_type=event_type,
                summary=(
                    "Tool completed."
                    if event_type == "tool.completed"
                    else "Tool failed."
                ),
                payload=outcome_payload,
                evidence_refs=result.evidence_refs,
            )
        except (LeaseLost, RunNotFound):
            raise
        except RepositoryError:
            # The provider attempt is already durable in the reservation
            # ledger.  If the repository becomes writable again, account for
            # that attempt with a stable failed outcome before the fatal event.
            existing_outcome = next(
                (
                    event
                    for event in reversed(
                        self.repository.list_events(run.run_id, limit=1000)
                    )
                    if event.step_id == step_id
                    and event.event_type in {"tool.completed", "tool.failed"}
                ),
                None,
            )
            if existing_outcome is None:
                # Retry the exact already-proven outcome once storage is
                # writable again.  Downgrading it to an empty tool.failed
                # record would contradict the canonical artifact mutation.
                current = self._append_tool_outcome_with_retry(
                    run.run_id,
                    owner,
                    step_id=step_id,
                    event_type=event_type,
                    summary=(
                        "Tool completed."
                        if event_type == "tool.completed"
                        else "Tool failed."
                    ),
                    payload=outcome_payload,
                    evidence_refs=result.evidence_refs,
                )
            else:
                current = self.repository.get_run(run.run_id)
                if current is None:
                    raise RunNotFound(run.run_id)
            return self._fail_run(
                current,
                owner,
                code="repository_persistence_failed",
                step_id=step_id,
            )

        if result.error is not None and result.error.code in {
            "artifact_persistence_failed",
            "provider_gate_storage_failed",
        }:
            return self._fail_run(
                current,
                owner,
                code=result.error.code,
                step_id=step_id,
            )
        if current.cancel_requested:
            return self._cancel_at_boundary(current, owner, step_id=step_id)
        if current.pause_requested:
            return self._pause_at_boundary(current, owner, step_id=step_id)
        if result.error is not None and result.error.checkpoint_reason is not None:
            kind = (
                "integrity_failure"
                if result.error.checkpoint_reason
                in {"quality_hard_failure", "semantic_failure"}
                else "tool_failure"
            )
            allowed = [
                "keep_original",
                "continue_without_failed_segments",
                "end_run_for_manual_review",
            ]
            if result.error.retryable and kind != "integrity_failure":
                allowed.insert(1, "retry_selected_within_budget")
            return self._request_checkpoint(
                current,
                owner,
                step_id=step_id,
                kind=kind,
                reason="The tool outcome requires bounded human review.",
                allowed_resolutions=tuple(allowed),
                details={
                    "code": result.error.code,
                    "retryable": result.error.retryable,
                },
            )
        return current

    def _pause_at_boundary(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
        planner_calls: int = 0,
    ) -> AgentRunSnapshot:
        payload: dict[str, Any] = {"reason": "pause_requested"}
        if planner_calls:
            payload["planner_calls"] = planner_calls
        return self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type="run.paused",
            summary="Run paused at a safe boundary.",
            payload=payload,
            planner_outcome=planner_calls > 0,
        )

    def _cancel_at_boundary(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
        planner_calls: int = 0,
    ) -> AgentRunSnapshot:
        payload: dict[str, Any] = {"reason": "cancel_requested"}
        if planner_calls:
            payload["planner_calls"] = planner_calls
        return self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type="run.cancelled",
            summary="Run cancelled.",
            payload=payload,
            planner_outcome=planner_calls > 0,
        )

    def _fail_run(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        code: str,
        step_id: str | None = None,
    ) -> AgentRunSnapshot:
        current = run
        for _ in range(_MAX_COMMAND_RETRIES):
            if current.status in TERMINAL_STATUSES:
                return current
            try:
                provider_calls = self.repository.count_provider_call_reservations(
                    current.run_id, pending_only=True
                )
                planner_calls = self.repository.count_planner_call_reservations(
                    current.run_id, pending_only=True
                )
                return self._append_guarded(
                    current,
                    owner,
                    step_id=step_id or f"fatal-{current.last_sequence + 1}",
                    event_type="run.failed",
                    summary="Run failed safely.",
                    payload={
                        "reason": code,
                        "code": code,
                        "provider_calls": provider_calls,
                        "planner_calls": planner_calls,
                    },
                    run_terminal=True,
                )
            except ConcurrentUpdate:
                reloaded = self.repository.get_run(current.run_id)
                if reloaded is None:
                    raise RunNotFound(current.run_id)
                current = reloaded
        raise RunnerStalled("fatal event could not be committed")

    async def _recover_executing(
        self, run: AgentRunSnapshot, owner: str
    ) -> AgentRunSnapshot:
        events = self.repository.list_events(run.run_id, limit=1000)
        last = events[-1] if events else None
        completed_steps = {
            event.step_id
            for event in events
            if event.event_type in {"tool.completed", "tool.failed"}
        }
        started = next(
            (
                event
                for event in reversed(events)
                if event.event_type == "tool.started"
                and event.step_id not in completed_steps
            ),
            None,
        )
        step_id = (
            started.step_id
            if started is not None
            else run.current_step_id or f"recovery-{run.last_sequence + 1}"
        )
        if started is not None:
            # A synthetic outcome is truthful only when the exact canonical
            # document and source package can first be restored.  Missing or
            # corrupt artifacts go directly to the stable fatal path.
            await self._execute_sync_with_lease_heartbeat(
                run.run_id,
                owner,
                lambda: self._restore_artifact_snapshot(run),
            )
            pending = self.repository.count_provider_call_reservations(
                run.run_id, step_id=step_id, pending_only=True
            )
            unknown = ToolResult(
                status="failed",
                facts={},
                error={
                    "code": "side_effect_unknown",
                    "message": "tool completion could not be proven",
                    "retryable": False,
                    "checkpoint_reason": "interrupted_side_effect",
                },
            )
            run = self._append_tool_outcome_with_retry(
                run.run_id,
                owner,
                step_id=step_id,
                event_type="tool.failed",
                summary="Interrupted tool requires review.",
                payload=self._result_payload(
                    str(started.payload.get("tool_name") or "unknown"),
                    unknown,
                    progress=False,
                    provider_calls=pending,
                ),
                evidence_refs=(),
            )
            if run.cancel_requested:
                return self._cancel_at_boundary(run, owner, step_id=step_id)
            run = self._request_checkpoint(
                run,
                owner,
                step_id=step_id,
                kind="interrupted_side_effect",
                reason="An interrupted side effect cannot be proven complete or absent.",
                allowed_resolutions=(
                    "continue_without_failed_segments",
                    "end_run_for_manual_review",
                ),
                details={"provider_calls_reserved": pending},
            )
            if run.pause_requested:
                return self._pause_at_boundary(run, owner, step_id=step_id)
            return run
        if last is not None and last.event_type == "policy.approved":
            decision = self._latest_decision(events)
            if decision is None:
                return self._request_checkpoint(
                    run,
                    owner,
                    step_id=step_id,
                    kind="interrupted_side_effect",
                    reason="The approved action could not be reconstructed safely.",
                    allowed_resolutions=("end_run_for_manual_review",),
                )
            return await self._execute_approved(
                run,
                owner,
                decision,
                step_id=step_id,
                recovered_after_approval=True,
            )
        return self._request_checkpoint(
            run,
            owner,
            step_id=step_id,
            kind="interrupted_side_effect",
            reason="The executing state could not be reconstructed safely.",
            allowed_resolutions=("end_run_for_manual_review",),
        )

    async def _execute_approved(
        self,
        run: AgentRunSnapshot,
        owner: str,
        decision: PlannerDecision,
        *,
        step_id: str,
        recovered_after_approval: bool = False,
    ) -> AgentRunSnapshot:
        if decision.action == "call_tool":
            return await self._execute_tool(
                run,
                owner,
                decision,
                step_id=step_id,
                recovered_after_approval=recovered_after_approval,
            )
        if decision.action == "request_human":
            facts = self._facts(run.run_id)
            quality = facts.get("quality.evaluate", {})
            hard_failure = bool(quality.get("hard_failure_ids"))
            kind = "integrity_failure" if hard_failure else "human_review"
            allowed = [
                "keep_original",
                "continue_without_failed_segments",
                "end_run_for_manual_review",
            ]
            if not hard_failure and quality.get("retryable_ids"):
                allowed.insert(1, "retry_selected_within_budget")
            return self._request_checkpoint(
                run,
                owner,
                step_id=step_id,
                kind=kind,
                reason="The bounded planner requested human review.",
                allowed_resolutions=tuple(allowed),
            )
        return self._request_checkpoint(
            run,
            owner,
            step_id=step_id,
            kind="final_review",
            reason="The bounded run is ready for manual segment review.",
            allowed_resolutions=("enter_manual_review",),
            details=await self._segment_state_counts(run, owner),
        )

    async def _segment_state_counts(
        self, run: AgentRunSnapshot, owner: str
    ) -> dict[str, int]:
        document = await self._execute_sync_with_lease_heartbeat(
            run.run_id, owner, lambda: self._document_or_restore(run)
        )
        authorized = set(run.constraints.authorized_editable_ids)
        counts = {"done": 0, "failed": 0, "pending": 0, "skipped": 0}
        for segment in document.segments:
            if segment.seg_id in authorized:
                counts[segment.status] += 1
        return counts

    def _resolution_facts(
        self, run: AgentRunSnapshot, resolution: str
    ) -> dict[str, Any]:
        document = self._document_or_restore(run)
        by_id = {segment.seg_id: segment for segment in document.segments}
        existing_facts = self._facts(run.run_id)
        generated = existing_facts.get("rewrite.generate_candidates", {})
        has_generated_scope = "generated_ids" in generated
        raw_scope = generated.get("generated_ids")
        if not has_generated_scope:
            raw_scope = list(run.constraints.authorized_editable_ids)
        elif (
            not isinstance(raw_scope, list)
            or any(type(item) is not int or item < 0 for item in raw_scope)
            or len(set(raw_scope)) != len(raw_scope)
        ):
            raw_scope = []
        raw_scope_set = set(raw_scope)
        allowed = set(run.constraints.authorized_editable_ids) - set(
            run.constraints.protected_seg_ids
        )
        scope = [
            segment_id
            for segment_id in run.constraints.authorized_editable_ids
            if segment_id in raw_scope_set
            and segment_id in allowed
            and segment_id in by_id
        ]
        groups: dict[str, list[int]] = {
            "hard_failure_ids": [],
            "retryable_ids": [],
            "review_ids": [],
            "passed_ids": [],
        }
        nonretryable_codes = {
            "provider_gate_storage_failed",
            "provider_budget_exhausted",
            "provider_call_cancelled",
            "provider_call_rejected",
            "quality_hard_failure",
        }
        for segment_id in scope:
            segment = by_id[segment_id]
            report = segment.quality_report
            if report is not None and (
                report.action == "fail"
                or report.integrity_status == "failed"
                or report.meaning_check_status == "failed"
            ):
                groups["hard_failure_ids"].append(segment_id)
            elif segment.failure_code in nonretryable_codes:
                groups["review_ids"].append(segment_id)
            elif segment.status == "failed" or (
                report is not None and report.action == "retry"
            ):
                groups["retryable_ids"].append(segment_id)
            elif (
                segment.status == "done"
                and bool((segment.rewritten or "").strip())
                and report is not None
                and report.action == "pass"
                and report.meaning_check_status == "passed"
                and report.integrity_status == "passed"
                and report.evidence_level == "provider_review"
            ):
                groups["passed_ids"].append(segment_id)
            else:
                groups["review_ids"].append(segment_id)
        classification = {
            "evaluated_ids": scope,
            "evaluated_count": len(scope),
            **groups,
        }
        return {
            "resolution": resolution,
            "scope_ids": scope,
            "retryable_ids": groups["retryable_ids"],
            "quality_classification": classification,
            "scope_unchanged": True,
        }

    def _recover_pending_planner(
        self,
        run: AgentRunSnapshot,
        owner: str,
        *,
        step_id: str,
    ) -> AgentRunSnapshot:
        pending = self.repository.count_planner_call_reservations(
            run.run_id, step_id=step_id, pending_only=True
        )
        if pending not in {1, 2}:
            raise RepositoryError("planner reservation count is inconsistent")
        if run.cancel_requested:
            return self._cancel_at_boundary(
                run,
                owner,
                step_id=step_id,
                planner_calls=pending,
            )
        if run.pause_requested:
            return self._pause_at_boundary(
                run,
                owner,
                step_id=step_id,
                planner_calls=pending,
            )
        return self._request_checkpoint(
            run,
            owner,
            step_id=step_id,
            kind="interrupted_planner_call",
            reason="An interrupted planner call cannot be safely replayed.",
            allowed_resolutions=(
                "continue_without_failed_segments",
                "end_run_for_manual_review",
            ),
            details={"planner_calls_reserved": pending},
            planner_calls=pending,
            planner_outcome=True,
        )

    async def _plan_and_execute(
        self, run: AgentRunSnapshot, owner: str
    ) -> AgentRunSnapshot:
        step_id = self._step_id(run)
        budget_code = self._preflight_budget_code(run)
        if budget_code is not None:
            return self._request_budget_checkpoint(
                run, owner, step_id=step_id, code=budget_code
            )

        facts = self._facts(run.run_id)
        context = PlannerContext(
            run=run,
            facts=facts,
            recent_events=self._recent_events(run.run_id),
        )
        try:
            self.repository.reserve_planner_call(
                run.run_id,
                owner,
                step_id,
                f"planner-{uuid.uuid4().hex}",
                "initial",
                self._now(),
            )
        except PlannerReservationBudgetExhausted:
            return self._request_budget_checkpoint(
                run,
                owner,
                step_id=step_id,
                code="planner_budget_exhausted",
            )
        except (PlannerReservationCancelled, PlannerReservationRejected):
            current = self.repository.get_run(run.run_id)
            if current is None:
                raise RunNotFound(run.run_id)
            if current.cancel_requested:
                return self._cancel_at_boundary(
                    current, owner, step_id=step_id
                )
            if current.pause_requested:
                return self._pause_at_boundary(
                    current, owner, step_id=step_id
                )
            raise
        planner_calls = 1
        try:
            decision = await self._execute_with_lease_heartbeat(
                run.run_id,
                owner,
                self._propose_validated(context),
            )
        except PlannerOutputError:
            try:
                self.repository.reserve_planner_call(
                    run.run_id,
                    owner,
                    step_id,
                    f"planner-{uuid.uuid4().hex}",
                    "repair",
                    self._now(),
                )
            except PlannerReservationBudgetExhausted:
                return self._request_checkpoint(
                    run,
                    owner,
                    step_id=step_id,
                    kind="planner_invalid_output",
                    reason="Planner output remained invalid within its call budget.",
                    allowed_resolutions=("end_run_for_manual_review",),
                    details={"repair_attempted": False},
                    planner_calls=1,
                    planner_outcome=True,
                )
            except (PlannerReservationCancelled, PlannerReservationRejected):
                current = self.repository.get_run(run.run_id)
                if current is None:
                    raise RunNotFound(run.run_id)
                return self._recover_pending_planner(
                    current, owner, step_id=step_id
                )
            planner_calls = 2
            repair_context = PlannerContext(
                run=run,
                facts=facts,
                recent_events=context.recent_events,
                validation_error="planner_output_invalid",
            )
            try:
                decision = await self._execute_with_lease_heartbeat(
                    run.run_id,
                    owner,
                    self._propose_validated(repair_context),
                )
            except PlannerOutputError:
                return self._request_checkpoint(
                    run,
                    owner,
                    step_id=step_id,
                    kind="planner_invalid_output",
                    reason="Planner output remained invalid after one repair.",
                    allowed_resolutions=("end_run_for_manual_review",),
                    details={"repair_attempted": True},
                    planner_calls=2,
                    planner_outcome=True,
                )
        run = self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type="plan.proposed",
            summary="Plan proposed.",
            payload={
                "decision": decision.model_dump(mode="json"),
                "planner_calls": planner_calls,
                "repaired": planner_calls == 2,
            },
            planner_outcome=True,
        )
        key = self._tool_idempotency_key(run.run_id, step_id)
        policy_result = self.policy.evaluate(
            run,
            decision,
            PolicyContext(
                open_checkpoint=run.open_checkpoint is not None,
                duplicate_idempotency_key=self.repository.has_idempotency_key(
                    run.run_id, key
                ),
                elapsed_seconds=self._elapsed(run, self._now()),
            ),
        )
        event_type = "policy.approved" if policy_result.allowed else "policy.rejected"
        run = self._append_guarded(
            run,
            owner,
            step_id=step_id,
            event_type=event_type,
            summary=(
                "Policy approved the action."
                if policy_result.allowed
                else "Policy rejected the action."
            ),
            payload={"result": self._policy_payload(policy_result)},
        )
        if not policy_result.allowed:
            if policy_result.code in {
                "step_budget_exhausted",
                "planner_budget_exhausted",
                "replan_budget_exhausted",
                "provider_budget_exhausted",
                "wall_time_exhausted",
                "no_progress_limit",
            }:
                return self._request_budget_checkpoint(
                    run, owner, step_id=step_id, code=policy_result.code
                )
            if policy_result.code in {
                "protected_scope",
                "unauthorized_scope",
                "open_checkpoint",
            }:
                return self._request_checkpoint(
                    run,
                    owner,
                    step_id=step_id,
                    kind="policy_rejection",
                    reason="The proposal requires human review of its authority.",
                    allowed_resolutions=("end_run_for_manual_review",),
                    details={"code": policy_result.code},
                )
            if run.usage.replans >= run.budget.max_replans:
                return self._request_budget_checkpoint(
                    run,
                    owner,
                    step_id=step_id,
                    code="replan_budget_exhausted",
                )
            return run
        return await self._execute_approved(
            run, owner, decision, step_id=step_id
        )

    async def _advance_owned(
        self, run_id: str, owner: str
    ) -> AgentRunSnapshot:
        try:
            run = self.repository.get_run(run_id)
            if run is None:
                raise RunNotFound(run_id)
            if run.status in TERMINAL_STATUSES:
                return run
            pending_planner_step = self.repository.get_pending_planner_step(
                run.run_id
            )
            if pending_planner_step is not None:
                return self._recover_pending_planner(
                    run,
                    owner,
                    step_id=pending_planner_step,
                )
            step_id = run.current_step_id or f"control-{run.last_sequence + 1}"
            if run.status == "executing":
                events = self.repository.list_events(run.run_id, limit=1000)
                completed_steps = {
                    event.step_id
                    for event in events
                    if event.event_type in {"tool.completed", "tool.failed"}
                }
                if any(
                    event.event_type == "tool.started"
                    and event.step_id not in completed_steps
                    for event in events
                ):
                    return await self._recover_executing(run, owner)
            if run.cancel_requested:
                return self._cancel_at_boundary(run, owner, step_id=step_id)
            if run.pause_requested:
                if run.status == "queued":
                    run = self._append_guarded(
                        run,
                        owner,
                        step_id=step_id,
                        event_type="run.created",
                        summary="Run created.",
                    )
                return self._pause_at_boundary(run, owner, step_id=step_id)
            if run.status in {"paused", "awaiting_human"}:
                return run
            if run.status == "queued":
                return self._append_guarded(
                    run,
                    owner,
                    step_id="run-created",
                    event_type="run.created",
                    summary="Run created.",
                )
            if run.status == "executing":
                return await self._recover_executing(run, owner)

            # Artifact recovery and controls are mandatory before a planner is
            # allowed to make a document-affecting proposal.
            await self._execute_sync_with_lease_heartbeat(
                run.run_id, owner, lambda: self._document_or_restore(run)
            )
            await self._execute_sync_with_lease_heartbeat(
                run.run_id, owner, lambda: self._style_prompt(run)
            )
            return await self._plan_and_execute(run, owner)
        except (DocumentUnavailable, ArtifactError):
            current = self.repository.get_run(run_id)
            if current is None:
                raise RunNotFound(run_id)
            return self._fail_run(
                current,
                owner,
                code="artifact_or_document_unavailable",
            )
        except ConcurrentUpdate:
            # A control command may legitimately linearize between this
            # worker's reload and append.  Let the next bounded turn consume
            # the authoritative state instead of misclassifying the race.
            current = self.repository.get_run(run_id)
            if current is None:
                raise RunNotFound(run_id)
            return current
        except (LeaseLost, RunNotFound):
            raise
        except RepositoryError:
            # Repository operations can fail transiently.  If storage is
            # writable again, record only a stable fatal classification.  A
            # persistently unavailable repository safely re-raises here.
            current = self.repository.get_run(run_id)
            if current is None:
                raise RunNotFound(run_id)
            return self._fail_run(
                current,
                owner,
                code="repository_persistence_failed",
            )

    async def advance_once(self, run_id: str) -> AgentRunSnapshot:
        run = self.repository.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        if run.status in TERMINAL_STATUSES:
            return run
        owner = self._owner_factory()
        now = self._now()
        if not self.repository.acquire_lease(
            run_id, owner, now, _LEASE_SECONDS
        ):
            raise LeaseUnavailable("run lease is already held")
        try:
            await self._advance_owned(run_id, owner)
        finally:
            try:
                self.repository.release_lease(run_id, owner)
            except RepositoryError:
                # Do not retry release recursively: ownership remains fenced
                # by its TTL.  If the repository is writable again, record a
                # stable terminal classification while the old lease is live.
                try:
                    current = self.repository.get_run(run_id)
                    if current is not None and current.status not in TERMINAL_STATUSES:
                        self._fail_run(
                            current,
                            owner,
                            code="lease_release_failed",
                        )
                except (RepositoryError, RunnerError):
                    pass
        authoritative = self.repository.get_run(run_id)
        if authoritative is None:
            raise RunNotFound(run_id)
        return authoritative

    async def run_until_blocked(self, run_id: str) -> AgentRunSnapshot:
        while True:
            run = self.repository.get_run(run_id)
            if run is None:
                raise RunNotFound(run_id)
            if run.status in TERMINAL_STATUSES | {"paused", "awaiting_human"}:
                return run
            previous_version = run.version
            run = await self.advance_once(run_id)
            if run.version == previous_version:
                raise RunnerStalled("advance_once committed no event")

    def request_pause(self, run_id: str) -> AgentRunSnapshot:
        run = self.repository.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        if run.status in TERMINAL_STATUSES or run.status == "paused":
            return run
        if run.pause_requested:
            return run
        return self._append_command(
            run_id,
            event_type="run.pause_requested",
            summary="Run pause requested.",
            step_prefix="pause",
            payload={"reason": "user_requested"},
        )

    def request_cancel(self, run_id: str) -> AgentRunSnapshot:
        run = self.repository.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        if run.status in TERMINAL_STATUSES:
            return run
        if run.cancel_requested:
            return run
        return self._append_command(
            run_id,
            event_type="run.cancel_requested",
            summary="Run cancellation requested.",
            step_prefix="cancel",
            payload={"reason": "user_requested"},
        )

    async def resume(self, run_id: str) -> AgentRunSnapshot:
        run = self.repository.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        if run.status != "paused":
            return run
        return self._append_command(
            run_id,
            event_type="run.resumed",
            summary="Run resumed.",
            step_prefix="resume",
            payload={"reason": "user_requested"},
        )

    def resolve_checkpoint(
        self,
        run_id: str,
        checkpoint_id: str,
        resolution: str,
    ) -> AgentRunSnapshot:
        if resolution not in CHECKPOINT_RESOLUTIONS:
            raise ValueError("checkpoint resolution is not allowed")
        run = self.repository.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        checkpoint = run.open_checkpoint
        if (
            run.status != "awaiting_human"
            or checkpoint is None
            or checkpoint.checkpoint_id != checkpoint_id
        ):
            raise ValueError("checkpoint identity is invalid")
        if resolution not in checkpoint.allowed_resolutions:
            raise ValueError("checkpoint resolution is not allowed")
        terminal_resolution = resolution == "end_run_for_manual_review" or (
            checkpoint.kind == "final_review" and resolution == "enter_manual_review"
        )
        has_errors = False
        try:
            document = self._document_or_restore(run)
            resolution_facts = self._resolution_facts(run, resolution)
        except DocumentUnavailable:
            return self._append_command(
                run_id,
                event_type="run.failed",
                summary="Run failed safely.",
                step_prefix="fatal",
                payload={
                    "reason": "artifact_or_document_unavailable",
                    "code": "artifact_or_document_unavailable",
                },
            )
        if resolution == "retry_selected_within_budget":
            retryable_ids = resolution_facts["retryable_ids"]
            consumed = self.repository.count_provider_call_reservations(run_id)
            required = len(retryable_ids) * run.constraints.candidate_count
            if not retryable_ids or consumed + required > run.budget.max_provider_calls:
                raise ValueError("checkpoint retry is not available within budget")
        if terminal_resolution:
            by_id = {segment.seg_id: segment for segment in document.segments}
            has_errors = any(
                segment_id not in by_id or by_id[segment_id].status != "done"
                for segment_id in run.constraints.authorized_editable_ids
            )
        return self._append_command(
            run_id,
            event_type="checkpoint.resolved",
            summary="Human checkpoint resolved.",
            step_prefix="checkpoint",
            payload={
                "checkpoint_id": checkpoint_id,
                "resolution": resolution,
                "has_errors": has_errors,
                "reason": "manual_review_handoff" if terminal_resolution else "human_resolution",
                "facts": resolution_facts,
            },
        )


__all__ = [
    "CHECKPOINT_RESOLUTIONS",
    "TERMINAL_STATUSES",
    "AgentRunner",
    "DurableProviderCallGate",
    "DocumentUnavailable",
    "LeaseUnavailable",
    "RunnerError",
    "RunnerStalled",
]
