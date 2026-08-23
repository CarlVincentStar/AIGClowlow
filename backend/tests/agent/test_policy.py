from dataclasses import FrozenInstanceError

import pytest

from app.agent.domain import Checkpoint, PlannerDecision, RunUsage
from app.agent.policy import AgentPolicy, PolicyContext, provider_call_allowed


def decision(tool: str, arguments: dict) -> PlannerDecision:
    return PlannerDecision(
        action="call_tool",
        tool_name=tool,
        arguments=arguments,
        reason_summary="bounded action",
        expected_observation="bounded facts",
    )


def test_policy_rejects_unknown_tool_and_protected_scope(run_snapshot):
    policy = AgentPolicy()
    unknown = policy.evaluate(run_snapshot, decision("shell.exec", {}), PolicyContext())
    assert unknown.code == "unknown_tool"
    protected = policy.evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [2], "candidate_count": 1}),
        PolicyContext(),
    )
    assert protected.code == "protected_scope"


def test_policy_allows_authorized_batch_with_remaining_budget(run_snapshot):
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [1], "candidate_count": 1}),
        PolicyContext(),
    )
    assert result.allowed is True
    assert result.code == "allowed"
    assert result.provider_call_cost == 1


@pytest.mark.parametrize("value", [True, "1", 1.0, -1, [1, 1], None, {"id": 1}])
def test_policy_rejects_malformed_segment_ids_without_raising(run_snapshot, value):
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": value, "candidate_count": 1}),
        PolicyContext(),
    )
    assert result.allowed is False
    assert result.code == "invalid_arguments"
    assert "secret" not in result.message


def test_policy_rejects_oversized_authorized_batch_with_exact_code(run_snapshot):
    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"protected_seg_ids": (), "authorized_editable_ids": tuple(range(21))}
            )
        }
    )
    result = AgentPolicy().evaluate(
        run,
        decision("rewrite.generate_candidates", {"segment_ids": list(range(21)), "candidate_count": 1}),
        PolicyContext(),
    )
    assert result.code == "batch_limit_exceeded"


def test_policy_segment_scope_denials_have_exact_codes(run_snapshot):
    protected = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [2], "candidate_count": 1}),
        PolicyContext(),
    )
    unauthorized = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [999], "candidate_count": 1}),
        PolicyContext(),
    )
    assert protected.code == "protected_scope"
    assert unauthorized.code == "unauthorized_scope"


def test_policy_argument_validation_precedes_scope_denials(run_snapshot):
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [2], "candidate_count": 4}),
        PolicyContext(),
    )
    assert result.code == "invalid_arguments"


def test_policy_checks_protected_before_unauthorized(run_snapshot):
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [2, 999], "candidate_count": 1}),
        PolicyContext(),
    )
    assert result.code == "protected_scope"


@pytest.mark.parametrize(
    ("context", "code"),
    [
        (PolicyContext(open_checkpoint=True), "open_checkpoint"),
        (PolicyContext(duplicate_idempotency_key=True), "duplicate_idempotency_key"),
    ],
)
def test_policy_global_guards_have_stable_precedence(run_snapshot, context, code):
    result = AgentPolicy().evaluate(run_snapshot, decision("document.inspect", {}), context)
    assert (result.allowed, result.code, result.provider_call_cost) == (False, code, 0)


@pytest.mark.parametrize("status", ["completed", "completed_with_errors", "cancelled", "failed"])
def test_policy_rejects_terminal_runs_with_exact_code(run_snapshot, status):
    result = AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"status": status}),
        decision("document.inspect", {}),
        PolicyContext(),
    )
    assert result.code == "terminal_run"


def test_policy_rejects_paused_run_with_exact_code(run_snapshot):
    result = AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"status": "paused"}),
        decision("document.inspect", {}),
        PolicyContext(),
    )
    assert result.code == "run_paused"


def test_policy_rejects_pause_and_cancel_requests(run_snapshot):
    assert AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"pause_requested": True}),
        decision("document.inspect", {}),
        PolicyContext(),
    ).code == "pause_requested"
    assert AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"cancel_requested": True}),
        decision("document.inspect", {}),
        PolicyContext(),
    ).code == "cancel_requested"


@pytest.mark.parametrize(
    ("usage", "context", "code"),
    [
        (RunUsage(steps=40), PolicyContext(), "step_budget_exhausted"),
        (RunUsage(planner_calls=21), PolicyContext(), "planner_budget_exhausted"),
        (RunUsage(replans=5), PolicyContext(), "replan_budget_exhausted"),
        (RunUsage(consecutive_no_progress=3), PolicyContext(), "no_progress_limit"),
        (RunUsage(), PolicyContext(elapsed_seconds=900), "wall_time_exhausted"),
    ],
)
def test_policy_enforces_frozen_budgets(run_snapshot, usage, context, code):
    result = AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"usage": usage}),
        decision("document.inspect", {}),
        context,
    )
    assert result.code == code


def test_policy_allows_exactly_max_planner_call_boundary(run_snapshot):
    result = AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"usage": RunUsage(planner_calls=20)}),
        decision("document.inspect", {}),
        PolicyContext(),
    )
    assert result.allowed is True


@pytest.mark.parametrize("count", [True, "1", 0, 4, 1.0])
def test_policy_validates_candidate_count(run_snapshot, count):
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.generate_candidates", {"segment_ids": [1], "candidate_count": count}),
        PolicyContext(),
    )
    assert result.code == "invalid_arguments"


def test_policy_rejects_provider_budget_and_computes_retry_default(run_snapshot):
    exhausted = AgentPolicy().evaluate(
        run_snapshot.model_copy(update={"usage": RunUsage(provider_calls=3)}),
        decision("rewrite.generate_candidates", {"segment_ids": [1], "candidate_count": 1}),
        PolicyContext(),
    )
    assert exhausted.code == "provider_budget_exhausted"
    retry = AgentPolicy().evaluate(
        run_snapshot,
        decision("rewrite.retry_segments", {"segment_ids": [1]}),
        PolicyContext(),
    )
    assert retry.allowed and retry.provider_call_cost == 1


@pytest.mark.parametrize("tool", ["rewrite.generate_candidates", "rewrite.retry_segments"])
@pytest.mark.parametrize("requested", [2, 3])
def test_policy_rejects_candidate_count_outside_frozen_run_limit(run_snapshot, tool, requested):
    result = AgentPolicy(candidate_count=1).evaluate(
        run_snapshot,
        decision(tool, {"segment_ids": [1], "candidate_count": requested}),
        PolicyContext(),
    )
    assert result.code == "invalid_arguments"
    assert result.provider_call_cost == 0


@pytest.mark.parametrize("tool", ["rewrite.generate_candidates", "rewrite.retry_segments"])
def test_policy_uses_frozen_run_candidate_count_not_constructor(run_snapshot, tool):
    result = AgentPolicy(candidate_count=3).evaluate(
        run_snapshot,
        decision(tool, {"segment_ids": [1], "candidate_count": 1}),
        PolicyContext(),
    )
    assert result.allowed is True
    assert result.provider_call_cost == 1


def test_policy_frozen_run_count_controls_exact_validation_default_and_cost(run_snapshot):
    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"candidate_count": 2}
            )
        }
    )
    policy = AgentPolicy(candidate_count=3)
    explicit = policy.evaluate(
        run,
        decision("rewrite.generate_candidates", {"segment_ids": [1], "candidate_count": 2}),
        PolicyContext(),
    )
    defaulted = policy.evaluate(
        run,
        decision("rewrite.retry_segments", {"segment_ids": [1]}),
        PolicyContext(),
    )

    assert explicit.allowed is True
    assert explicit.provider_call_cost == 2
    assert defaulted.allowed is True
    assert defaulted.provider_call_cost == 2


def test_provider_call_allowed_is_a_pure_single_call_gate(run_snapshot):
    executing = run_snapshot.model_copy(update={"status": "executing"})
    assert provider_call_allowed(executing.model_copy(update={"usage": RunUsage(provider_calls=2)}))
    assert not provider_call_allowed(executing.model_copy(update={"usage": RunUsage(provider_calls=3)}))
    assert not provider_call_allowed(executing.model_copy(update={"usage": RunUsage(provider_calls=4)}))
    assert provider_call_allowed(executing, reserved_calls=2)
    assert not provider_call_allowed(executing, reserved_calls=3)


@pytest.mark.parametrize(
    "status", ["queued", "planning", "awaiting_human", "paused", "completed", "failed"]
)
def test_provider_call_allowed_requires_executing_status(run_snapshot, status):
    assert provider_call_allowed(run_snapshot.model_copy(update={"status": status})) is False


def test_provider_call_allowed_rejects_checkpoint_pause_and_cancel(run_snapshot):
    checkpoint = Checkpoint(
        checkpoint_id="cp-1", kind="review", reason="Review.", allowed_resolutions=["approve"]
    )
    executing = run_snapshot.model_copy(update={"status": "executing"})
    assert not provider_call_allowed(executing.model_copy(update={"open_checkpoint": checkpoint}))
    assert not provider_call_allowed(executing.model_copy(update={"pause_requested": True}))
    assert not provider_call_allowed(executing.model_copy(update={"cancel_requested": True}))


def test_policy_control_actions_are_allowed_and_empty_cost(run_snapshot):
    for action in ("finish", "request_human"):
        result = AgentPolicy().evaluate(
            run_snapshot,
            PlannerDecision(
                action=action,
                reason_summary="bounded control",
                expected_observation="bounded outcome",
            ),
            PolicyContext(),
        )
        assert result.allowed and result.provider_call_cost == 0


def test_policy_result_and_context_are_frozen_and_messages_safe(run_snapshot):
    context = PolicyContext()
    assert context.elapsed_seconds == 0
    result = AgentPolicy().evaluate(
        run_snapshot,
        decision("document.inspect", {"note": "secret text"}),
        context,
    )
    with pytest.raises(FrozenInstanceError):
        context.elapsed_seconds = 1
    assert "secret" not in result.message
    assert "[" not in result.message
