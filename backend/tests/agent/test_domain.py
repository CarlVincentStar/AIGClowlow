from datetime import datetime, timedelta, timezone
from math import inf, nan
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.agent.domain import (
    AgentEvent,
    AgentRunSnapshot,
    Checkpoint,
    PlannerDecision,
    RunBudget,
    RunConstraints,
    RunUsage,
    ToolError,
    ToolResult,
)
from app.config import Settings
from app.models.rewrite import normalize_protected_terms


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


@pytest.mark.parametrize(
    "field", ["steps", "planner_calls", "replans", "provider_calls", "consecutive_no_progress"]
)
def test_run_usage_rejects_negative_counters(field):
    with pytest.raises(ValidationError):
        RunUsage(**{field: -1})


@pytest.mark.parametrize("field", ["version", "last_sequence", "plan_revision"])
def test_snapshot_rejects_negative_revisions(field):
    with pytest.raises(ValidationError):
        _snapshot(**{field: -1})


def test_nested_contracts_reject_typo_fields():
    with pytest.raises(ValidationError):
        _snapshot(budget={"max_step": 1})
    with pytest.raises(ValidationError):
        _snapshot(
            constraints={
                "language": "en",
                "strength": "standard",
                "protected_seg_id": [1],
            }
        )
    with pytest.raises(ValidationError):
        ToolResult(
            status="partial",
            error={"code": "partial", "message": "Incomplete.", "typo_field": True},
        )


def test_mutable_models_validate_assignment_and_frozen_models_do_not():
    usage = RunUsage()
    usage.steps = 2
    assert usage.steps == 2
    with pytest.raises(ValidationError):
        usage.steps = -1
    with pytest.raises(ValidationError):
        usage.unknown_counter = 1

    snapshot = _snapshot()
    snapshot.version = 2
    assert snapshot.version == 2
    with pytest.raises(ValidationError):
        snapshot.version = -1
    with pytest.raises(ValidationError):
        snapshot.unknown_state = "bad"

    budget = RunBudget()
    with pytest.raises(ValidationError):
        budget.max_steps = 2
    constraints = RunConstraints(
        language="en",
        strength="standard",
        protected_terms=["term"],
        protected_seg_ids=[1],
        authorized_editable_ids=[2],
    )
    with pytest.raises(ValidationError):
        constraints.protected_terms += ("new",)
    with pytest.raises(AttributeError):
        constraints.protected_terms.append("new")
    planner = PlannerDecision(
        action="finish",
        reason_summary="Done.",
        expected_observation="Terminal result.",
    )
    with pytest.raises(ValidationError):
        planner.action = "request_human"
    error = ToolError(code="failed", message="Failed.")
    with pytest.raises(ValidationError):
        error.code = "changed"
    result = ToolResult(status="partial")
    with pytest.raises(ValidationError):
        result.status = "failed"
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
    )
    with pytest.raises(ValidationError):
        event.summary = "Changed."
    checkpoint = Checkpoint(
        checkpoint_id="checkpoint-1",
        kind="review",
        reason="Review.",
        allowed_resolutions=["approve"],
    )
    with pytest.raises(ValidationError):
        checkpoint.allowed_resolutions += ("reject",)
    with pytest.raises(AttributeError):
        checkpoint.allowed_resolutions.append("reject")


def test_immutable_contract_collections_dump_as_json_arrays():
    constraints = RunConstraints(
        language="en",
        strength="standard",
        protected_terms=["term"],
        protected_seg_ids=[1, 1],
        authorized_editable_ids=[2, 2],
    )
    checkpoint = Checkpoint(
        checkpoint_id="checkpoint-1",
        kind="review",
        reason="Review.",
        allowed_resolutions=["approve", "approve"],
    )
    assert constraints.model_dump(mode="json")["protected_terms"] == ["term"]
    assert constraints.model_dump(mode="json")["protected_seg_ids"] == [1]
    assert constraints.model_dump(mode="json")["authorized_editable_ids"] == [2]
    assert checkpoint.model_dump(mode="json")["allowed_resolutions"] == ["approve"]
    result = ToolResult(
        status="partial",
        evidence_refs=[" evidence-1 "],
        mutations=[{"segment_id": 1}],
    )
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
        evidence_refs=[" evidence-1 "],
    )
    assert result.model_dump(mode="json")["evidence_refs"] == ["evidence-1"]
    assert result.model_dump(mode="json")["mutations"] == [{"segment_id": 1}]
    assert event.model_dump(mode="json")["evidence_refs"] == ["evidence-1"]


def test_frozen_values_support_iteration_set_and_model_copy():
    constraints = RunConstraints(
        language="en",
        strength="standard",
        protected_seg_ids=[3, 1, 3],
    )
    assert set(constraints.protected_seg_ids) == {1, 3}
    copied = constraints.model_copy(update={"protected_seg_ids": (4,)})
    assert tuple(copied.protected_seg_ids) == (4,)
    budget = RunBudget()
    copied_budget = budget.model_copy(update={"max_steps": 20})
    assert copied_budget.max_steps == 20


def test_candidate_count_is_frozen_and_defaults_for_legacy_snapshots():
    legacy = RunConstraints(language="zh", strength="strong")
    explicit = RunConstraints(language="zh", strength="strong", candidate_count=2)

    assert legacy.candidate_count == 1
    assert explicit.candidate_count == 2
    with pytest.raises(ValidationError):
        explicit.candidate_count = 3


@pytest.mark.parametrize("value", [0, 4, True, "2"])
def test_candidate_count_rejects_non_strict_or_out_of_range_values(value):
    with pytest.raises(ValidationError):
        RunConstraints(language="zh", strength="standard", candidate_count=value)


def test_model_copy_update_revalidates_contract_invariants():
    budget = RunBudget()
    with pytest.raises(ValidationError):
        budget.model_copy(update={"max_steps": 41})
    assert budget.model_copy(update={"max_steps": 20}).max_steps == 20

    constraints = RunConstraints(
        language="en",
        strength="standard",
        protected_seg_ids=[1],
        authorized_editable_ids=[2],
    )
    with pytest.raises(ValidationError):
        constraints.model_copy(update={"authorized_editable_ids": (1,)})
    assert constraints.model_copy(update={"protected_seg_ids": (3,)}).protected_seg_ids == (3,)

    decision = PlannerDecision(
        action="finish",
        reason_summary="Done.",
        expected_observation="Terminal result.",
    )
    with pytest.raises(ValidationError):
        decision.model_copy(update={"tool_name": "document.inspect"})
    assert decision.model_copy(update={"reason_summary": " Finished. "}).reason_summary == "Finished."

    result = ToolResult(status="partial")
    with pytest.raises(ValidationError):
        result.model_copy(update={"status": "failed"})
    assert result.model_copy(update={"status": "partial"}).status == "partial"


def test_model_copy_deep_isolates_dynamic_contract_containers():
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
        payload={"nested": {"items": [1]}},
    )
    copied = event.model_copy(deep=True)
    assert copied is not event
    assert copied.payload is not event.payload
    assert copied.payload["nested"] is not event.payload["nested"]
    assert copied.payload["nested"]["items"] == [1]


@pytest.mark.parametrize("value", [nan, inf, -inf])
def test_run_usage_rejects_nonfinite_elapsed_seconds(value):
    with pytest.raises(ValidationError):
        RunUsage(elapsed_seconds=value)


@pytest.mark.parametrize("value", [nan, inf, -inf])
def test_dynamic_json_rejects_nonfinite_numbers(value):
    with pytest.raises(ValidationError):
        PlannerDecision(
            action="call_tool",
            tool_name="document.inspect",
            arguments={"score": value},
            reason_summary="Inspect.",
            expected_observation="Facts.",
        )
    with pytest.raises(ValidationError):
        ToolResult(status="partial", facts={"score": value})
    with pytest.raises(ValidationError):
        ToolResult(status="partial", mutations=[{"score": value}])
    with pytest.raises(ValidationError):
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
            payload={"score": value},
        )
    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-1",
            kind="review",
            reason="Review.",
            allowed_resolutions=["approve"],
            details={"score": value},
        )


class _NotJsonSerializable:
    pass


def test_dynamic_json_rejects_arbitrary_python_objects():
    arbitrary = _NotJsonSerializable()
    with pytest.raises(ValidationError):
        PlannerDecision(
            action="call_tool",
            tool_name="document.inspect",
            arguments={"bad": arbitrary},
            reason_summary="Inspect.",
            expected_observation="Facts.",
        )
    with pytest.raises(ValidationError):
        ToolResult(status="partial", facts={"bad": arbitrary})
    with pytest.raises(ValidationError):
        ToolResult(status="partial", mutations=[{"bad": arbitrary}])
    with pytest.raises(ValidationError):
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
            payload={"bad": arbitrary},
        )
    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-1",
            kind="review",
            reason="Review.",
            allowed_resolutions=["approve"],
            details={"bad": arbitrary},
        )


def test_dynamic_json_containers_are_recursively_frozen_and_alias_free():
    source = {"nested": {"items": [1], "flags": {"ready": True}}}
    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
        payload=source,
    )
    source["nested"]["items"].append(2)
    source["nested"]["flags"]["later"] = False
    source["new"] = "outside"
    assert event.payload["nested"]["items"] == [1]
    assert event.payload["nested"]["flags"] == {"ready": True}
    assert "new" not in event.payload
    assert event.payload.get("nested")["flags"].get("ready") is True
    assert list(event.payload) == ["nested"]

    with pytest.raises(TypeError):
        event.payload["new"] = "blocked"
    with pytest.raises(TypeError):
        event.payload["nested"]["flags"]["ready"] = False
    with pytest.raises(TypeError):
        event.payload["nested"]["items"].append(2)


def test_dynamic_json_arrays_remain_list_compatible_and_immutable():
    decision = PlannerDecision(
        action="call_tool",
        tool_name="document.inspect",
        arguments={"segment_ids": [1, 99]},
        reason_summary="Inspect.",
        expected_observation="Facts.",
    )
    segment_ids = decision.arguments["segment_ids"]
    assert isinstance(segment_ids, list)
    assert segment_ids == [1, 99]
    with pytest.raises(TypeError):
        segment_ids.append(100)
    with pytest.raises(TypeError):
        segment_ids[0] = 2

    event = AgentEvent(
        run_id="run-1",
        sequence=1,
        step_id="step-1",
        event_type="run.created",
        summary="Created.",
        payload={"nested": {"ids": [1, 99]}},
    )
    nested_ids = event.payload["nested"]["ids"]
    assert isinstance(nested_ids, list)
    assert nested_ids == [1, 99]
    with pytest.raises(TypeError):
        nested_ids.extend([100])

    result = ToolResult(status="partial", mutations=[{"segment_id": 1}])
    assert isinstance(result.mutations, list)
    with pytest.raises(TypeError):
        result.mutations.append({"segment_id": 2})

    encoded = decision.model_dump_json()
    restored = PlannerDecision.model_validate_json(encoded)
    restored_ids = restored.arguments["segment_ids"]
    assert isinstance(restored_ids, list)
    assert restored_ids == [1, 99]


def test_dynamic_json_model_round_trips_through_json():
    contracts = [
        PlannerDecision(
            action="call_tool",
            tool_name="document.inspect",
            arguments={"filters": ["heading", {"limit": 2}], "enabled": True},
            reason_summary="Inspect.",
            expected_observation="Facts.",
        ),
        ToolResult(
            status="partial",
            facts={"sections": [{"id": 1, "title": "Intro"}]},
            mutations=[{"segment_id": 1, "changed": False}],
        ),
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
            payload={"sections": [{"id": 1, "title": "Intro"}]},
        ),
        Checkpoint(
            checkpoint_id="checkpoint-1",
            kind="review",
            reason="Review.",
            allowed_resolutions=["approve"],
            details={"section_ids": [1], "required": True},
        ),
    ]
    for contract in contracts:
        restored = type(contract).model_validate_json(contract.model_dump_json())
        assert restored == contract


@pytest.mark.parametrize(
    "field", ["run_id", "doc_id", "planner", "goal", "current_step_id", "planner_model"]
)
def test_snapshot_identifiers_and_refs_reject_blank(field):
    with pytest.raises(ValidationError):
        _snapshot(**{field: "   "})


@pytest.mark.parametrize("field", ["run_id", "step_id", "event_type", "summary"])
def test_event_identifiers_and_summary_reject_blank(field):
    with pytest.raises(ValidationError):
        AgentEvent(
            run_id="run-1" if field != "run_id" else "   ",
            sequence=1,
            step_id="step-1" if field != "step_id" else "   ",
            event_type="run.created" if field != "event_type" else "   ",
            summary="Created." if field != "summary" else "   ",
        )


def test_audit_strings_are_stripped_before_storage():
    event = AgentEvent(
        run_id=" run-1 ",
        sequence=1,
        step_id=" step-1 ",
        event_type=" run.created ",
        summary=" Created. ",
        evidence_refs=[" evidence-1 "],
        idempotency_key=" idem-1 ",
    )
    assert event.run_id == "run-1"
    assert event.step_id == "step-1"
    assert event.event_type == "run.created"
    assert event.summary == "Created."
    assert event.evidence_refs == ("evidence-1",)
    assert event.idempotency_key == "idem-1"

    checkpoint = Checkpoint(
        checkpoint_id=" checkpoint-1 ",
        kind=" review ",
        reason=" Review. ",
        allowed_resolutions=[" approve "],
        resolved_as=" approve ",
    )
    assert checkpoint.checkpoint_id == "checkpoint-1"
    assert checkpoint.kind == "review"
    assert checkpoint.reason == "Review."
    assert checkpoint.allowed_resolutions == ("approve",)
    assert checkpoint.resolved_as == "approve"


def test_optional_audit_refs_reject_blank():
    with pytest.raises(ValidationError):
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
            evidence_refs=["   "],
        )
    with pytest.raises(ValidationError):
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
            idempotency_key="   ",
        )
    with pytest.raises(ValidationError):
        _snapshot(artifact_ref="   ")
    with pytest.raises(ValidationError):
        _snapshot(lease_owner="   ")
    with pytest.raises(ValidationError):
        _snapshot(terminal_reason="   ")


@pytest.mark.parametrize("field", ["code", "message", "checkpoint_reason"])
def test_tool_error_strings_reject_blank(field):
    values = {"code": "failed", "message": "Failed."}
    values[field] = "   "
    with pytest.raises(ValidationError):
        ToolError(**values)


@pytest.mark.parametrize("field", ["checkpoint_id", "kind", "reason"])
def test_checkpoint_strings_reject_blank(field):
    values = {
        "checkpoint_id": "checkpoint-1",
        "kind": "review",
        "reason": "Review.",
        "allowed_resolutions": ["approve"],
    }
    values[field] = "   "
    with pytest.raises(ValidationError):
        Checkpoint(**values)


def test_checkpoint_resolutions_reject_blank_strings():
    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-1",
            kind="review",
            reason="Review.",
            allowed_resolutions=["   "],
        )
    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-1",
            kind="review",
            reason="Review.",
            allowed_resolutions=["approve"],
            resolved_as="   ",
        )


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
    assert constraints.authorized_editable_ids == (4, 2, 1)
    assert constraints.protected_seg_ids == (9, 7)

    with pytest.raises(ValidationError):
        RunConstraints(language="zh", strength="light", protected_seg_ids=[-1])


def test_protected_terms_use_existing_normalization_behavior():
    raw_terms = ["  DID模型、全要素生产率 ", "政策冲击, DID模型"]
    constraints = RunConstraints(
        language="zh", strength="standard", protected_terms=raw_terms
    )
    assert constraints.protected_terms == tuple(normalize_protected_terms(raw_terms))
    assert constraints.protected_terms == ("DID模型", "全要素生产率", "政策冲击")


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


@pytest.mark.parametrize("action", ["request_human", "finish"])
def test_non_tool_actions_require_empty_arguments(action):
    base = {
        "action": action,
        "reason_summary": "Need a control decision.",
        "expected_observation": "A control outcome.",
    }
    assert PlannerDecision(**base).arguments == {}
    assert PlannerDecision(**base, arguments={}).arguments == {}
    with pytest.raises(ValidationError):
        PlannerDecision(**base, arguments={"unexpected": True})


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (
            PlannerDecision,
            {
                "action": "finish",
                "reason_summary": "Done.",
                "expected_observation": "Terminal result.",
                "typo_field": True,
            },
        ),
        (
            AgentEvent,
            {
                "run_id": "run-1",
                "sequence": 1,
                "step_id": "step-1",
                "event_type": "run.created",
                "summary": "Created.",
                "typo_field": True,
            },
        ),
        (
            ToolResult,
            {"status": "succeeded", "typo_field": True},
        ),
        (
            AgentRunSnapshot,
            {
                "run_id": "run-1",
                "doc_id": "doc-1",
                "goal": "Rewrite the document.",
                "constraints": {"language": "en", "strength": "standard"},
                "budget": {},
                "planner": "deterministic",
                "typo_field": True,
            },
        ),
    ],
)
def test_versioned_contracts_reject_unknown_fields(model, payload):
    with pytest.raises(ValidationError):
        model(**payload)


def test_snapshot_rejects_unsupported_schema_version():
    with pytest.raises(ValidationError):
        _snapshot(schema_version="2")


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


def test_checkpoint_resolutions_are_nonempty_deduplicated_and_authorized():
    checkpoint = Checkpoint(
        checkpoint_id="checkpoint-1",
        kind="human_review",
        reason="Review required.",
        allowed_resolutions=["approve", "reject", "approve"],
        resolved_as="reject",
    )
    assert checkpoint.allowed_resolutions == ("approve", "reject")
    assert checkpoint.resolved_as == "reject"

    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-empty",
            kind="human_review",
            reason="Review required.",
            allowed_resolutions=[],
        )
    with pytest.raises(ValidationError):
        Checkpoint(
            checkpoint_id="checkpoint-invalid",
            kind="human_review",
            reason="Review required.",
            allowed_resolutions=["approve"],
            resolved_as="reject",
        )


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_failed_tool_outcomes_require_error(status):
    with pytest.raises(ValidationError):
        ToolResult(status=status)


def test_succeeded_tool_outcome_forbids_error():
    with pytest.raises(ValidationError):
        ToolResult(
            status="succeeded",
            error=ToolError(code="unexpected", message="No error expected."),
        )


def test_partial_tool_outcome_may_include_or_omit_error():
    assert ToolResult(status="partial").error is None
    assert ToolResult(
        status="partial",
        error=ToolError(code="partial", message="Some evidence unavailable."),
    ).error is not None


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
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    retention_entry = next(
        line
        for line in env_example.read_text().splitlines()
        if line.startswith("AGENT_AUDIT_RETENTION_HOURS=")
    )
    retention_value = retention_entry.partition("=")[2]
    assert retention_value == ""
    assert Settings(AGENT_AUDIT_RETENTION_HOURS=retention_value).agent_audit_retention_hours is None
    assert Settings(AGENT_AUDIT_RETENTION_HOURS="  ").agent_audit_retention_hours is None
