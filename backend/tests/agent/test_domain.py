from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.agent.domain import (
    AgentEvent,
    AgentRunSnapshot,
    PlannerDecision,
    RunBudget,
    RunConstraints,
)
from app.config import Settings
from app.models.rewrite import normalize_protected_terms


def test_run_budget_has_frozen_safe_defaults():
    budget = RunBudget()
    assert budget.max_steps == 40
    assert budget.max_planner_calls == 20
    assert budget.max_replans == 5
    assert budget.max_no_progress == 3
    assert budget.max_wall_seconds == 900


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_steps", 41),
        ("max_planner_calls", 21),
        ("max_replans", 6),
        ("max_no_progress", 4),
        ("max_wall_seconds", 901),
        ("max_provider_calls", 5001),
    ],
)
def test_budget_rejects_values_above_server_ceiling(field, value):
    with pytest.raises(ValidationError):
        RunBudget(**{field: value})


def test_budget_rejects_values_below_server_floor():
    with pytest.raises(ValidationError):
        RunBudget(max_steps=0)
    with pytest.raises(ValidationError):
        RunBudget(max_wall_seconds=9)


def test_constraints_require_authorized_scope_to_exclude_protected_ids():
    with pytest.raises(ValidationError):
        RunConstraints(
            language="zh",
            strength="standard",
            authorized_editable_ids=[1, 2],
            protected_seg_ids=[2],
        )


def test_segment_ids_are_nonnegative_and_deduplicated_in_stable_order():
    constraints = RunConstraints(
        language="en",
        strength="light",
        authorized_editable_ids=[4, 2, 4, 1],
        protected_seg_ids=[9, 7, 9],
    )
    assert constraints.authorized_editable_ids == [4, 2, 1]
    assert constraints.protected_seg_ids == [9, 7]

    with pytest.raises(ValidationError):
        RunConstraints(language="zh", strength="light", protected_seg_ids=[-1])


def test_protected_terms_use_existing_normalization_behavior():
    raw_terms = ["  DID模型、全要素生产率 ", "政策冲击, DID模型"]
    constraints = RunConstraints(
        language="zh", strength="standard", protected_terms=raw_terms
    )
    assert constraints.protected_terms == normalize_protected_terms(raw_terms)
    assert constraints.protected_terms == ["DID模型", "全要素生产率", "政策冲击"]


def test_call_tool_requires_registered_name_and_arguments_shape():
    decision = PlannerDecision.model_validate(
        {
            "schema_version": "1",
            "action": "call_tool",
            "tool_name": "document.inspect",
            "arguments": {},
            "reason_summary": "Inspect structure before planning.",
            "expected_observation": "Document structure facts.",
        }
    )
    assert decision.tool_name == "document.inspect"

    with pytest.raises(ValidationError):
        PlannerDecision.model_validate(
            {
                "schema_version": "1",
                "action": "call_tool",
                "arguments": {},
                "reason_summary": "Missing tool.",
                "expected_observation": "Nothing.",
            }
        )


def test_control_actions_cannot_include_tool_name():
    with pytest.raises(ValidationError):
        PlannerDecision(
            action="finish",
            tool_name="document.inspect",
            reason_summary="Done.",
            expected_observation="Terminal result.",
        )


def test_run_timestamps_are_timezone_aware():
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
    )
    assert event.created_at.tzinfo is not None
    assert event.created_at.utcoffset() is not None
    assert event.model_dump(mode="json")["created_at"].endswith("Z")


def _snapshot(**overrides):
    values = {
        "run_id": "run-1",
        "doc_id": "doc-1",
        "goal": "Rewrite the document.",
        "constraints": {"language": "en", "strength": "standard"},
        "budget": {},
        "planner": "deterministic",
    }
    values.update(overrides)
    return AgentRunSnapshot(**values)


@pytest.mark.parametrize(
    ("model", "field", "overrides"),
    [
        (
            AgentEvent,
            "created_at",
            {
                "run_id": "run-1",
                "sequence": 1,
                "step_id": "step-1",
                "event_type": "run.created",
                "summary": "Created.",
            },
        ),
        (AgentRunSnapshot, "lease_expires_at", {}),
        (AgentRunSnapshot, "heartbeat_at", {}),
        (AgentRunSnapshot, "created_at", {}),
        (AgentRunSnapshot, "updated_at", {}),
    ],
)
def test_domain_timestamps_reject_naive_values(model, field, overrides):
    with pytest.raises(ValidationError):
        if model is AgentEvent:
            model(**overrides, **{field: datetime(2030, 1, 1)})
        else:
            _snapshot(**{field: datetime(2030, 1, 1)})


def test_event_offset_timestamp_is_normalized_to_utc():
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
        created_at=datetime(
            2030, 1, 1, 12, tzinfo=timezone(timedelta(hours=8))
        ),
    )
    assert event.created_at == datetime(2030, 1, 1, 4, tzinfo=timezone.utc)
    assert event.model_dump(mode="json")["created_at"].endswith("Z")


def test_snapshot_offset_timestamps_are_normalized_to_utc():
    offset_timestamp = datetime(2030, 1, 1, 12, tzinfo=timezone(timedelta(hours=8)))
    snapshot = _snapshot(
        lease_expires_at=offset_timestamp,
        heartbeat_at=offset_timestamp,
        created_at=offset_timestamp,
        updated_at=offset_timestamp,
    )
    expected = datetime(2030, 1, 1, 4, tzinfo=timezone.utc)
    for field in ("lease_expires_at", "heartbeat_at", "created_at", "updated_at"):
        assert getattr(snapshot, field) == expected
        assert getattr(snapshot, field).tzinfo == timezone.utc


def test_agent_paths_resolve_from_repo_root_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo_root = Path(__file__).resolve().parents[3]
    defaults = Settings()
    assert defaults.agent_db_path == repo_root / "backend/data/agent_runs.sqlite3"
    assert defaults.agent_data_dir == repo_root / "backend/data/agent_artifacts"

    overridden = Settings(
        AGENT_DB_PATH="backend/data/test.sqlite3",
        AGENT_DATA_DIR="backend/data/test-artifacts",
    )
    assert overridden.agent_db_path == repo_root / "backend/data/test.sqlite3"
    assert overridden.agent_data_dir == repo_root / "backend/data/test-artifacts"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("AGENT_MAX_STEPS", 0),
        ("AGENT_MAX_STEPS", 41),
        ("AGENT_MAX_PLANNER_CALLS", 0),
        ("AGENT_MAX_PLANNER_CALLS", 21),
        ("AGENT_MAX_REPLANS", -1),
        ("AGENT_MAX_REPLANS", 6),
        ("AGENT_MAX_NO_PROGRESS", 0),
        ("AGENT_MAX_NO_PROGRESS", 4),
        ("AGENT_MAX_WALL_SECONDS", 9),
        ("AGENT_MAX_WALL_SECONDS", 901),
        ("AGENT_AUDIT_RETENTION_HOURS", -1),
    ],
)
def test_agent_numeric_settings_enforce_bounds(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


def test_agent_settings_have_safe_defaults():
    settings = Settings()
    assert settings.agent_runtime_enabled is False
    assert settings.agent_planner == "deterministic"
    assert settings.agent_planner_base_url == ""
    assert settings.agent_planner_api_key == ""
    assert settings.agent_planner_model == ""
    assert settings.agent_max_steps == 40
    assert settings.agent_max_planner_calls == 20
    assert settings.agent_max_replans == 5
    assert settings.agent_max_no_progress == 3
    assert settings.agent_max_wall_seconds == 900
    assert settings.agent_audit_retention_hours is None


def test_empty_audit_retention_from_env_example_parses_as_none():
    assert Settings(AGENT_AUDIT_RETENTION_HOURS="").agent_audit_retention_hours is None
    assert Settings(AGENT_AUDIT_RETENTION_HOURS="  ").agent_audit_retention_hours is None
