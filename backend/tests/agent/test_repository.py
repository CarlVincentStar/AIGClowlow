from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.agent.repository import AgentRepository, ConcurrentUpdate, DuplicateRun, DuplicateToolCall


UTC = timezone.utc


def make_run(run_id="run-1", doc_id="doc-1", **overrides):
    values = {
        "run_id": run_id,
        "doc_id": doc_id,
        "goal": "polish safely",
        "constraints": {"language": "zh", "strength": "standard", "authorized_editable_ids": [1]},
        "budget": {"max_provider_calls": 3},
        "planner": "deterministic",
        "created_at": datetime(2026, 8, 23, tzinfo=UTC),
        "updated_at": datetime(2026, 8, 23, tzinfo=UTC),
    }
    values.update(overrides)
    return AgentRunSnapshot(**values)


def event(run_id="run-1", sequence=1, event_type="run.created", *, key=None, payload=None, created_at=None):
    return AgentEvent(
        run_id=run_id,
        sequence=sequence,
        step_id=f"step-{sequence}",
        event_type=event_type,
        summary=event_type,
        payload=payload or {},
        idempotency_key=key,
        created_at=created_at or datetime(2026, 8, 23, 12, sequence, tzinfo=UTC),
    )


def setup_repo(tmp_path):
    repo = AgentRepository(tmp_path / "agent.sqlite3")
    repo.initialize()
    repo.create_run(make_run())
    return repo


def append_lifecycle(repo):
    repo.append_event(event(), expected_version=0)
    repo.append_event(event(sequence=2, event_type="plan.proposed"), expected_version=1)
    repo.append_event(event(sequence=3, event_type="policy.approved"), expected_version=2)


def test_repository_persists_snapshot_and_ordered_events(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    reopened = AgentRepository(tmp_path / "agent.sqlite3")
    assert reopened.get_run("run-1").last_sequence == 1
    assert [item.sequence for item in reopened.list_events("run-1")] == [1]


def test_initialize_creates_exact_schema_foreign_keys_and_wal(tmp_path):
    path = tmp_path / "agent.sqlite3"
    repo = AgentRepository(path)
    repo.initialize()
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("select name from sqlite_master where type='table'")}
        assert {"agent_runs", "agent_events", "agent_checkpoints"} <= tables
        indexes = {row[1] for row in connection.execute("pragma index_list(agent_runs)")}
        assert "idx_agent_runs_doc_status" in indexes
        assert connection.execute("pragma foreign_key_list(agent_events)").fetchone()[2] == "agent_runs"
        assert connection.execute("pragma journal_mode").fetchone()[0].lower() == "wal"
        run_columns = [row[1] for row in connection.execute("pragma table_info(agent_runs)")]
        assert run_columns == ["run_id", "doc_id", "status", "version", "last_sequence", "snapshot_json", "created_at", "updated_at", "lease_owner", "lease_expires_at", "heartbeat_at"]


def test_create_run_duplicate_is_stable_and_non_leaking(tmp_path):
    repo = setup_repo(tmp_path)
    with pytest.raises(DuplicateRun) as caught:
        repo.create_run(make_run(goal="do not expose this secret"))
    assert "do not expose" not in str(caught.value)


def test_append_reduces_state_and_redacts_payload(tmp_path):
    repo = setup_repo(tmp_path)
    snapshot = repo.append_event(
        event(payload={"facts": {"progress": True, "provider_calls": 1}, "api_key": "super-secret-token"}),
        expected_version=0,
    )
    assert snapshot.status == "planning"
    assert snapshot.version == 1
    stored = repo.list_events("run-1")[0]
    assert stored.payload["api_key"] == "[REDACTED]"
    assert stored.redaction_status == "redacted"
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        raw = connection.execute("select event_json from agent_events").fetchone()[0]
        assert "super-secret-token" not in raw


def test_append_rejects_stale_version_without_writing(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    with pytest.raises(ConcurrentUpdate):
        repo.append_event(event(sequence=2, event_type="plan.proposed"), expected_version=0)
    assert repo.get_run("run-1").last_sequence == 1
    assert len(repo.list_events("run-1")) == 1


def test_duplicate_idempotency_key_maps_to_stable_exception_without_secret(tmp_path):
    repo = setup_repo(tmp_path)
    append_lifecycle(repo)
    started = event(sequence=4, event_type="tool.started", key="secret-side-effect-key")
    repo.append_event(started, expected_version=3)
    with pytest.raises(DuplicateToolCall) as caught:
        repo.append_event(started.model_copy(update={"sequence": 5}), expected_version=4)
    assert "secret-side-effect-key" not in str(caught.value)


def test_duplicate_sequence_maps_to_concurrent_update_and_null_keys_are_allowed(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    with pytest.raises(ConcurrentUpdate):
        repo.append_event(event(sequence=1), expected_version=1)
    with pytest.raises(ConcurrentUpdate):
        repo.append_event(event(sequence=2, event_type="plan.proposed"), expected_version=0)


def test_same_idempotency_key_is_allowed_across_runs(tmp_path):
    repo = setup_repo(tmp_path)
    repo.create_run(make_run("run-2", "doc-2"))
    repo.append_event(event(key="same-key"), expected_version=0)
    repo.append_event(event(run_id="run-2", key="same-key"), expected_version=0)


def test_invalid_event_rolls_back_event_and_snapshot(tmp_path):
    repo = setup_repo(tmp_path)
    with pytest.raises(Exception):
        repo.append_event(event(event_type="not.allowed", payload={"token": "rollback-secret"}), expected_version=0)
    assert repo.get_run("run-1").version == 0
    assert repo.list_events("run-1") == []
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        assert connection.execute("select count(*) from agent_events").fetchone()[0] == 0


def test_checkpoint_request_and_resolve_are_transactional(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    requested = repo.append_event(
        event(sequence=2, event_type="checkpoint.requested", payload={"checkpoint_id": "cp-1", "kind": "review", "reason": "Need review", "allowed_resolutions": ["approve", "reject"], "details": {"safe": True}}),
        expected_version=1,
    )
    assert requested.open_checkpoint.checkpoint_id == "cp-1"
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        row = connection.execute("select checkpoint_json, resolved_at from agent_checkpoints where checkpoint_id='cp-1'").fetchone()
        assert json.loads(row[0])["checkpoint_id"] == "cp-1"
        assert row[1] is None
    resolved = repo.append_event(
        event(sequence=3, event_type="checkpoint.resolved", payload={"checkpoint_id": "cp-1", "resolution": "approve"}),
        expected_version=2,
    )
    assert resolved.open_checkpoint is None
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        row = connection.execute("select checkpoint_json, resolved_at from agent_checkpoints where checkpoint_id='cp-1'").fetchone()
        assert json.loads(row[0])["resolved_as"] == "approve"
        assert row[1]


def test_checkpoint_identity_mismatch_rolls_back(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    repo.append_event(event(sequence=2, event_type="checkpoint.requested", payload={"checkpoint_id": "cp-1", "kind": "review", "reason": "Need review", "allowed_resolutions": ["approve"]}), expected_version=1)
    with pytest.raises(Exception):
        repo.append_event(event(sequence=3, event_type="checkpoint.resolved", payload={"checkpoint_id": "other", "resolution": "approve"}), expected_version=2)
    assert repo.get_run("run-1").version == 2
    assert len(repo.list_events("run-1")) == 2


def test_list_events_validates_bounds_and_after_is_exclusive(tmp_path):
    repo = setup_repo(tmp_path)
    append_lifecycle(repo)
    assert [item.sequence for item in repo.list_events("run-1", after=1, limit=2)] == [2, 3]
    for kwargs in ({"after": -1}, {"limit": 0}, {"limit": 1001}):
        with pytest.raises(ValueError):
            repo.list_events("run-1", **kwargs)


def test_leases_exclude_second_worker_renew_and_takeover_without_version_change(tmp_path):
    repo = setup_repo(tmp_path)
    now = datetime(2026, 8, 23, tzinfo=UTC)
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    assert not repo.acquire_lease("run-1", "worker-b", now, ttl_seconds=30)
    assert repo.acquire_lease("run-1", "worker-a", now + timedelta(seconds=5), ttl_seconds=30)
    assert repo.acquire_lease("run-1", "worker-b", now + timedelta(seconds=36), ttl_seconds=30)
    assert repo.get_run("run-1").lease_owner == "worker-b"
    assert repo.get_run("run-1").version == 0


def test_heartbeat_requires_current_live_owner_and_release_matches_owner(tmp_path):
    repo = setup_repo(tmp_path)
    now = datetime(2026, 8, 23, tzinfo=UTC)
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    assert repo.heartbeat("run-1", "worker-a", now + timedelta(seconds=10), ttl_seconds=30)
    assert not repo.heartbeat("run-1", "worker-b", now + timedelta(seconds=10), ttl_seconds=30)
    assert not repo.heartbeat("run-1", "worker-a", now + timedelta(seconds=41), ttl_seconds=30)
    repo.release_lease("run-1", "worker-b")
    assert repo.get_run("run-1").lease_owner == "worker-a"
    repo.release_lease("run-1", "worker-a")
    assert repo.get_run("run-1").lease_owner is None


def test_get_run_overlays_authoritative_lease_columns(tmp_path):
    repo = setup_repo(tmp_path)
    now = datetime(2026, 8, 23, tzinfo=UTC)
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        snapshot = json.loads(connection.execute("select snapshot_json from agent_runs").fetchone()[0])
        assert snapshot.get("lease_owner") is None
    run = repo.get_run("run-1")
    assert run.lease_owner == "worker-a"
    assert run.lease_expires_at == now + timedelta(seconds=30)


def test_active_query_returns_newest_nonterminal_run_and_stale_ordering(tmp_path):
    repo = setup_repo(tmp_path)
    repo.create_run(make_run("run-2", "doc-1"))
    repo.create_run(make_run("run-3", "doc-2"))
    now = datetime(2026, 8, 23, tzinfo=UTC)
    repo.acquire_lease("run-1", "a", now, ttl_seconds=1)
    repo.acquire_lease("run-2", "b", now, ttl_seconds=1)
    repo.acquire_lease("run-3", "c", now, ttl_seconds=30)
    assert repo.find_active_run_for_document("doc-1").run_id == "run-2"
    assert [run.run_id for run in repo.list_stale_active_runs(now + timedelta(seconds=2))] == ["run-1", "run-2"]


def test_active_query_excludes_terminal_runs_and_never_leased_work(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    repo.append_event(event(sequence=2, event_type="run.completed"), expected_version=1)
    repo.create_run(make_run("run-2", "doc-1"))
    assert repo.find_active_run_for_document("doc-1").run_id == "run-2"
    assert repo.list_stale_active_runs(datetime(2026, 8, 24, tzinfo=UTC)) == []


def test_delete_run_links_cascades_events_and_checkpoints(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    repo.append_event(event(sequence=2, event_type="checkpoint.requested", payload={"checkpoint_id": "cp-1", "kind": "review", "reason": "Need review", "allowed_resolutions": ["approve"]}), expected_version=1)
    assert repo.delete_run_links_for_document("doc-1") == 1
    assert repo.get_run("run-1") is None
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        assert connection.execute("select count(*) from agent_events").fetchone()[0] == 0
        assert connection.execute("select count(*) from agent_checkpoints").fetchone()[0] == 0


def test_cleanup_deletes_only_old_terminal_runs(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    repo.append_event(event(sequence=2, event_type="run.completed", created_at=datetime(2026, 8, 23, 12, 2, tzinfo=UTC)), expected_version=1)
    repo.create_run(make_run("run-2", "doc-2", updated_at=datetime(2026, 8, 23, tzinfo=UTC)))
    assert repo.cleanup_audit_before(datetime(2026, 8, 24, tzinfo=UTC)) == 1
    assert repo.get_run("run-1") is None
    assert repo.get_run("run-2") is not None


@pytest.mark.parametrize("method,args", [
    ("acquire_lease", ("run-1", "", datetime(2026, 8, 23, tzinfo=UTC), 30)),
    ("heartbeat", ("run-1", "worker", datetime(2026, 8, 23, tzinfo=UTC), 0)),
])
def test_lease_inputs_require_aware_time_positive_bounded_ttl_and_owner(tmp_path, method, args):
    repo = setup_repo(tmp_path)
    with pytest.raises(ValueError):
        getattr(repo, method)(*args)
    with pytest.raises(ValueError):
        getattr(repo, method)(args[0], args[1], datetime(2026, 8, 23), 30 if method == "acquire_lease" else 30)
