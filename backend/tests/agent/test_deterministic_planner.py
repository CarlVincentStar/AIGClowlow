import pytest

from app.agent.planners.base import PlannerContext
from app.agent.planners.deterministic import DeterministicPlanner


@pytest.mark.asyncio
async def test_deterministic_planner_follows_evidence_sequence(run_snapshot):
    planner = DeterministicPlanner()
    context = PlannerContext(run=run_snapshot, facts={}, recent_events=[])
    assert (await planner.propose(context)).tool_name == "document.inspect"
    context = PlannerContext(
        run=run_snapshot, facts={"document.inspect": {"editable_ids": [1]}}, recent_events=[]
    )
    assert (await planner.propose(context)).tool_name == "diagnostics.run"
    context = PlannerContext(
        run=run_snapshot,
        facts={
            "document.inspect": {"editable_ids": [1]},
            "diagnostics.run": {"recommended_scope": [1]},
        },
        recent_events=[],
    )
    assert (await planner.propose(context)).tool_name == "rewrite.propose_scope"
    context = PlannerContext(
        run=run_snapshot,
        facts={
            "document.inspect": {"editable_ids": [1]},
            "diagnostics.run": {"recommended_scope": [1]},
            "rewrite.propose_scope": {"proposed_ids": [1]},
        },
        recent_events=[],
    )
    assert (await planner.propose(context)).tool_name == "rewrite.generate_candidates"
    context = PlannerContext(
        run=run_snapshot,
        facts={
            "document.inspect": {"editable_ids": [1]},
            "diagnostics.run": {"recommended_scope": [1]},
            "rewrite.propose_scope": {"proposed_ids": [1]},
            "rewrite.generate_candidates": {"generated_ids": [1]},
        },
        recent_events=[],
    )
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
        "evaluated_ids": [1],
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


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["generated", "segment_ids"])
async def test_deterministic_planner_rejects_generate_scope_aliases(run_snapshot, alias):
    facts = {
        "document.inspect": {"editable_ids": [1]},
        "diagnostics.run": {"recommended_scope": [1]},
        "rewrite.propose_scope": {"proposed_ids": [1]},
        "rewrite.generate_candidates": {alias: [1]},
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["proposed_scope", "segment_ids"])
async def test_deterministic_planner_rejects_proposed_scope_aliases(run_snapshot, alias):
    facts = {
        "document.inspect": {"editable_ids": [1]},
        "diagnostics.run": {"recommended_scope": [1]},
        "rewrite.propose_scope": {alias: [1]},
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["evaluated_scope", "segment_ids"])
async def test_deterministic_planner_rejects_quality_scope_aliases(run_snapshot, alias):
    quality = _quality(**{alias: [1]})
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": quality},
            recent_events=[],
        )
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
async def test_deterministic_planner_rejects_canonical_scope_alias_conflict(run_snapshot):
    facts = {
        "document.inspect": {"editable_ids": [1]},
        "diagnostics.run": {"recommended_scope": [1]},
        "rewrite.propose_scope": {"proposed_ids": [1], "segment_ids": [1]},
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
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
            "evaluated_ids": [1],
        },
    }
    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"candidate_count": 2}
            )
        }
    )
    result = await DeterministicPlanner(candidate_count=3).propose(
        PlannerContext(run=run, facts=facts, recent_events=[])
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
                update={
                    "protected_seg_ids": (),
                    "authorized_editable_ids": tuple(range(1, 31)),
                    "candidate_count": 2,
                }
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
    assert result.arguments == {"segment_ids": ids[:20], "candidate_count": 2}


@pytest.mark.asyncio
async def test_deterministic_planner_finishes_after_quality_pass(run_snapshot):
    facts = {"quality.evaluate": _quality()}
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
async def test_retry_fact_replaces_old_quality_and_requires_complete_evidence(run_snapshot):
    facts = {
        "quality.evaluate": _quality(retryable_ids=[1], passed_ids=[]),
        "rewrite.retry_segments": {
            "retried_ids": [1],
            "hard_failure_ids": [],
            "retryable_ids": [],
            "review_ids": [],
            "passed_ids": [1],
        },
    }
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "finish"
    facts["rewrite.retry_segments"]["passed_ids"] = []
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["hard_failure_ids", "retryable_ids", "review_ids", "passed_ids"])
async def test_retry_fact_requires_complete_classifications(run_snapshot, key):
    retry = {
        "retried_ids": [1],
        "hard_failure_ids": [],
        "retryable_ids": [],
        "review_ids": [],
        "passed_ids": [1],
    }
    del retry[key]
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": _quality(), "rewrite.retry_segments": retry},
            recent_events=[],
        )
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["hard_failure_ids", "retryable_ids", "review_ids"])
async def test_retry_fact_nonpassing_classifications_require_human(run_snapshot, key):
    retry = {
        "retried_ids": [1],
        "hard_failure_ids": [],
        "retryable_ids": [],
        "review_ids": [],
        "passed_ids": [],
    }
    retry[key] = [1]
    result = await DeterministicPlanner().propose(
        PlannerContext(
            run=run_snapshot,
            facts={"quality.evaluate": _quality(), "rewrite.retry_segments": retry},
            recent_events=[],
        )
    )
    assert result.action == "request_human"


async def _retry_case(run_snapshot, *, quality, retried, retry_quality):
    facts = {
        "quality.evaluate": quality,
        "rewrite.retry_segments": {"retried_ids": retried, **retry_quality},
    }
    return await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts=facts, recent_events=[])
    )


@pytest.mark.asyncio
async def test_retry_scope_must_equal_original_retryable_scope(run_snapshot):
    run = run_snapshot.model_copy(
        update={
            "constraints": run_snapshot.constraints.model_copy(
                update={"authorized_editable_ids": (1, 3), "protected_seg_ids": ()}
            )
        }
    )
    retry_quality = {
        "hard_failure_ids": [], "retryable_ids": [], "review_ids": [], "passed_ids": [1]
    }
    result = await _retry_case(
        run,
        quality=_quality(retryable_ids=[1, 3], passed_ids=[], evaluated_ids=[1, 3]),
        retried=[1],
        retry_quality=retry_quality,
    )
    assert result.action == "request_human"
    result = await _retry_case(
        run,
        quality=_quality(retryable_ids=[1], passed_ids=[], evaluated_ids=[1]),
        retried=[3],
        retry_quality={**retry_quality, "passed_ids": [3]},
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
async def test_original_hard_failure_blocks_retry_pass_from_finishing(run_snapshot):
    result = await _retry_case(
        run_snapshot,
        quality=_quality(hard_failure_ids=[1], passed_ids=[], evaluated_ids=[1]),
        retried=[1],
        retry_quality={
            "hard_failure_ids": [], "retryable_ids": [], "review_ids": [], "passed_ids": [1]
        },
    )
    assert result.action == "request_human"


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["unresolved_review_ids", "failed_ids", "retry_ids", "pass_ids"])
async def test_quality_classification_aliases_fail_closed(run_snapshot, alias):
    quality = _quality(**{alias: [1]})
    result = await DeterministicPlanner().propose(
        PlannerContext(run=run_snapshot, facts={"quality.evaluate": quality}, recent_events=[])
    )
    assert result.action == "request_human"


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


def test_planner_context_defensively_copies_and_freezes_inputs(run_snapshot):
    from app.agent.domain import AgentEvent

    source_facts = {"document.inspect": {"editable_ids": [1]}}
    source_events = [
        AgentEvent(
            run_id="run-1",
            sequence=1,
            step_id="step-1",
            event_type="run.created",
            summary="Created.",
        )
    ]
    context = PlannerContext(run=run_snapshot, facts=source_facts, recent_events=source_events)
    source_facts["document.inspect"]["editable_ids"].append(999)
    source_events.append(source_events[0])
    run_snapshot.status = "completed"
    assert list(context.facts["document.inspect"]["editable_ids"]) == [1]
    assert len(context.recent_events) == 1
    assert context.run.status == "planning"
    with pytest.raises(TypeError):
        context.facts["new"] = {}
    with pytest.raises(TypeError):
        context.facts["document.inspect"]["editable_ids"].append(2)
    with pytest.raises(TypeError):
        context.recent_events.append(source_events[0])
