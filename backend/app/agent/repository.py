from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .domain import AgentEvent, AgentRunSnapshot
from .redaction import redact_event_payload
from .reducer import reduce_event


class RepositoryError(Exception):
    """Base class for bounded repository errors."""


class RunNotFound(RepositoryError):
    """The requested run does not exist."""


class DuplicateRun(RepositoryError):
    """A run identifier is already persisted."""


class ActiveRunConflict(RepositoryError):
    """A document already has an active run."""


class ConcurrentUpdate(RepositoryError):
    """An optimistic version or event sequence conflict occurred."""


class DuplicateToolCall(RepositoryError):
    """An idempotency key was already used for this run."""


class LeaseLost(RepositoryError):
    """The caller no longer owns a live run lease."""


class InvalidEventTime(RepositoryError):
    """An event timestamp cannot be applied to the stored run timeline."""


class ProviderReservationRejected(RepositoryError):
    """A provider call failed the durable pre-call authority gate."""


class ProviderReservationBudgetExhausted(ProviderReservationRejected):
    """No durable provider-call allowance remains."""


class ProviderReservationCancelled(ProviderReservationRejected):
    """Cancellation was observed at the durable pre-call boundary."""


class PlannerReservationRejected(RepositoryError):
    """A planner call failed the durable pre-call authority gate."""


class PlannerReservationBudgetExhausted(PlannerReservationRejected):
    """No durable planner-call allowance remains."""


class PlannerReservationCancelled(PlannerReservationRejected):
    """Cancellation was observed at the durable planner-call boundary."""


_TERMINAL = {"completed", "completed_with_errors", "cancelled", "failed"}
_MAX_TTL_SECONDS = 7 * 24 * 60 * 60
_MAX_OWNER_LENGTH = 128
# Event timestamps may lead the operational commit clock by at most five minutes.
_MAX_EVENT_FUTURE_SKEW = timedelta(minutes=5)


def _utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value, name="timestamp").isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    return _utc(parsed, name="stored timestamp")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _snapshot_json(snapshot: AgentRunSnapshot) -> str:
    return _json(snapshot.model_dump(mode="json"))


class AgentRepository:
    def __init__(self, path: str | Path, clock: Callable[[], datetime] | None = None):
        self.path = Path(path)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if not callable(self._clock):
            raise ValueError("clock must be callable")

    def _commit_time(self) -> datetime:
        return _utc(self._clock(), name="repository clock")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")
            yield connection
        except (sqlite3.Error, OSError):
            # Repository callers receive a stable classification only.  Raw
            # SQLite messages can contain paths, SQL fragments, or values.
            raise RepositoryError("repository operation failed") from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except (sqlite3.Error, OSError):
                    raise RepositoryError("repository operation failed") from None

    def initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_runs (
                  run_id TEXT PRIMARY KEY,
                  doc_id TEXT NOT NULL,
                  status TEXT NOT NULL,
                  version INTEGER NOT NULL,
                  last_sequence INTEGER NOT NULL,
                  snapshot_json TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  lease_owner TEXT,
                  lease_expires_at TEXT,
                  heartbeat_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_runs_doc_status
                  ON agent_runs(doc_id, status);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_runs_doc_active
                  ON agent_runs(doc_id)
                  WHERE status IN ('queued', 'planning', 'executing', 'awaiting_human', 'paused');
                CREATE TABLE IF NOT EXISTS agent_events (
                  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                  run_id TEXT NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
                  sequence INTEGER NOT NULL,
                  event_type TEXT NOT NULL,
                  step_id TEXT NOT NULL,
                  idempotency_key TEXT,
                  event_json TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  UNIQUE(run_id, sequence),
                  UNIQUE(run_id, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS agent_checkpoints (
                  checkpoint_id TEXT PRIMARY KEY,
                  run_id TEXT NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
                  checkpoint_json TEXT NOT NULL,
                  resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_checkpoints_run_id
                  ON agent_checkpoints(run_id);
                CREATE TABLE IF NOT EXISTS agent_provider_call_reservations (
                  reservation_id TEXT PRIMARY KEY,
                  run_id TEXT NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
                  step_id TEXT NOT NULL,
                  lease_owner TEXT NOT NULL,
                  status TEXT NOT NULL CHECK(status IN ('pending', 'committed')),
                  reserved_at TEXT NOT NULL,
                  committed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_provider_calls_run_step
                  ON agent_provider_call_reservations(run_id, step_id, status);
                CREATE TABLE IF NOT EXISTS agent_planner_call_reservations (
                  reservation_id TEXT PRIMARY KEY,
                  run_id TEXT NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
                  step_id TEXT NOT NULL,
                  phase TEXT NOT NULL CHECK(phase IN ('initial', 'repair')),
                  lease_owner TEXT NOT NULL,
                  status TEXT NOT NULL CHECK(status IN ('pending', 'committed')),
                  reserved_at TEXT NOT NULL,
                  committed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_planner_calls_run_step
                  ON agent_planner_call_reservations(run_id, step_id, status);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_planner_calls_run_step_phase
                  ON agent_planner_call_reservations(run_id, step_id, phase);
                """
            )
            connection.commit()

    def create_run(self, snapshot: AgentRunSnapshot) -> None:
        snapshot = AgentRunSnapshot.model_validate(snapshot)
        commit_time = self._commit_time()
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute(
                    "SELECT 1 FROM agent_runs WHERE run_id = ?", (snapshot.run_id,)
                ).fetchone():
                    raise DuplicateRun("run could not be created")
                connection.execute(
                    """INSERT INTO agent_runs
                    (run_id, doc_id, status, version, last_sequence, snapshot_json,
                     created_at, updated_at, lease_owner, lease_expires_at, heartbeat_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        snapshot.run_id,
                        snapshot.doc_id,
                        snapshot.status,
                        snapshot.version,
                        snapshot.last_sequence,
                        _snapshot_json(snapshot),
                        _iso(snapshot.created_at),
                        _iso(commit_time),
                        snapshot.lease_owner,
                        _iso(snapshot.lease_expires_at) if snapshot.lease_expires_at else None,
                        _iso(snapshot.heartbeat_at) if snapshot.heartbeat_at else None,
                    ),
                )
                connection.commit()
            except (DuplicateRun, ActiveRunConflict):
                connection.rollback()
                raise
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                if "agent_runs.doc_id" in str(exc):
                    raise ActiveRunConflict("active run already exists") from exc
                raise DuplicateRun("run could not be created") from exc

    @staticmethod
    def _snapshot_from_row(row: sqlite3.Row) -> AgentRunSnapshot:
        values = json.loads(row["snapshot_json"])
        values.update(
            lease_owner=row["lease_owner"],
            lease_expires_at=_parse_iso(row["lease_expires_at"]),
            heartbeat_at=_parse_iso(row["heartbeat_at"]),
        )
        return AgentRunSnapshot.model_validate(values)

    def get_run(self, run_id: str) -> AgentRunSnapshot | None:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._snapshot_from_row(row) if row else None

    def list_events(self, run_id: str, after: int = 0, limit: int = 200) -> list[AgentEvent]:
        if type(after) is not int or after < 0:
            raise ValueError("after must be a nonnegative integer")
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT event_json FROM agent_events WHERE run_id = ? AND sequence > ? ORDER BY sequence ASC LIMIT ?",
                (run_id, after, limit),
            ).fetchall()
            return [AgentEvent.model_validate(json.loads(row["event_json"])) for row in rows]

    @staticmethod
    def _validated_redacted_event(event: AgentEvent) -> AgentEvent:
        payload, status = redact_event_payload(event.payload)
        return event.model_copy(update={"payload": payload, "redaction_status": status})

    @staticmethod
    def _checkpoint_row(connection: sqlite3.Connection, event: AgentEvent, snapshot: AgentRunSnapshot) -> None:
        if event.event_type == "checkpoint.requested":
            checkpoint = snapshot.open_checkpoint
            if checkpoint is None:
                raise RepositoryError("checkpoint request was not applied")
            try:
                connection.execute(
                    "INSERT INTO agent_checkpoints (checkpoint_id, run_id, checkpoint_json, resolved_at) VALUES (?, ?, ?, NULL)",
                    (checkpoint.checkpoint_id, event.run_id, _json(checkpoint.model_dump(mode="json"))),
                )
            except sqlite3.IntegrityError as exc:
                raise RepositoryError("checkpoint already exists") from exc
        elif event.event_type == "checkpoint.resolved":
            checkpoint_id = event.payload.get("checkpoint_id")
            if not isinstance(checkpoint_id, str):
                raise RepositoryError("checkpoint identity is invalid")
            row = connection.execute(
                "SELECT checkpoint_json, run_id, resolved_at FROM agent_checkpoints WHERE checkpoint_id = ?",
                (checkpoint_id,),
            ).fetchone()
            if row is None or row["run_id"] != event.run_id or row["resolved_at"] is not None:
                raise RepositoryError("checkpoint identity is invalid")
            previous = json.loads(row["checkpoint_json"])
            resolution = event.payload.get("resolution")
            previous["resolved_as"] = resolution
            connection.execute(
                "UPDATE agent_checkpoints SET checkpoint_json = ?, resolved_at = ? WHERE checkpoint_id = ? AND run_id = ?",
                (_json(previous), _iso(event.created_at), checkpoint_id, event.run_id),
            )

    def append_event(self, event: AgentEvent, expected_version: int) -> AgentRunSnapshot:
        return self._append_event(event, expected_version)

    def append_event_guarded(
        self,
        event: AgentEvent,
        expected_version: int,
        owner: str,
        now: datetime,
    ) -> AgentRunSnapshot:
        owner, now, _ = self._lease_args(owner, now, 1)
        return self._append_event(event, expected_version, lease_owner=owner, lease_now=now)

    def append_tool_outcome_guarded(
        self,
        event: AgentEvent,
        expected_version: int,
        owner: str,
        now: datetime,
    ) -> AgentRunSnapshot:
        """Commit one tool outcome and its provider reservations atomically.

        Reservations are a durable consumed-attempt ledger.  The reducer's
        ``usage.provider_calls`` remains event-derived; finalizing only changes
        reservation status, so committed usage is never added twice.
        """

        owner, now, _ = self._lease_args(owner, now, 1)
        return self._append_event(
            event,
            expected_version,
            lease_owner=owner,
            lease_now=now,
            finalize_provider_reservations=True,
        )

    def append_planner_outcome_guarded(
        self,
        event: AgentEvent,
        expected_version: int,
        owner: str,
        now: datetime,
    ) -> AgentRunSnapshot:
        """Commit a planner outcome and its durable attempts atomically."""

        owner, now, _ = self._lease_args(owner, now, 1)
        return self._append_event(
            event,
            expected_version,
            lease_owner=owner,
            lease_now=now,
            finalize_planner_reservations=True,
        )

    def append_run_terminal_guarded(
        self,
        event: AgentEvent,
        expected_version: int,
        owner: str,
        now: datetime,
    ) -> AgentRunSnapshot:
        """Commit run.failed and reconcile every pending durable attempt."""

        owner, now, _ = self._lease_args(owner, now, 1)
        return self._append_event(
            event,
            expected_version,
            lease_owner=owner,
            lease_now=now,
            finalize_run_reservations=True,
        )

    def _append_event(
        self,
        event: AgentEvent,
        expected_version: int,
        *,
        lease_owner: str | None = None,
        lease_now: datetime | None = None,
        finalize_provider_reservations: bool = False,
        finalize_planner_reservations: bool = False,
        finalize_run_reservations: bool = False,
    ) -> AgentRunSnapshot:
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("expected_version must be a nonnegative integer")
        sanitized = self._validated_redacted_event(AgentEvent.model_validate(event))
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                commit_time = self._commit_time()
                row = connection.execute("SELECT * FROM agent_runs WHERE run_id = ?", (sanitized.run_id,)).fetchone()
                if row is None:
                    raise RunNotFound("run not found")
                snapshot = self._snapshot_from_row(row)
                if lease_owner is not None:
                    expiry = _parse_iso(row["lease_expires_at"])
                    effective_now = max(lease_now, commit_time)
                    if (
                        row["lease_owner"] != lease_owner
                        or expiry is None
                        or expiry <= effective_now
                    ):
                        raise LeaseLost("run lease is no longer held")
                if snapshot.version != expected_version:
                    raise ConcurrentUpdate("run version is stale")
                if sanitized.sequence != snapshot.last_sequence + 1:
                    raise ConcurrentUpdate("event sequence is stale")
                if (
                    sanitized.created_at < snapshot.updated_at
                    or sanitized.created_at > commit_time + _MAX_EVENT_FUTURE_SKEW
                ):
                    raise InvalidEventTime("event timestamp is outside the run timeline")
                if sanitized.idempotency_key is not None:
                    existing = connection.execute(
                        "SELECT 1 FROM agent_events WHERE run_id = ? AND idempotency_key = ?",
                        (sanitized.run_id, sanitized.idempotency_key),
                    ).fetchone()
                    if existing:
                        raise DuplicateToolCall("tool call already recorded")
                if finalize_provider_reservations:
                    if sanitized.event_type not in {"tool.completed", "tool.failed"}:
                        raise RepositoryError("provider reservations require a tool outcome")
                    pending_calls = connection.execute(
                        """SELECT COUNT(*) FROM agent_provider_call_reservations
                        WHERE run_id = ? AND step_id = ? AND status = 'pending'""",
                        (sanitized.run_id, sanitized.step_id),
                    ).fetchone()[0]
                    event_calls = sanitized.payload.get("provider_calls")
                    if type(event_calls) is not int or event_calls != pending_calls:
                        raise RepositoryError("provider reservation count is inconsistent")
                if finalize_planner_reservations:
                    if sanitized.event_type not in {
                        "plan.proposed",
                        "checkpoint.requested",
                        "run.paused",
                        "run.cancelled",
                    }:
                        raise RepositoryError(
                            "planner reservations require a planner outcome"
                        )
                    pending_planner_calls = connection.execute(
                        """SELECT COUNT(*) FROM agent_planner_call_reservations
                        WHERE run_id = ? AND step_id = ? AND status = 'pending'""",
                        (sanitized.run_id, sanitized.step_id),
                    ).fetchone()[0]
                    event_planner_calls = sanitized.payload.get("planner_calls")
                    if (
                        type(event_planner_calls) is not int
                        or event_planner_calls != pending_planner_calls
                        or pending_planner_calls not in {1, 2}
                    ):
                        raise RepositoryError(
                            "planner reservation count is inconsistent"
                        )
                if finalize_run_reservations:
                    if sanitized.event_type != "run.failed":
                        raise RepositoryError(
                            "run reservation reconciliation requires run.failed"
                        )
                    pending_run_provider_calls = connection.execute(
                        """SELECT COUNT(*) FROM agent_provider_call_reservations
                        WHERE run_id = ? AND status = 'pending'""",
                        (sanitized.run_id,),
                    ).fetchone()[0]
                    pending_run_planner_calls = connection.execute(
                        """SELECT COUNT(*) FROM agent_planner_call_reservations
                        WHERE run_id = ? AND status = 'pending'""",
                        (sanitized.run_id,),
                    ).fetchone()[0]
                    event_run_provider_calls = sanitized.payload.get(
                        "provider_calls"
                    )
                    event_run_planner_calls = sanitized.payload.get(
                        "planner_calls"
                    )
                    if (
                        type(event_run_provider_calls) is not int
                        or event_run_provider_calls != pending_run_provider_calls
                        or type(event_run_planner_calls) is not int
                        or event_run_planner_calls != pending_run_planner_calls
                    ):
                        raise RepositoryError(
                            "run reservation count is inconsistent"
                        )
                new_snapshot = reduce_event(snapshot, sanitized)
                self._checkpoint_row(connection, sanitized, new_snapshot)
                connection.execute(
                    """INSERT INTO agent_events
                    (run_id, sequence, event_type, step_id, idempotency_key, event_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        sanitized.run_id,
                        sanitized.sequence,
                        sanitized.event_type,
                        sanitized.step_id,
                        sanitized.idempotency_key,
                        _json(sanitized.model_dump(mode="json")),
                        _iso(sanitized.created_at),
                    ),
                )
                connection.execute(
                    """UPDATE agent_runs SET status = ?, version = ?, last_sequence = ?, snapshot_json = ?,
                    updated_at = ? WHERE run_id = ?""",
                    (
                        new_snapshot.status,
                        new_snapshot.version,
                        new_snapshot.last_sequence,
                        _snapshot_json(new_snapshot),
                        _iso(commit_time),
                        sanitized.run_id,
                    ),
                )
                if finalize_provider_reservations:
                    connection.execute(
                        """UPDATE agent_provider_call_reservations
                        SET status = 'committed', committed_at = ?
                        WHERE run_id = ? AND step_id = ? AND status = 'pending'""",
                        (_iso(commit_time), sanitized.run_id, sanitized.step_id),
                    )
                if finalize_planner_reservations:
                    connection.execute(
                        """UPDATE agent_planner_call_reservations
                        SET status = 'committed', committed_at = ?
                        WHERE run_id = ? AND step_id = ? AND status = 'pending'""",
                        (_iso(commit_time), sanitized.run_id, sanitized.step_id),
                    )
                if finalize_run_reservations:
                    connection.execute(
                        """UPDATE agent_provider_call_reservations
                        SET status = 'committed', committed_at = ?
                        WHERE run_id = ? AND status = 'pending'""",
                        (_iso(commit_time), sanitized.run_id),
                    )
                    connection.execute(
                        """UPDATE agent_planner_call_reservations
                        SET status = 'committed', committed_at = ?
                        WHERE run_id = ? AND status = 'pending'""",
                        (_iso(commit_time), sanitized.run_id),
                    )
                result = new_snapshot
                connection.commit()
                return result
            except (ConcurrentUpdate, DuplicateToolCall, RunNotFound, RepositoryError):
                connection.rollback()
                raise
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                if "idempotency" in str(exc).lower():
                    raise DuplicateToolCall("tool call already recorded") from exc
                raise ConcurrentUpdate("event conflicts with stored state") from exc
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _bounded_storage_id(value: str, *, name: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
            raise ValueError(f"{name} must be nonblank and bounded")
        return value.strip()

    def has_idempotency_key(self, run_id: str, idempotency_key: str) -> bool:
        run_id = self._bounded_storage_id(run_id, name="run_id")
        idempotency_key = self._bounded_storage_id(
            idempotency_key, name="idempotency_key"
        )
        with self._connection() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM agent_events WHERE run_id = ? AND idempotency_key = ?",
                    (run_id, idempotency_key),
                ).fetchone()
                is not None
            )

    def count_provider_call_reservations(
        self, run_id: str, *, step_id: str | None = None, pending_only: bool = False
    ) -> int:
        run_id = self._bounded_storage_id(run_id, name="run_id")
        clauses = ["run_id = ?"]
        parameters: list[str] = [run_id]
        if step_id is not None:
            clauses.append("step_id = ?")
            parameters.append(self._bounded_storage_id(step_id, name="step_id"))
        if pending_only:
            clauses.append("status = 'pending'")
        with self._connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM agent_provider_call_reservations WHERE "
                    + " AND ".join(clauses),
                    parameters,
                ).fetchone()[0]
            )

    def reserve_provider_call(
        self,
        run_id: str,
        owner: str,
        step_id: str,
        reservation_id: str,
        now: datetime,
    ) -> int:
        """Atomically authorize and consume one real provider attempt.

        The reservation row is never deleted during a run.  Its total count is
        therefore the crash-safe provider-call budget authority, while the
        event-derived snapshot records only finalized tool-step usage.
        """

        run_id = self._bounded_storage_id(run_id, name="run_id")
        step_id = self._bounded_storage_id(step_id, name="step_id")
        reservation_id = self._bounded_storage_id(
            reservation_id, name="reservation_id"
        )
        owner, now, _ = self._lease_args(owner, now, 1)
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                commit_time = self._commit_time()
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                if row is None:
                    raise RunNotFound("run not found")
                snapshot = self._snapshot_from_row(row)
                expiry = _parse_iso(row["lease_expires_at"])
                effective_now = max(now, commit_time)
                if (
                    row["lease_owner"] != owner
                    or expiry is None
                    or expiry <= effective_now
                ):
                    raise LeaseLost("run lease is no longer held")
                if snapshot.cancel_requested:
                    raise ProviderReservationCancelled(
                        "provider call cancelled"
                    )
                if (
                    snapshot.status != "executing"
                    or snapshot.current_step_id != step_id
                    or snapshot.pause_requested
                    or snapshot.open_checkpoint is not None
                ):
                    raise ProviderReservationRejected(
                        "provider call is not authorized"
                    )
                reservation_counts = connection.execute(
                    """SELECT
                    SUM(CASE WHEN status = 'committed' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END)
                    FROM agent_provider_call_reservations WHERE run_id = ?""",
                    (run_id,),
                ).fetchone()
                committed = int(reservation_counts[0] or 0)
                pending = int(reservation_counts[1] or 0)
                # Preserve safety for a database upgraded from an earlier
                # snapshot that already contains committed usage but no ledger.
                # Pending rows have not reached the event-derived snapshot, so
                # they must be added after reconciling its committed baseline.
                consumed = max(committed, snapshot.usage.provider_calls) + pending
                if consumed >= snapshot.budget.max_provider_calls:
                    raise ProviderReservationBudgetExhausted(
                        "provider call budget exhausted"
                    )
                try:
                    connection.execute(
                        """INSERT INTO agent_provider_call_reservations
                        (reservation_id, run_id, step_id, lease_owner, status,
                         reserved_at, committed_at)
                        VALUES (?, ?, ?, ?, 'pending', ?, NULL)""",
                        (
                            reservation_id,
                            run_id,
                            step_id,
                            owner,
                            _iso(commit_time),
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ProviderReservationRejected(
                        "provider reservation already exists"
                    ) from exc
                connection.commit()
                return consumed + 1
            except (
                LeaseLost,
                ProviderReservationRejected,
                RunNotFound,
            ):
                connection.rollback()
                raise
            except Exception:
                connection.rollback()
                raise

    def count_planner_call_reservations(
        self, run_id: str, *, step_id: str | None = None, pending_only: bool = False
    ) -> int:
        run_id = self._bounded_storage_id(run_id, name="run_id")
        clauses = ["run_id = ?"]
        parameters: list[str] = [run_id]
        if step_id is not None:
            clauses.append("step_id = ?")
            parameters.append(self._bounded_storage_id(step_id, name="step_id"))
        if pending_only:
            clauses.append("status = 'pending'")
        with self._connection() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM agent_planner_call_reservations WHERE "
                    + " AND ".join(clauses),
                    parameters,
                ).fetchone()[0]
            )

    def get_pending_planner_step(self, run_id: str) -> str | None:
        run_id = self._bounded_storage_id(run_id, name="run_id")
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT DISTINCT step_id FROM agent_planner_call_reservations
                WHERE run_id = ? AND status = 'pending' ORDER BY step_id""",
                (run_id,),
            ).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise RepositoryError("planner reservation state is inconsistent")
        return str(rows[0]["step_id"])

    def next_planner_step_id(self, run_id: str, plan_revision: int) -> str:
        """Return a fresh ordered identity after every settled planner turn."""

        run_id = self._bounded_storage_id(run_id, name="run_id")
        if type(plan_revision) is not int or plan_revision < 0:
            raise ValueError("plan_revision must be a nonnegative integer")
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT DISTINCT step_id
                FROM agent_planner_call_reservations WHERE run_id = ?""",
                (run_id,),
            ).fetchall()
        highest_reserved_ordinal = 0
        for row in rows:
            step_id = str(row["step_id"])
            suffix = step_id.removeprefix("step-")
            if step_id.startswith("step-") and suffix.isdigit():
                highest_reserved_ordinal = max(
                    highest_reserved_ordinal, int(suffix)
                )
        return f"step-{max(plan_revision, highest_reserved_ordinal) + 1}"

    def reserve_planner_call(
        self,
        run_id: str,
        owner: str,
        step_id: str,
        reservation_id: str,
        phase: str,
        now: datetime,
    ) -> int:
        """Atomically authorize and consume one planner attempt."""

        run_id = self._bounded_storage_id(run_id, name="run_id")
        step_id = self._bounded_storage_id(step_id, name="step_id")
        reservation_id = self._bounded_storage_id(
            reservation_id, name="reservation_id"
        )
        if phase not in {"initial", "repair"}:
            raise ValueError("planner phase is invalid")
        owner, now, _ = self._lease_args(owner, now, 1)
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                commit_time = self._commit_time()
                row = connection.execute(
                    "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                if row is None:
                    raise RunNotFound("run not found")
                snapshot = self._snapshot_from_row(row)
                expiry = _parse_iso(row["lease_expires_at"])
                effective_now = max(now, commit_time)
                if (
                    row["lease_owner"] != owner
                    or expiry is None
                    or expiry <= effective_now
                ):
                    raise LeaseLost("run lease is no longer held")
                if snapshot.cancel_requested:
                    raise PlannerReservationCancelled("planner call cancelled")
                if (
                    snapshot.status != "planning"
                    or snapshot.pause_requested
                    or snapshot.open_checkpoint is not None
                ):
                    raise PlannerReservationRejected(
                        "planner call is not authorized"
                    )
                reservation_counts = connection.execute(
                    """SELECT
                    SUM(CASE WHEN status = 'committed' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END)
                    FROM agent_planner_call_reservations WHERE run_id = ?""",
                    (run_id,),
                ).fetchone()
                committed = int(reservation_counts[0] or 0)
                pending = int(reservation_counts[1] or 0)
                consumed = max(committed, snapshot.usage.planner_calls) + pending
                if consumed >= snapshot.budget.max_planner_calls:
                    raise PlannerReservationBudgetExhausted(
                        "planner call budget exhausted"
                    )
                try:
                    connection.execute(
                        """INSERT INTO agent_planner_call_reservations
                        (reservation_id, run_id, step_id, phase, lease_owner,
                         status, reserved_at, committed_at)
                        VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)""",
                        (
                            reservation_id,
                            run_id,
                            step_id,
                            phase,
                            owner,
                            _iso(commit_time),
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise PlannerReservationRejected(
                        "planner reservation already exists"
                    ) from exc
                connection.commit()
                return consumed + 1
            except (
                LeaseLost,
                PlannerReservationRejected,
                RunNotFound,
            ):
                connection.rollback()
                raise
            except Exception:
                connection.rollback()
                raise

    def find_active_run_for_document(self, doc_id: str) -> AgentRunSnapshot | None:
        with self._connection() as connection:
            row = connection.execute(
                """SELECT * FROM agent_runs WHERE doc_id = ? AND status NOT IN (?, ?, ?, ?)
                ORDER BY updated_at DESC, run_id DESC LIMIT 1""",
                (doc_id, *_TERMINAL),
            ).fetchone()
            return self._snapshot_from_row(row) if row else None

    @staticmethod
    def _lease_args(owner: str, now: datetime, ttl_seconds: int) -> tuple[str, datetime, int]:
        if not isinstance(owner, str) or not owner.strip() or len(owner.strip()) > _MAX_OWNER_LENGTH:
            raise ValueError("owner must be nonblank and bounded")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= _MAX_TTL_SECONDS:
            raise ValueError("ttl_seconds is out of bounds")
        return owner.strip(), _utc(now, name="now"), ttl_seconds

    def acquire_lease(self, run_id: str, owner: str, now: datetime, ttl_seconds: int) -> bool:
        owner, now, ttl_seconds = self._lease_args(owner, now, ttl_seconds)
        expires = now + timedelta(seconds=ttl_seconds)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT lease_owner, lease_expires_at, heartbeat_at FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                connection.rollback()
                return False
            existing_expiry = _parse_iso(row["lease_expires_at"])
            existing_heartbeat = _parse_iso(row["heartbeat_at"])
            if row["lease_owner"] == owner and existing_heartbeat is not None and now < existing_heartbeat:
                connection.rollback()
                return False
            available = row["lease_owner"] is None or existing_expiry is None or existing_expiry <= now or row["lease_owner"] == owner
            if available:
                connection.execute(
                    "UPDATE agent_runs SET lease_owner = ?, lease_expires_at = ?, heartbeat_at = ? WHERE run_id = ?",
                    (owner, _iso(expires), _iso(now), run_id),
                )
                connection.commit()
                return True
            connection.rollback()
            return False

    def heartbeat(self, run_id: str, owner: str, now: datetime, ttl_seconds: int) -> bool:
        owner, now, ttl_seconds = self._lease_args(owner, now, ttl_seconds)
        expires = now + timedelta(seconds=ttl_seconds)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT lease_owner, lease_expires_at, heartbeat_at FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
            existing_expiry = _parse_iso(row["lease_expires_at"]) if row else None
            if row is None or row["lease_owner"] != owner or existing_expiry is None or existing_expiry <= now:
                connection.rollback()
                return False
            existing_heartbeat = _parse_iso(row["heartbeat_at"])
            if existing_heartbeat is not None and now < existing_heartbeat:
                connection.rollback()
                return False
            connection.execute(
                "UPDATE agent_runs SET lease_expires_at = ?, heartbeat_at = ? WHERE run_id = ? AND lease_owner = ?",
                (_iso(expires), _iso(now), run_id, owner),
            )
            connection.commit()
            return True

    def commit_with_live_lease(
        self,
        run_id: str,
        owner: str,
        now: datetime,
        ttl_seconds: int,
        callback: Callable[[], Any],
    ) -> Any:
        """Run one external commit while lease takeover is transactionally blocked."""

        owner, now, ttl_seconds = self._lease_args(owner, now, ttl_seconds)
        if not callable(callback):
            raise ValueError("callback must be callable")
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                commit_time = self._commit_time()
                effective_now = max(now, commit_time)
                row = connection.execute(
                    """SELECT lease_owner, lease_expires_at, heartbeat_at
                    FROM agent_runs WHERE run_id = ?""",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise RunNotFound("run does not exist")
                expiry = _parse_iso(row["lease_expires_at"])
                heartbeat_at = _parse_iso(row["heartbeat_at"])
                if (
                    row["lease_owner"] != owner
                    or expiry is None
                    or expiry <= effective_now
                    or (
                        heartbeat_at is not None
                        and effective_now < heartbeat_at
                    )
                ):
                    raise LeaseLost("run lease is not live")
                result = callback()
                completed_at = max(effective_now, self._commit_time())
                updated = connection.execute(
                    """UPDATE agent_runs
                    SET lease_expires_at = ?, heartbeat_at = ?
                    WHERE run_id = ? AND lease_owner = ?""",
                    (
                        _iso(completed_at + timedelta(seconds=ttl_seconds)),
                        _iso(completed_at),
                        run_id,
                        owner,
                    ),
                )
                if updated.rowcount != 1:
                    raise LeaseLost("run lease is not live")
                connection.commit()
                return result
            except BaseException:
                connection.rollback()
                raise

    def release_lease(self, run_id: str, owner: str) -> None:
        if not isinstance(owner, str) or not owner.strip() or len(owner.strip()) > _MAX_OWNER_LENGTH:
            raise ValueError("owner must be nonblank and bounded")
        with self._connection() as connection:
            connection.execute(
                "UPDATE agent_runs SET lease_owner = NULL, lease_expires_at = NULL, heartbeat_at = NULL WHERE run_id = ? AND lease_owner = ?",
                (run_id, owner.strip()),
            )
            connection.commit()

    def list_stale_active_runs(self, now: datetime) -> list[AgentRunSnapshot]:
        now = _utc(now, name="now")
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM agent_runs WHERE status NOT IN (?, ?, ?, ?)
                AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
                ORDER BY lease_expires_at ASC, updated_at ASC, run_id ASC""",
                (*_TERMINAL, _iso(now)),
            ).fetchall()
            return [self._snapshot_from_row(row) for row in rows]

    def delete_run_links_for_document(self, doc_id: str) -> int:
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM agent_runs WHERE doc_id = ?", (doc_id,))
            connection.commit()
            return cursor.rowcount

    def cleanup_audit_before(self, cutoff: datetime) -> int:
        cutoff = _utc(cutoff, name="cutoff")
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM agent_runs WHERE status IN (?, ?, ?, ?) AND updated_at < ?",
                (*_TERMINAL, _iso(cutoff)),
            )
            connection.commit()
            return cursor.rowcount
