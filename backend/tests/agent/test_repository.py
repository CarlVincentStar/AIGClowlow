from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.agent.repository import (
    ActiveRunConflict,
    AgentRepository,
    ConcurrentUpdate,
    DuplicateRun,
    DuplicateToolCall,
    InvalidEventTime,
    LeaseLost,
    RepositoryError,
)
from app.agent.redaction import redact_event_payload


UTC = timezone.utc
COMMIT_TIME = datetime(2026, 8, 23, 12, 30, tzinfo=UTC)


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


def setup_repo(tmp_path, *, clock=lambda: COMMIT_TIME):
    repo = AgentRepository(tmp_path / "agent.sqlite3", clock=clock)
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


def test_repository_roundtrip_preserves_frozen_candidate_count(tmp_path):
    path = tmp_path / "agent.sqlite3"
    repo = AgentRepository(path)
    repo.initialize()
    repo.create_run(
        make_run(
            constraints={
                "language": "zh",
                "strength": "strong",
                "candidate_count": 2,
                "authorized_editable_ids": [1],
            }
        )
    )

    reopened = AgentRepository(path)
    restored = reopened.get_run("run-1")

    assert restored.constraints.candidate_count == 2


def test_initialize_creates_exact_schema_foreign_keys_and_wal(tmp_path):
    path = tmp_path / "agent.sqlite3"
    repo = AgentRepository(path)
    repo.initialize()
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("select name from sqlite_master where type='table'")}
        assert {
            "agent_runs",
            "agent_events",
            "agent_checkpoints",
            "agent_provider_call_reservations",
            "agent_planner_call_reservations",
        } <= tables
        indexes = {row[1] for row in connection.execute("pragma index_list(agent_runs)")}
        assert "idx_agent_runs_doc_status" in indexes
        checkpoint_indexes = {row[1] for row in connection.execute("pragma index_list(agent_checkpoints)")}
        assert "idx_agent_checkpoints_run_id" in checkpoint_indexes
        provider_indexes = {
            row[1]
            for row in connection.execute(
                "pragma index_list(agent_provider_call_reservations)"
            )
        }
        assert "idx_agent_provider_calls_run_step" in provider_indexes
        planner_indexes = {
            row[1]
            for row in connection.execute(
                "pragma index_list(agent_planner_call_reservations)"
            )
        }
        assert "idx_agent_planner_calls_run_step" in planner_indexes
        assert "idx_agent_planner_calls_run_step_phase" in planner_indexes
        assert connection.execute("pragma foreign_key_list(agent_events)").fetchone()[2] == "agent_runs"
        assert connection.execute(
            "pragma foreign_key_list(agent_provider_call_reservations)"
        ).fetchone()[2] == "agent_runs"
        assert connection.execute(
            "pragma foreign_key_list(agent_planner_call_reservations)"
        ).fetchone()[2] == "agent_runs"
        assert connection.execute("pragma journal_mode").fetchone()[0].lower() == "wal"
        run_columns = [row[1] for row in connection.execute("pragma table_info(agent_runs)")]
        assert run_columns == ["run_id", "doc_id", "status", "version", "last_sequence", "snapshot_json", "created_at", "updated_at", "lease_owner", "lease_expires_at", "heartbeat_at"]


def test_run_terminal_reservation_reconciliation_requires_exact_integer_counts(
    tmp_path,
):
    repo = setup_repo(tmp_path)
    assert repo.acquire_lease("run-1", "worker-a", COMMIT_TIME, ttl_seconds=30)

    with pytest.raises(RepositoryError):
        repo.append_run_terminal_guarded(
            event(
                event_type="run.failed",
                payload={"provider_calls": False, "planner_calls": False},
            ),
            expected_version=0,
            owner="worker-a",
            now=COMMIT_TIME,
        )

    assert repo.list_events("run-1") == []


def test_next_planner_step_advances_past_noncontiguous_legacy_step_ids(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(event(), expected_version=0)
    assert repo.acquire_lease("run-1", "worker-a", COMMIT_TIME, ttl_seconds=30)
    repo.reserve_planner_call(
        "run-1",
        "worker-a",
        "step-2",
        "legacy-planner-reservation",
        "initial",
        COMMIT_TIME,
    )
    current = repo.get_run("run-1")
    assert current is not None
    repo.append_planner_outcome_guarded(
        event(
            sequence=2,
            event_type="checkpoint.requested",
            payload={
                "checkpoint_id": "legacy-planner-checkpoint",
                "kind": "interrupted_planner_call",
                "reason": "Legacy planner attempt was interrupted.",
                "allowed_resolutions": ["end_run_for_manual_review"],
                "planner_calls": 1,
            },
        ),
        current.version,
        "worker-a",
        COMMIT_TIME,
    )

    assert repo.next_planner_step_id("run-1", plan_revision=0) == "step-3"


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


def test_event_database_removes_nested_and_textual_credentials(tmp_path):
    repo = setup_repo(tmp_path)
    secrets = {
        "password-secret",
        "nested-secret",
        "auth-secret",
        "header-secret",
        "json-secret",
        "json-token",
        "json-password",
        "json-secret-value",
        "basic-secret",
        "bearer-secret",
        "separator-secret",
    }
    repo.append_event(
        event(
            payload={
                "password": "password-secret",
                "credentials": {"value": "nested-secret"},
                "AuTh": {"value": "auth-secret"},
                "Request-Headers": {"X-Key": "header-secret"},
                "reason_summary": (
                    '{"api_key":"json-secret","TOKEN":"json-token",'
                    '"password":"json-password","secret":"json-secret-value"}'
                ),
                "expected_observation": (
                    "Authorization: Basic basic-secret; "
                    "AUTHORIZATION=Bearer bearer-secret"
                ),
                "case_separator": "Api-Key : separator-secret",
                "ordinary_reason": "Preserve the bounded document structure.",
                "token_count": 7,
                "raw_count": 2,
                "style_sample_configured": False,
            }
        ),
        expected_version=0,
    )

    stored = repo.list_events("run-1")[0]
    serialized = json.dumps(stored.model_dump(mode="json"), ensure_ascii=False)
    assert stored.redaction_status == "redacted"
    assert not any(secret in serialized for secret in secrets)
    assert stored.payload["ordinary_reason"] == (
        "Preserve the bounded document structure."
    )
    assert stored.payload["token_count"] == 7
    assert stored.payload["raw_count"] == 2
    assert stored.payload["style_sample_configured"] is False
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        raw = connection.execute("select event_json from agent_events").fetchone()[0]
    assert not any(secret in raw for secret in secrets)


def test_event_database_redacts_complete_credential_header_lines(tmp_path):
    repo = setup_repo(tmp_path)
    secrets = {
        "digest-secret",
        "aws-credential-secret",
        "aws-signature-secret",
        "negotiate-secret",
        "cookie-secret",
        "csrf-secret",
        "set-cookie-secret",
    }
    explanation = "Normal explanation remains, with commas; and semicolons."
    repo.append_event(
        event(
            payload={
                "reason_summary": (
                    'aUtHoRiZaTiOn: Digest username="u", '
                    'response="digest-secret"\r\n'
                    f"{explanation}\n"
                    "Proxy-Authorization = AWS4-HMAC-SHA256 "
                    "Credential=aws-credential-secret, "
                    "SignedHeaders=host;x-amz-date, "
                    "Signature=aws-signature-secret\n"
                    "AUTHORIZATION: Negotiate negotiate-secret\r\n"
                    "cOoKiE: session=cookie-secret; csrftoken=csrf-secret\n"
                    "Set-Cookie = session=set-cookie-secret; Path=/; HttpOnly"
                )
            }
        ),
        expected_version=0,
    )

    stored = repo.list_events("run-1")[0]
    summary = stored.payload["reason_summary"]
    assert stored.redaction_status == "redacted"
    assert not any(secret in summary for secret in secrets)
    assert explanation in summary
    assert "\r\n" in summary
    assert "\n" in summary
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        raw = connection.execute("select event_json from agent_events").fetchone()[0]
    assert not any(secret in raw for secret in secrets)


def test_credential_headers_are_redacted_when_prefixed_by_prose_or_bullets(tmp_path):
    repo = setup_repo(tmp_path)
    explanation = "The next line is ordinary explanatory text."
    repo.append_event(
        event(
            payload={
                "reason_summary": (
                    "Diagnostic note Authorization: Digest username=\"u\", "
                    "response=\"inline-digest-secret\"\r\n"
                    f"{explanation}\n"
                    "- pRoXy-AuThOrIzAtIoN: AWS4-HMAC-SHA256 "
                    "Credential=inline-aws-secret, Signature=inline-signature-secret\n"
                    "Observed Cookie: session=inline-cookie-secret; "
                    "csrftoken=inline-csrf-secret"
                )
            }
        ),
        expected_version=0,
    )

    summary = repo.list_events("run-1")[0].payload["reason_summary"]
    for secret in (
        "inline-digest-secret",
        "inline-aws-secret",
        "inline-signature-secret",
        "inline-cookie-secret",
        "inline-csrf-secret",
    ):
        assert secret not in summary
    assert "Diagnostic note " in summary
    assert "- " in summary
    assert "Observed " in summary
    assert explanation in summary


def test_quoted_unknown_scheme_headers_are_redacted_once_and_persist_safely(
    tmp_path,
):
    repo = setup_repo(tmp_path)
    secrets = {"digest-secret", "token-secret"}
    repo.append_event(
        event(
            payload={
                "reason_summary": (
                    'header dump: "Authorization": Digest username="u", '
                    'response="digest-secret"; keep\n'
                    "'Proxy-Authorization'=Negotiate token-secret\r\n"
                    'Authorization: [REDACTED]'
                )
            }
        ),
        expected_version=0,
    )

    stored = repo.list_events("run-1")[0]
    summary = stored.payload["reason_summary"]
    assert not any(secret in summary for secret in secrets)
    assert "header dump: " in summary
    assert summary.count("[REDACTED]") == 3
    assert "[REDACTED]]" not in summary
    rerun, status = redact_event_payload(stored.payload)
    assert rerun == stored.payload
    assert status == "clean"
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        raw = connection.execute("select event_json from agent_events").fetchone()[0]
    assert not any(secret in raw for secret in secrets)


def test_event_database_redacts_cookie_and_authorization_parent_containers(tmp_path):
    repo = setup_repo(tmp_path)
    secrets = {
        "cookies-secret",
        "request-cookie-secret",
        "set-cookie-secret",
        "set-cookie-underscore-secret",
        "proxy-auth-secret",
    }
    repo.append_event(
        event(
            payload={
                "cookies": {"session": "cookies-secret"},
                "requestCookies": {"session": "request-cookie-secret"},
                "set-cookie": "session=set-cookie-secret",
                "set_cookie": "session=set-cookie-underscore-secret",
                "ProxyAuthorization": {
                    "scheme": "Negotiate",
                    "value": "proxy-auth-secret",
                },
                "ordinary_reason": "Keep this normal explanation.",
            }
        ),
        expected_version=0,
    )

    stored = repo.list_events("run-1")[0]
    assert stored.redaction_status == "redacted"
    assert stored.payload["cookies"] == "[REDACTED]"
    assert stored.payload["requestCookies"] == "[REDACTED]"
    assert stored.payload["set-cookie"] == "[REDACTED]"
    assert stored.payload["set_cookie"] == "[REDACTED]"
    assert stored.payload["ProxyAuthorization"] == "[REDACTED]"
    assert stored.payload["ordinary_reason"] == "Keep this normal explanation."
    serialized = json.dumps(stored.model_dump(mode="json"), ensure_ascii=False)
    assert not any(secret in serialized for secret in secrets)


def test_textual_scalar_credentials_stop_at_comma_and_semicolon_boundaries(tmp_path):
    repo = setup_repo(tmp_path)
    repo.append_event(
        event(
            payload={
                "reason_summary": (
                    "api_key=comma-secret, keep comma explanation; "
                    "PASSWORD: semicolon-secret; keep semicolon explanation"
                )
            }
        ),
        expected_version=0,
    )

    summary = repo.list_events("run-1")[0].payload["reason_summary"]
    assert "comma-secret" not in summary
    assert "semicolon-secret" not in summary
    assert "keep comma explanation" in summary
    assert "keep semicolon explanation" in summary


def test_jsonish_aliases_and_credential_shaped_mapping_keys_are_redacted(tmp_path):
    repo = setup_repo(tmp_path)
    secrets = {
        "access-token-secret",
        "x-api-key-secret",
        "encoded-key-secret",
        "encoded-credential-secret",
    }
    repo.append_event(
        event(
            payload={
                "reason_summary": (
                    '{"access-token":"access-token-secret",'
                    '"x-api-key":"x-api-key-secret"}'
                ),
                "nested": {
                    "api_key=encoded-key-secret": "bounded value",
                    "credential: encoded-credential-secret": "bounded value",
                    "ordinary_key": "ordinary value",
                },
                "token_count": 9,
                "raw_count": 3,
                "style_sample_configured": True,
            }
        ),
        expected_version=0,
    )

    stored = repo.list_events("run-1")[0]
    serialized = json.dumps(stored.model_dump(mode="json"), ensure_ascii=False)
    assert stored.redaction_status == "redacted"
    assert not any(secret in serialized for secret in secrets)
    assert stored.payload["nested"]["ordinary_key"] == "ordinary value"
    assert stored.payload["token_count"] == 9
    assert stored.payload["raw_count"] == 3
    assert stored.payload["style_sample_configured"] is True
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        raw = connection.execute("select event_json from agent_events").fetchone()[0]
    assert not any(secret in raw for secret in secrets)


def test_public_repository_method_wraps_sqlite_failure_without_storage_details(
    tmp_path, monkeypatch
):
    repo = setup_repo(tmp_path)

    def fail_connect(*args, **kwargs):
        raise sqlite3.OperationalError(
            "unable to open /private/agent.sqlite3 while running SELECT secret"
        )

    monkeypatch.setattr(sqlite3, "connect", fail_connect)

    with pytest.raises(RepositoryError) as caught:
        repo.get_run("run-1")

    assert str(caught.value) == "repository operation failed"
    assert caught.value.__cause__ is None


def test_public_repository_method_wraps_parent_directory_failure(tmp_path):
    blocked_parent = tmp_path / "private-parent-detail"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    repo = AgentRepository(blocked_parent / "agent.sqlite3")

    with pytest.raises(RepositoryError) as caught:
        repo.get_run("run-1")

    assert str(caught.value) == "repository operation failed"
    assert "private-parent-detail" not in str(caught.value)
    assert caught.value.__cause__ is None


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


def test_same_owner_out_of_order_renew_and_heartbeat_preserve_authoritative_times(tmp_path):
    repo = setup_repo(tmp_path)
    now = datetime(2026, 8, 23, 12, tzinfo=UTC)
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    assert repo.acquire_lease("run-1", "worker-a", now + timedelta(seconds=10), ttl_seconds=30)
    before = repo.get_run("run-1")
    assert not repo.acquire_lease("run-1", "worker-a", now + timedelta(seconds=5), ttl_seconds=60)
    after_acquire = repo.get_run("run-1")
    assert after_acquire.lease_expires_at == before.lease_expires_at
    assert after_acquire.heartbeat_at == before.heartbeat_at
    assert repo.heartbeat("run-1", "worker-a", now + timedelta(seconds=20), ttl_seconds=30)
    before = repo.get_run("run-1")
    assert not repo.heartbeat("run-1", "worker-a", now + timedelta(seconds=15), ttl_seconds=60)
    after_heartbeat = repo.get_run("run-1")
    assert after_heartbeat.lease_expires_at == before.lease_expires_at
    assert after_heartbeat.heartbeat_at == before.heartbeat_at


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


def test_lease_commit_callback_never_runs_after_takeover(tmp_path):
    now_box = [COMMIT_TIME]
    repo = setup_repo(tmp_path, clock=lambda: now_box[0])
    assert repo.acquire_lease("run-1", "worker-a", now_box[0], ttl_seconds=30)
    now_box[0] += timedelta(seconds=31)
    assert repo.acquire_lease("run-1", "worker-b", now_box[0], ttl_seconds=30)
    callback_calls = 0

    def old_manifest_promotion() -> None:
        nonlocal callback_calls
        callback_calls += 1

    with pytest.raises(LeaseLost):
        repo.commit_with_live_lease(
            "run-1",
            "worker-a",
            now_box[0],
            30,
            old_manifest_promotion,
        )

    assert callback_calls == 0
    assert repo.get_run("run-1").lease_owner == "worker-b"


def test_lease_commit_callback_failure_rolls_back_heartbeat_without_path_leak(
    tmp_path,
):
    now_box = [COMMIT_TIME]
    repo = setup_repo(tmp_path, clock=lambda: now_box[0])
    assert repo.acquire_lease("run-1", "worker-a", now_box[0], ttl_seconds=30)
    before = repo.get_run("run-1")
    now_box[0] += timedelta(seconds=5)

    def failed_manifest_promotion() -> None:
        raise OSError("/private/artifacts/secret-document/current.json")

    with pytest.raises(RepositoryError) as caught:
        repo.commit_with_live_lease(
            "run-1",
            "worker-a",
            now_box[0],
            30,
            failed_manifest_promotion,
        )

    assert str(caught.value) == "repository operation failed"
    assert "secret-document" not in str(caught.value)
    after = repo.get_run("run-1")
    assert after.heartbeat_at == before.heartbeat_at
    assert after.lease_expires_at == before.lease_expires_at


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
    repo.create_run(make_run("run-2", "doc-1", status="completed"))
    repo.create_run(make_run("run-3", "doc-2"))
    now = datetime(2026, 8, 23, tzinfo=UTC)
    repo.acquire_lease("run-1", "a", now, ttl_seconds=1)
    repo.acquire_lease("run-3", "c", now, ttl_seconds=30)
    assert repo.find_active_run_for_document("doc-1").run_id == "run-1"
    assert [run.run_id for run in repo.list_stale_active_runs(now + timedelta(seconds=2))] == ["run-1"]


def test_active_run_partial_unique_index_allows_only_one_active_run(tmp_path):
    path = tmp_path / "agent.sqlite3"
    first = AgentRepository(path, clock=lambda: COMMIT_TIME)
    second = AgentRepository(path, clock=lambda: COMMIT_TIME)
    first.initialize()
    second.initialize()

    def create(repo, run_id):
        try:
            repo.create_run(make_run(run_id, "same-doc"))
            return "created"
        except Exception as exc:
            return type(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: create(item[0], item[1]), [(first, "run-a"), (second, "run-b")]))
    assert results.count("created") == 1
    assert results.count(ActiveRunConflict) == 1
    assert first.find_active_run_for_document("same-doc") is not None
    terminal = make_run("run-terminal", "same-doc", status="completed")
    first.create_run(terminal)


def test_guarded_append_is_fenced_after_lease_takeover(tmp_path):
    now = datetime(2026, 8, 23, 12, tzinfo=UTC)
    repo = setup_repo(tmp_path, clock=lambda: now + timedelta(seconds=31))
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    assert repo.list_stale_active_runs(now + timedelta(seconds=31))[0].run_id == "run-1"
    assert repo.acquire_lease("run-1", "worker-b", now + timedelta(seconds=31), ttl_seconds=30)
    with pytest.raises(LeaseLost):
        repo.append_event_guarded(event(), expected_version=0, owner="worker-a", now=now + timedelta(seconds=31))
    assert repo.list_events("run-1") == []
    result = repo.append_event_guarded(event(), expected_version=0, owner="worker-b", now=now + timedelta(seconds=31))
    assert result.version == 1


def test_guarded_append_does_not_allow_recovery_to_reacquire_or_pause_after_takeover(tmp_path):
    now = datetime(2026, 8, 23, 12, tzinfo=UTC)
    stale_at = now + timedelta(seconds=2)
    repo = setup_repo(tmp_path, clock=lambda: stale_at)
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=1)
    assert repo.list_stale_active_runs(stale_at)[0].run_id == "run-1"
    assert repo.acquire_lease("run-1", "worker-b", stale_at, ttl_seconds=30)
    assert not repo.acquire_lease("run-1", "recovery", stale_at, ttl_seconds=30)
    with pytest.raises(LeaseLost):
        repo.append_event_guarded(
            event(), expected_version=0, owner="recovery", now=stale_at
        )
    assert repo.get_run("run-1").version == 0


def test_guarded_append_uses_transaction_clock_after_lock_wait(tmp_path):
    now = datetime(2026, 8, 23, 12, tzinfo=UTC)
    commit_after_expiry = now + timedelta(seconds=31)
    clock_values = iter([now, commit_after_expiry])
    repo = AgentRepository(tmp_path / "agent.sqlite3", clock=lambda: next(clock_values))
    repo.initialize()
    repo.create_run(make_run())
    assert repo.acquire_lease("run-1", "worker-a", now, ttl_seconds=30)
    with pytest.raises(LeaseLost):
        repo.append_event_guarded(event(), expected_version=0, owner="worker-a", now=now)
    assert repo.list_events("run-1") == []
    assert repo.get_run("run-1").version == 0


def test_repository_uses_commit_clock_for_operational_updated_at(tmp_path):
    repo = setup_repo(tmp_path, clock=lambda: COMMIT_TIME)
    created = datetime(2026, 8, 23, 12, 1, tzinfo=UTC)
    result = repo.append_event(event(created_at=created), expected_version=0)
    assert result.updated_at == created
    with sqlite3.connect(tmp_path / "agent.sqlite3") as connection:
        operational = connection.execute("select updated_at from agent_runs").fetchone()[0]
        assert operational == COMMIT_TIME.isoformat()
    assert repo.get_run("run-1").updated_at == created


@pytest.mark.parametrize(
    "created_at",
    [
        datetime(2026, 8, 23, 11, 59, tzinfo=UTC),
        datetime(2026, 8, 23, 12, 36, tzinfo=UTC),
    ],
)
def test_event_time_out_of_order_or_too_far_future_rolls_back(tmp_path, created_at):
    repo = setup_repo(tmp_path, clock=lambda: COMMIT_TIME)
    repo.append_event(event(created_at=datetime(2026, 8, 23, 12, 1, tzinfo=UTC)), expected_version=0)
    with pytest.raises(InvalidEventTime):
        repo.append_event(event(sequence=2, event_type="plan.proposed", created_at=created_at), expected_version=1)
    assert repo.get_run("run-1").version == 1
    assert len(repo.list_events("run-1")) == 1


def test_completion_retention_uses_commit_time_not_event_time(tmp_path):
    repo = setup_repo(tmp_path, clock=lambda: COMMIT_TIME)
    repo.append_event(event(created_at=datetime(2026, 8, 23, 12, 1, tzinfo=UTC)), expected_version=0)
    repo.append_event(event(sequence=2, event_type="run.completed", created_at=datetime(2026, 8, 23, 12, 2, tzinfo=UTC)), expected_version=1)
    assert repo.cleanup_audit_before(COMMIT_TIME + timedelta(seconds=1)) == 1


def test_append_builds_return_before_commit_without_post_commit_read(tmp_path, monkeypatch):
    repo = setup_repo(tmp_path)
    calls = 0
    original = repo._snapshot_from_row

    def counted(row):
        nonlocal calls
        calls += 1
        return original(row)

    monkeypatch.setattr(repo, "_snapshot_from_row", counted)
    returned = repo.append_event(event(), expected_version=0)
    assert returned.version == 1
    assert calls == 1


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
