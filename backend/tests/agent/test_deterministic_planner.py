import pytest

from app.agent.planners.base import PlannerContext
from app.agent.planners.deterministic import DeterministicPlanner


@pytest.mark.asyncio
async def test_deterministic_planner_follows_evidence_sequence(run_snapshot):
    planner = DeterministicPlanner()
    facts = {}
    context = PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    assert (await planner.propose(context)).tool_name == "document.inspect"
    facts["document.inspect"] = {"editable_ids": [1]}
    assert (await planner.propose(context)).tool_name == "diagnostics.run"
    facts["diagnostics.run"] = {"recommended_scope": [1]}
    assert (await planner.propose(context)).tool_name == "rewrite.propose_scope"
    facts["rewrite.propose_scope"] = {"proposed_ids": [1]}
    assert (await planner.propose(context)).tool_name == "rewrite.generate_candidates"
    facts["rewrite.generate_candidates"] = {"generated_ids": [1]}
    assert (await planner.propose(context)).tool_name == "quality.evaluate"


@pytest.mark.asyncio
async def test_deterministic_planner_requests_human_for_hard_failure(run_snapshot):
    context = PlannerContext(
        run=run_snapshot,
        facts={"quality.evaluate": {"hard_failure_ids": [1]}},
        recent_events=[],
    )
    result = await DeterministicPlanner().propose(context)
    assert result.action == "request_human"
    assert result.arguments == {}


def _quality(**overrides):
    values = {
        "hard_failure_ids": [],
        "retryable_ids": [],
        "review_ids": [],
        "passed_ids": [1],
    }
    values.update(overrides)
    return values


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["hard_failure_ids", "retryable_ids", "review_ids", "passed_ids"])
async def test_quality_missing_classification_is_human_review(run_snapshot, missing):
    facts = {"quality.evaluate": _quality()}
    del facts["quality.evaluate"][missing]
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_quality",
    [
        {},
        _quality(hard_failure_ids=["1"]),
        _quality(retryable_ids=["1"], passed_ids=[]),
        _quality(review_ids=["1"], passed_ids=[]),
        _quality(passed_ids=["1"]),
        _quality(hard_failure_ids=[1], passed_ids=[1]),
        _quality(hard_failure_ids=[], retryable_ids=[], review_ids=[], passed_ids=[]),
        _quality(retryable_ids=[999], passed_ids=[]),
    ],
)
async def test_quality_malformed_or_nonexclusive_classification_cannot_finish(
    run_snapshot, bad_quality
):
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": bad_quality},
            recent_events=[],
        )
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "expected_action"),
    [
        ("hard_failure_ids", "request_human"),
        ("review_ids", "request_human"),
        ("retryable_ids", "call_tool"),
        ("passed_ids", "finish"),
    ],
)
async def test_quality_valid_disjoint_classifications_are_respected(
    run_snapshot, field, expected_action
):
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={
                "quality.evaluate": (
                    _quality(**{field: [1]})
                    if field == "passed_ids"
                    else _quality(**{field: [1], "passed_ids": []})
                )
            },
            recent_events=[],
        )
    )
    assert result.action == expected_action
    if expected_action == "call_tool":
        assert result.tool_name == "rewrite.retry_segments"


@pytest.mark.asyncio
async def test_quality_requires_exact_generated_scope_coverage(run_snapshot):
    facts = {
        "rewrite.generate_candidates": {"generated_ids": [1]},
        "quality.evaluate": _quality(),
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "finish"

    facts["rewrite.generate_candidates"] = {"generated_ids": [1, 3]}
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
async def test_quality_requires_exact_evaluated_scope_coverage(run_snapshot):
    quality = _quality(evaluated_ids=[1])
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": quality},
            recent_events=[],
        )
    )
    assert result.action == "finish"

    quality["evaluated_ids"] = [1, 3]
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": quality},
            recent_events=[],
        )
    )
    assert result.action == "request_human"

    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"protected_seg_ids": (), "authorized_editable_ids": (1, 3)}
            )
        }
    )
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run,
            facts={
                "rewrite.generate_candidates": {"generated_ids": [1, 3]},
                "quality.evaluate": _quality(),
            },
            recent_events=[],
        )
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
async def test_deterministic_planner_retries_only_retryable_safe_ids(run_snapshot):
    facts = {
        "document.inspect": {"editable_ids": [1, 2, 3]},
        "diagnostics.run": {"recommended_scope": [1, 2, 3]},
        "rewrite.propose_scope": {"proposed_ids": [1, 2, 3]},
        "rewrite.generate_candidates": {"generated_ids": [1]},
        "quality.evaluate": {
            "retryable_ids": [1],
            "passed_ids": [],
            "review_ids": [],
            "hard_failure_ids": [],
        },
    }
    result = await DeterministicPlanner(candidate_count=2).propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.tool_name == "rewrite.retry_segments"
    assert result.arguments == {"segment_ids": [1], "candidate_count": 2}


@pytest.mark.asyncio
async def test_deterministic_planner_filters_protected_and_malformed_scope(run_snapshot):
    facts = {
        "document.inspect": {"editable_ids": [2, 99, "1"]},
        "diagnostics.run": {"recommended_scope": [2, 99, "1"]},
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"
    assert result.arguments == {}


@pytest.mark.asyncio
async def test_deterministic_planner_caps_batches_and_ignores_fact_candidate_count(run_snapshot):
    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"protected_seg_ids": (), "authorized_editable_ids": tuple(range(1, 31))}
            )
        }
    )
    ids = list(range(1, 31))
    facts = {
        "document.inspect": {"editable_ids": ids},
        "diagnostics.run": {"recommended_scope": ids},
        "rewrite.propose_scope": {"proposed_ids": ids},
    }
    result = await DeterministicPlanner(candidate_count=3).propose(
        PlannerContext(run=run, facts=facts, recent_events=[])
    )
    assert result.tool_name == "rewrite.generate_candidates"
    assert result.arguments == {"segment_ids": ids[:20], "candidate_count": 3}


@pytest.mark.asyncio
async def test_deterministic_planner_finishes_after_quality_pass(run_snapshot):
    facts = {"quality.evaluate": {"passed_ids": [1], "retryable_ids": [], "review_ids": [], "hard_failure_ids": []}}
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "finish"
    assert result.arguments == {}


@pytest.mark.asyncio
async def test_deterministic_planner_retries_quality_ids_with_no_broader_scope(run_snapshot):
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": _quality(retryable_ids=[1], passed_ids=[])},
            recent_events=[],
        )
    )
    assert result.tool_name == "rewrite.retry_segments"
    assert result.arguments == {"segment_ids": [1], "candidate_count": 1}


@pytest.mark.asyncio
async def test_deterministic_planner_halts_outside_scope_retry_evidence(run_snapshot):
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": _quality(retryable_ids=[999], passed_ids=[])},
            recent_events=[],
        )
    )
    assert result.action == "request_human"
    assert result.arguments == {}


@pytest.mark.asyncio
async def test_deterministic_planner_is_deterministic_and_does_not_mutate_context(run_snapshot):
    facts = {"document.inspect": {"editable_ids": [1]}}
    events = []
    context = PlannerContext(run=run_snapshot, facts=facts, recent_events=events)
    before = repr((facts, events))
    first = await DeterministicPlanner().propose(context)
    second = await DeterministicPlanner().propose(context)
    assert first == second
    assert repr((facts, events)) == before
