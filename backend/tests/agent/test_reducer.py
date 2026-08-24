from datetime import datetime, timezone

import pytest

from app.agent.domain import AgentEvent, AgentRunSnapshot
from app.agent.reducer import ALLOWED_FROM, InvalidTransition, reduce_event


CREATED_AT = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def snapshot(**overrides):
    values = {
        "run_id": "run-1",
        "doc_id": "doc-1",
        "goal": "Rewrite the document.",
        "constraints": {"language": "en", "strength": "standard"},
        "budget": {},
        "planner": "deterministic",
        "created_at": CREATED_AT,
        "updated_at": CREATED_AT,
    }
    values.update(overrides)
    return AgentRunSnapshot(**values)


def event(event_type, sequence, *, payload=None, run_id="run-1", step_id="step-1", summary=None):
    return AgentEvent(
        run_id=run_id,
        sequence=sequence,
        step_id=step_id,
        event_type=event_type,
        created_at=CREATED_AT,
        summary=summary or event_type,
        payload=payload or {},
    )


def test_approved_skeleton_created_plan_approved_tool_complete():
    state = snapshot()
    state = reduce_event(state, event("run.created", 1))
    state = reduce_event(state, event("plan.proposed", 2, payload={"plan_revision": 7}))
    state = reduce_event(state, event("policy.approved", 3))
    state = reduce_event(
        state,
        event("tool.started", 4, step_id="step-2", payload={"tool_name": "document.inspect"}),
    )
    state = reduce_event(
        state,
        event("tool.completed", 5, step_id="step-2", payload={"progress": True, "provider_calls": 2}),
    )

    assert state.status == "planning"
    assert state.plan_revision == 1
    assert state.usage.planner_calls == 1
    assert state.usage.steps == 1
    assert state.usage.provider_calls == 2
    assert state.usage.consecutive_no_progress == 0
    assert state.current_step_id == "step-2"
    assert state.version == 5
    assert state.last_sequence == 5


def test_final_checkpoint_has_errors_derives_terminal_error_status():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "final_review",
                "reason": "Review final output.",
                "allowed_resolutions": ["enter_manual_review"],
                "details": {"section": "summary"},
            },
        ),
    )
    state = reduce_event(
        state,
        event(
            "checkpoint.resolved",
            3,
            payload={
                "checkpoint_id": "cp-1",
                "resolution": "enter_manual_review",
                "has_errors": True,
            },
        ),
    )

    assert state.status == "completed_with_errors"
    assert state.open_checkpoint is None
    assert state.terminal_reason == "checkpoint.resolved"


def test_terminal_state_rejects_every_later_event_without_mutation():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("run.completed", 2, summary="Finished."))
    before = state.model_dump(mode="json")

    with pytest.raises(InvalidTransition):
        reduce_event(state, event("run.failed", 3, payload={"reason": "secret reason"}))

    assert state.model_dump(mode="json") == before


def test_allowed_from_table_is_explicit_and_exact():
    assert ALLOWED_FROM == {
        "run.created": {"queued"},
        "plan.proposed": {"planning"},
        "policy.approved": {"planning"},
        "policy.rejected": {"planning"},
        "tool.started": {"executing"},
        "tool.completed": {"executing"},
        "tool.failed": {"executing"},
        "checkpoint.requested": {"planning", "executing"},
        "checkpoint.resolved": {"awaiting_human"},
        "run.pause_requested": {"planning", "executing", "awaiting_human"},
        "run.paused": {"planning", "executing", "awaiting_human"},
        "run.resumed": {"paused"},
        "run.cancel_requested": {"queued", "planning", "executing", "awaiting_human", "paused"},
        "run.cancelled": {"queued", "planning", "executing", "awaiting_human", "paused"},
        "run.completed": {"planning", "awaiting_human"},
        "run.completed_with_errors": {"planning", "awaiting_human"},
        "run.failed": {"queued", "planning", "executing", "awaiting_human", "paused"},
    }


@pytest.mark.parametrize(
    ("event_type", "source"),
    [
        ("run.created", "planning"),
        ("plan.proposed", "executing"),
        ("policy.approved", "queued"),
        ("policy.rejected", "executing"),
        ("tool.started", "planning"),
        ("tool.completed", "planning"),
        ("checkpoint.resolved", "planning"),
        ("run.resumed", "planning"),
        ("run.completed", "executing"),
    ],
)
def test_illegal_source_state_rejected_without_mutation(event_type, source):
    state = snapshot(status=source)
    before = state.model_dump(mode="json")
    with pytest.raises(InvalidTransition):
        reduce_event(state, event(event_type, 1))
    assert state.model_dump(mode="json") == before


def test_unknown_event_run_mismatch_and_sequence_are_rejected():
    state = snapshot()
    for bad_event in (
        event("unknown.event", 1),
        event("run.created", 1, run_id="other-run"),
        event("run.created", 2),
    ):
        with pytest.raises(InvalidTransition):
            reduce_event(state, bad_event)
    assert state.last_sequence == 0
    assert state.version == 0


def test_reducer_does_not_mutate_snapshot_or_event():
    source = snapshot()
    created = event("run.created", 1, payload={"nested": {"x": [1]}})
    source_dump = source.model_dump(mode="json")
    event_dump = created.model_dump(mode="json")

    result = reduce_event(source, created)

    assert result is not source
    assert source.model_dump(mode="json") == source_dump
    assert created.model_dump(mode="json") == event_dump


def test_event_timestamp_is_used_and_step_id_advances():
    event_time = datetime(2025, 3, 2, 3, 4, tzinfo=timezone.utc)
    result = reduce_event(snapshot(), event("run.created", 1, step_id="step-99"))
    assert result.updated_at == CREATED_AT
    result = reduce_event(
        result,
        AgentEvent(
            run_id="run-1",
            sequence=2,
            step_id="step-100",
            event_type="plan.proposed",
            created_at=event_time,
            summary="Plan.",
        ),
    )
    assert result.updated_at == event_time
    assert result.current_step_id == "step-100"


def test_plan_revision_uses_safe_fact_or_increments_once():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("plan.proposed", 2, payload={"plan_revision": 7}))
    assert state.plan_revision == 1
    state = reduce_event(state, event("plan.proposed", 3, payload={"plan_revision": 999999999}))
    assert state.plan_revision == 2
    state = reduce_event(state, event("plan.proposed", 4, payload={"plan_revision": -9}))
    assert state.plan_revision == 3


def test_policy_rejection_always_counts_exactly_one_replan():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("policy.rejected", 2, payload={"reason": "No."}))
    assert state.usage.replans == 1
    state = reduce_event(state, event("policy.rejected", 3, payload={"replan": True}))
    assert state.usage.replans == 2
    state = reduce_event(state, event("policy.rejected", 4, payload={"replans": 999999999}))
    assert state.usage.replans == 3
    state = reduce_event(state, event("policy.rejected", 5, payload={"replan": False, "replans": -999999999}))
    assert state.usage.replans == 4


@pytest.mark.parametrize("event_type", ["tool.completed", "tool.failed"])
def test_tool_outcomes_count_one_step_and_progress_counters(event_type):
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("policy.approved", 2))
    state = reduce_event(state, event("tool.started", 3))
    state = reduce_event(state, event(event_type, 4, payload={"progress": False, "provider_calls": -1}))
    assert state.usage.steps == 1
    assert state.usage.provider_calls == 0
    assert state.usage.consecutive_no_progress == 1
    state = reduce_event(state, event("policy.approved", 5))
    state = reduce_event(state, event("tool.started", 6))
    state = reduce_event(state, event(event_type, 7, payload={"progress": True, "provider_calls": 3}))
    assert state.usage.steps == 2
    assert state.usage.provider_calls == 3
    assert state.usage.consecutive_no_progress == 0


def test_checkpoint_payload_is_typed_and_invalid_payload_is_rejected():
    state = reduce_event(snapshot(), event("run.created", 1))
    with pytest.raises(InvalidTransition):
        reduce_event(state, event("checkpoint.requested", 2, payload={"kind": "review"}))
    assert state.open_checkpoint is None
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Approve.",
                "allowed_resolutions": ["approve", "reject"],
                "details": {"nested": [1, {"ok": True}]},
            },
        ),
    )
    assert state.status == "awaiting_human"
    assert state.open_checkpoint.checkpoint_id == "cp-1"
    assert state.open_checkpoint.details["nested"][1]["ok"] is True


def test_checkpoint_resolution_validates_checkpoint_and_resolution():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Approve.",
                "allowed_resolutions": ["approve", "reject"],
            },
        ),
    )
    for payload in (
        {"checkpoint_id": "other", "resolution": "approve"},
        {"checkpoint_id": "cp-1", "resolution": "unknown"},
    ):
        with pytest.raises(InvalidTransition):
            reduce_event(state, event("checkpoint.resolved", 3, payload=payload))
    assert state.open_checkpoint is not None


def test_checkpoint_resolution_accepts_custom_resolution_declared_by_open_checkpoint():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Approve.",
                "allowed_resolutions": ["arbitrary_resolution"],
            },
        ),
    )
    state = reduce_event(
        state,
        event(
            "checkpoint.resolved",
            3,
            payload={"checkpoint_id": "cp-1", "resolution": "arbitrary_resolution"},
        )
    )
    assert state.status == "planning"
    assert state.open_checkpoint is None


def test_nonfinal_checkpoint_resolution_returns_to_planning_and_clears_checkpoint():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Approve.",
                "allowed_resolutions": ["keep_original"],
            },
        ),
    )
    state = reduce_event(
        state,
        event(
            "checkpoint.resolved",
            3,
            payload={"checkpoint_id": "cp-1", "resolution": "keep_original"},
        ),
    )
    assert state.status == "planning"
    assert state.open_checkpoint is None


def test_end_manual_review_resolution_is_terminal_for_any_checkpoint_kind():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Needs manual review.",
                "allowed_resolutions": ["end_run_for_manual_review"],
            },
        ),
    )
    state = reduce_event(
        state,
        event(
            "checkpoint.resolved",
            3,
            payload={
                "checkpoint_id": "cp-1",
                "resolution": "end_run_for_manual_review",
                "has_errors": True,
            },
            summary="Manual review ended run.",
        ),
    )
    assert state.status == "completed_with_errors"
    assert state.terminal_reason == "Manual review ended run."
    assert state.open_checkpoint is None


def test_end_manual_review_requires_boolean_has_errors():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Needs manual review.",
                "allowed_resolutions": ["end_run_for_manual_review"],
            },
        ),
    )
    with pytest.raises(InvalidTransition):
        reduce_event(
            state,
            event(
                "checkpoint.resolved",
                3,
                payload={"checkpoint_id": "cp-1", "resolution": "end_run_for_manual_review"},
            ),
        )
    assert state.open_checkpoint is not None


def test_enter_manual_review_is_nonterminal_for_nonfinal_checkpoint():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Needs review.",
                "allowed_resolutions": ["enter_manual_review"],
            },
        ),
    )
    state = reduce_event(
        state,
        event(
            "checkpoint.resolved",
            3,
            payload={
                "checkpoint_id": "cp-1",
                "resolution": "enter_manual_review",
                "has_errors": True,
            },
        ),
    )
    assert state.status == "planning"
    assert state.open_checkpoint is None


def test_pause_resume_preserves_checkpoint_and_restores_human_wait_state():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event(
            "checkpoint.requested",
            2,
            payload={
                "checkpoint_id": "cp-1",
                "kind": "review",
                "reason": "Please review.",
                "allowed_resolutions": ["keep_original"],
            },
        ),
    )
    state = reduce_event(state, event("run.pause_requested", 3))
    state = reduce_event(state, event("run.paused", 4))
    assert state.open_checkpoint is not None
    state = reduce_event(state, event("run.resumed", 5))
    assert state.status == "awaiting_human"
    assert state.open_checkpoint is not None
    state = reduce_event(
        state,
        event("checkpoint.resolved", 6, payload={"checkpoint_id": "cp-1", "resolution": "keep_original"}),
    )
    assert state.status == "planning"
    assert state.open_checkpoint is None


def test_pause_cancel_and_terminal_reason_facts_are_bounded_and_safe():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("run.pause_requested", 2))
    assert state.status == "planning"
    assert state.pause_requested is True
    state = reduce_event(state, event("run.paused", 3))
    assert state.status == "paused"
    assert state.pause_requested is False
    state = reduce_event(state, event("run.resumed", 4))
    assert state.status == "planning"
    assert state.pause_requested is False
    state = reduce_event(state, event("run.cancel_requested", 5))
    assert state.cancel_requested is True
    state = reduce_event(state, event("run.cancel_requested", 6))
    assert state.cancel_requested is True
    state = reduce_event(state, event("run.cancelled", 7, payload={"reason": "Cancelled safely."}))
    assert state.status == "cancelled"
    assert state.cancel_requested is False
    assert state.terminal_reason == "Cancelled safely."


def test_terminal_reason_ignores_unbounded_or_non_string_payload_facts():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(
        state,
        event("run.completed", 2, payload={"reason": "x" * 501}, summary="Completed."),
    )
    assert state.terminal_reason == "Completed."


def test_run_failed_replays_reconciled_provider_and_planner_attempts():
    state = reduce_event(snapshot(), event("run.created", 1))

    state = reduce_event(
        state,
        event(
            "run.failed",
            2,
            payload={
                "reason": "artifact_persistence_failed",
                "provider_calls": 2,
                "planner_calls": 1,
            },
        ),
    )

    assert state.status == "failed"
    assert state.usage.provider_calls == 2
    assert state.usage.planner_calls == 1


def test_pause_request_is_idempotently_true():
    state = reduce_event(snapshot(), event("run.created", 1))
    state = reduce_event(state, event("run.pause_requested", 2))
    state = reduce_event(state, event("run.pause_requested", 3))
    assert state.pause_requested is True
