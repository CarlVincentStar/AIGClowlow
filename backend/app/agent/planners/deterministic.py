from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..domain import AgentRunSnapshot, PlannerDecision
from .base import PlannerContext


_MAX_BATCH_SIZE = 20
_MAX_CANDIDATE_COUNT = 3
_INSPECT = "document.inspect"
_DIAGNOSTICS = "diagnostics.run"
_SCOPE = "rewrite.propose_scope"
_GENERATE = "rewrite.generate_candidates"
_EVALUATE = "quality.evaluate"
_RETRY = "rewrite.retry_segments"


def _decision(
    tool_name: str | None,
    *,
    action: str = "call_tool",
    arguments: dict[str, Any] | None = None,
    reason: str,
    observation: str,
) -> PlannerDecision:
    return PlannerDecision(
        action=action,
        tool_name=tool_name,
        arguments={} if arguments is None else arguments,
        reason_summary=reason,
        expected_observation=observation,
    )


def _fact(facts: Mapping[str, Any], tool_name: str) -> Mapping[str, Any] | None:
    value = facts.get(tool_name)
    return value if isinstance(value, Mapping) else None


def _ids(value: Any) -> tuple[int, ...] | None:
    if not isinstance(value, list):
        return None
    if any(type(item) is not int or item < 0 for item in value):
        return None
    if len(set(value)) != len(value):
        return None
    return tuple(value)


def _fact_ids(fact: Mapping[str, Any] | None, keys: tuple[str, ...]) -> tuple[int, ...] | None:
    if fact is None:
        return None
    for key in keys:
        if key in fact:
            return _ids(fact[key])
    return None


def _optional_fact_ids(
    fact: Mapping[str, Any] | None, keys: tuple[str, ...]
) -> tuple[int, ...] | None:
    """Missing result fields mean empty evidence; present malformed fields fail closed."""
    if fact is None:
        return None
    for key in keys:
        if key in fact:
            return _ids(fact[key])
    return ()


def _bounded_scope(
    run: AgentRunSnapshot, raw_ids: tuple[int, ...] | None
) -> tuple[int, ...] | None:
    if raw_ids is None:
        return None
    authorized = set(run.constraints.authorized_editable_ids)
    protected = set(run.constraints.protected_seg_ids)
    # Iterate the frozen source order, rather than model/fact order.
    return tuple(
        segment_id
        for segment_id in run.constraints.authorized_editable_ids
        if segment_id in raw_ids and segment_id in authorized and segment_id not in protected
    )[:_MAX_BATCH_SIZE]


def _human(reason: str = "Manual review is required for the bounded run.") -> PlannerDecision:
    return _decision(
        None,
        action="request_human",
        reason=reason,
        observation="A human checkpoint is required before automatic progress.",
    )


class DeterministicPlanner:
    name = "deterministic"

    def __init__(self, candidate_count: int = 1, batch_size: int = _MAX_BATCH_SIZE):
        if type(candidate_count) is not int or not 1 <= candidate_count <= _MAX_CANDIDATE_COUNT:
            raise ValueError("candidate_count must be between one and three")
        if type(batch_size) is not int or not 1 <= batch_size <= _MAX_BATCH_SIZE:
            raise ValueError("batch_size must be between one and twenty")
        self._candidate_count = candidate_count
        self._batch_size = batch_size

    async def propose(self, context: PlannerContext) -> PlannerDecision:
        facts = context.facts
        run = context.run
        if context.validation_error is not None:
            return _human("Planner output needs bounded human review.")

        # A quality fact is terminal evidence for this turn.  Handling it
        # first also means a recovered run cannot restart broad discovery.
        if _EVALUATE in facts:
            return self._after_quality(run, facts)

        if _INSPECT not in facts:
            return _decision(
                _INSPECT,
                arguments={},
                reason="Inspect the document structure before selecting work.",
                observation="Bounded document structure and editable segment facts.",
            )
        if _DIAGNOSTICS not in facts:
            return _decision(
                _DIAGNOSTICS,
                arguments={},
                reason="Run diagnostics before selecting the rewrite scope.",
                observation="Bounded diagnostics and a recommended scope.",
            )

        if _SCOPE not in facts:
            diagnostics = _fact(facts, _DIAGNOSTICS)
            inspect = _fact(facts, _INSPECT)
            if diagnostics is not None and "recommended_scope" in diagnostics:
                raw_scope = _ids(diagnostics["recommended_scope"])
            else:
                raw_scope = _fact_ids(inspect, ("editable_ids", "segment_ids"))
            scope = _bounded_scope(run, raw_scope)
            if not scope:
                return _human("No safe bounded scope was found for automatic progress.")
            return _decision(
                _SCOPE,
                arguments={"segment_ids": list(scope[: self._batch_size])},
                reason="Propose a bounded editable scope from visible evidence.",
                observation="A frozen-scope proposal for the selected segments.",
            )

        if _GENERATE not in facts:
            scope_fact = _fact(facts, _SCOPE)
            raw_scope = _fact_ids(scope_fact, ("proposed_ids", "proposed_scope", "segment_ids"))
            scope = _bounded_scope(run, raw_scope)
            if not scope:
                return _human("No safe bounded scope was found for candidate generation.")
            return _decision(
                _GENERATE,
                arguments={
                    "segment_ids": list(scope[: self._batch_size]),
                    "candidate_count": self._candidate_count,
                },
                reason="Generate bounded candidates for the approved scope.",
                observation="Candidate and integrity evidence for the selected segments.",
            )

        if _EVALUATE not in facts:
            generated = _fact(facts, _GENERATE)
            raw_scope = _fact_ids(generated, ("generated_ids", "generated", "segment_ids"))
            scope = _bounded_scope(run, raw_scope)
            if not scope:
                return _human("No safe generated scope was found for quality evaluation.")
            return _decision(
                _EVALUATE,
                arguments={"segment_ids": list(scope[: self._batch_size])},
                reason="Evaluate generated candidates against bounded quality evidence.",
                observation="Quality, integrity, and review-state evidence.",
            )

    def _after_quality(
        self, run: AgentRunSnapshot, facts: Mapping[str, Any]
    ) -> PlannerDecision:
        quality = _fact(facts, _EVALUATE)
        if quality is None:
            return _human("Quality evidence is malformed and needs human review.")
        hard = _optional_fact_ids(quality, ("hard_failure_ids",))
        review = _optional_fact_ids(quality, ("review_ids", "unresolved_review_ids"))
        retryable = _optional_fact_ids(quality, ("retryable_ids",))
        if hard is None or review is None or retryable is None:
            return _human("Quality evidence is incomplete and needs human review.")
        if hard:
            return _human("Integrity failures require a human checkpoint.")
        if review:
            return _human("Unresolved quality review requires a human checkpoint.")
        if _RETRY in facts:
            return _decision(
                None,
                action="finish",
                reason="The bounded retry has been observed; finish for final review.",
                observation="A final bounded review checkpoint can be presented.",
            )

        passed = set(_optional_fact_ids(quality, ("passed_ids",)) or ())
        hard_ids = set(hard)
        review_ids = set(review)
        protected = set(run.constraints.protected_seg_ids)
        retry_ids = set(retryable)
        retry_scope = tuple(
            segment_id
            for segment_id in run.constraints.authorized_editable_ids
            if segment_id in retry_ids
            and segment_id not in passed
            and segment_id not in hard_ids
            and segment_id not in review_ids
            and segment_id not in protected
        )[: self._batch_size]
        if retry_ids and not retry_scope:
            return _human("Retry evidence has no safe bounded segment scope.")
        if retry_scope:
            return _decision(
                _RETRY,
                arguments={
                    "segment_ids": list(retry_scope),
                    "candidate_count": self._candidate_count,
                },
                reason="Retry only explicitly retryable bounded segments.",
                observation="Retry evidence for the selected segments.",
            )
        return _decision(
            None,
            action="finish",
            reason="All bounded segments have a terminal quality outcome.",
            observation="A final bounded review checkpoint can be presented.",
        )
