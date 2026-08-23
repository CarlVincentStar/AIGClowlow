from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from app.agent.domain import AgentRunSnapshot
from app.agent.planners.base import PlannerContext
from app.agent.planners.deterministic import DeterministicPlanner
from app.agent.policy import AgentPolicy, PolicyContext
from app.agent.repository import AgentRepository
from app.agent.tools.contracts import EmptyInput, ToolContext
from app.agent.tools.registry import ToolRegistry, build_tool_registry
from app.models.document import Document, QualityReport, Segment
from app.models.provider import RewriteResult
from app.services.segment_executor import (
    InMemoryProviderCallGate,
    ProviderCallBudgetExhausted,
    ProviderCallCancelled,
    ProviderCallRejected,
    QualityCheckFailed,
    QualityCheckRetry,
    rewrite_segment_with_retry,
)


class RecordingArtifactStore:
    def __init__(self):
        self.saved: list[Document] = []

    def save(self, document: Document, source_bytes: bytes | None = None) -> None:
        self.saved.append(document.model_copy(deep=True))


class RecordingProvider:
    def __init__(self, rewritten_text: str = "改写后的完整学术表达。"):
        self.calls: list[dict] = []
        self.rewritten_text = rewritten_text

    async def rewrite(self, text, language, strength, options):
        self.calls.append({"text": text, "options": dict(options)})
        return RewriteResult(
            rewritten_text=self.rewritten_text,
            raw={"private": "provider raw"},
            provider="test",
        )


def _run(*, authorized=(1, 3), protected=(2,)) -> AgentRunSnapshot:
    return AgentRunSnapshot(
        run_id="run-tools",
        doc_id="doc-tools",
        goal="Rewrite only the authorized scope.",
        constraints={
            "language": "zh",
            "strength": "light",
            "preset": "scientific_paper",
            "authorized_editable_ids": authorized,
            "protected_seg_ids": protected,
            "style_profile": "academic_natural",
            "change_density": "balanced",
        },
        budget={"max_provider_calls": 20},
        planner="deterministic",
        status="executing",
    )


def _document() -> Document:
    return Document(
        doc_id="doc-tools",
        filename="private-paper.docx",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="引言", protected=True),
            Segment(seg_id=1, type="paragraph", text="第一段私密原文。"),
            Segment(seg_id=2, type="paragraph", text="受保护的私密原文。", protected=True),
            Segment(
                seg_id=3,
                type="paragraph",
                text="第三段私密原文。",
                status="failed",
                error="old",
                failure_code="segment_execution_failed",
            ),
        ],
    )


async def _successful_executor(**kwargs):
    segment = kwargs["segment"]
    segment.quality_report = QualityReport(
        action="pass",
        evidence_level="provider_review",
        meaning_check_status="passed",
        integrity_status="passed",
    )
    return RewriteResult(
        rewritten_text=f"安全改写-{segment.seg_id}", raw={}, provider="test"
    )


@pytest.fixture
def registry() -> ToolRegistry:
    return build_tool_registry()


@pytest.fixture
def tool_context(registry) -> ToolContext:
    return ToolContext(
        run=_run(),
        document=_document(),
        provider=RecordingProvider(),
        artifact_store=RecordingArtifactStore(),
        segment_executor=_successful_executor,
        before_provider_call=InMemoryProviderCallGate(20),
        rewrite_concurrency=2,
        candidate_count=1,
        registry=registry,
    )


def test_registry_contains_only_the_six_v1_tools(registry):
    assert registry.names() == {
        "document.inspect",
        "diagnostics.run",
        "rewrite.propose_scope",
        "rewrite.generate_candidates",
        "quality.evaluate",
        "rewrite.retry_segments",
    }


def test_registry_rejects_duplicate_names(registry):
    tool = registry.get("document.inspect")
    with pytest.raises(ValueError, match="duplicate tool name"):
        ToolRegistry((tool, tool))


def test_every_registered_input_schema_forbids_extra_fields(registry):
    for name in registry.names():
        schema = registry.get(name).input_model.model_json_schema()
        assert schema["additionalProperties"] is False, name


@pytest.mark.asyncio
async def test_registry_rejects_unknown_tool_without_dynamic_import(tool_context):
    result = await tool_context.registry.execute(
        "package.module:dangerous", {}, tool_context
    )

    assert result.status == "rejected"
    assert result.error.code == "unknown_tool"


@pytest.mark.asyncio
async def test_registry_sanitizes_unhandled_tool_exception(tool_context):
    class ExplodingTool:
        name = "test.exploding"
        input_model = EmptyInput

        async def execute(self, arguments, context):
            raise RuntimeError("secret-provider-response")

    registry = ToolRegistry((ExplodingTool(),))
    result = await registry.execute("test.exploding", {}, tool_context)

    assert result.status == "failed"
    assert result.error.code == "tool_internal_error"
    assert "secret-provider-response" not in str(result.model_dump())


@pytest.mark.asyncio
async def test_generate_tool_refuses_protected_id_without_provider_call(tool_context):
    executor_calls = 0

    async def executor(**kwargs):
        nonlocal executor_calls
        executor_calls += 1
        return await _successful_executor(**kwargs)

    tool_context = tool_context.with_segment_executor(executor)
    result = await tool_context.registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [2], "candidate_count": 1},
        tool_context,
    )

    assert result.status == "rejected"
    assert result.error.code == "protected_scope"
    assert tool_context.provider.calls == []
    assert executor_calls == 0


@pytest.mark.asyncio
async def test_generate_tool_refuses_unauthorized_id_without_provider_call(tool_context):
    result = await tool_context.registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [999], "candidate_count": 1},
        tool_context,
    )

    assert result.status == "rejected"
    assert result.error.code == "unauthorized_scope"
    assert tool_context.provider.calls == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"segment_ids": [1], "candidate_count": 1, "extra": True},
        {"segmentIds": [1], "candidate_count": 1},
        {"segment_ids": [1, 1], "candidate_count": 1},
        {"segment_ids": [True], "candidate_count": 1},
        {"segment_ids": list(range(21)), "candidate_count": 1},
        {"segment_ids": [1], "candidate_count": True},
        {"segment_ids": [1], "candidate_count": 2},
    ],
)
@pytest.mark.asyncio
async def test_generate_tool_fails_closed_on_invalid_arguments(tool_context, arguments):
    result = await tool_context.registry.execute(
        "rewrite.generate_candidates", arguments, tool_context
    )

    assert result.status == "rejected"
    assert result.error.code == "invalid_arguments"
    assert tool_context.provider.calls == []


@pytest.mark.asyncio
async def test_inspect_returns_counts_and_ids_without_document_text(tool_context):
    result = await tool_context.registry.execute("document.inspect", {}, tool_context)

    assert result.status == "succeeded"
    assert result.facts["editable_ids"] == [1, 3]
    assert result.facts["protected_seg_ids"] == [0, 2]
    assert result.facts["segment_count"] == 4
    assert result.facts["editable_count"] == 2
    assert result.facts["protected_count"] == 2
    assert result.facts["language"] == "zh"
    assert result.facts["heading_ids"] == [0]
    assert result.facts["heading_count"] == 1
    dumped = str(result.model_dump())
    assert "私密" not in dumped
    assert "private-paper" not in dumped
    assert "text" not in result.facts


@pytest.mark.asyncio
async def test_inspect_reports_document_language_not_run_rewrite_language(
    tool_context,
):
    tool_context.document.language = "en"

    result = await tool_context.registry.execute("document.inspect", {}, tool_context)

    assert tool_context.run.constraints.language == "zh"
    assert result.facts["language"] == "en"


@pytest.mark.asyncio
async def test_diagnostics_returns_bounded_scope_and_evidence_not_previews(tool_context):
    result = await tool_context.registry.execute("diagnostics.run", {}, tool_context)

    assert result.status == "succeeded"
    assert result.facts["recommended_scope"] == [1, 3]
    assert result.facts["evidence_available"] is True
    assert len(result.evidence_refs) == 1
    assert "私密" not in str(result.model_dump())


@pytest.mark.asyncio
async def test_propose_scope_returns_only_canonical_scope_fact(tool_context):
    result = await tool_context.registry.execute(
        "rewrite.propose_scope", {"segment_ids": [3, 1]}, tool_context
    )

    assert result.status == "succeeded"
    assert result.facts == {"proposed_ids": [3, 1], "proposed_count": 2}


@pytest.mark.asyncio
async def test_generate_isolates_segment_failure_and_persists_safe_facts(
    tool_context,
):
    secret = "provider-secret-error-body"

    async def executor(**kwargs):
        segment = kwargs["segment"]
        if segment.seg_id == 3:
            raise RuntimeError(secret)
        return await _successful_executor(**kwargs)

    tool_context = tool_context.with_segment_executor(executor)
    result = await tool_context.registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1, 3], "candidate_count": 1},
        tool_context,
    )

    assert result.status == "partial"
    assert result.facts == {
        "generated_ids": [1, 3],
        "generated_count": 1,
        "failed_ids": [3],
        "failed_count": 1,
        "candidate_count": 1,
    }
    assert tool_context.document.segments[1].status == "done"
    assert tool_context.document.segments[3].status == "failed"
    assert tool_context.document.segments[3].error == "segment rewrite failed"
    assert secret not in str(result.model_dump())
    assert len(tool_context.artifact_store.saved) == 1


@pytest.mark.asyncio
async def test_generate_passes_only_distilled_style_control_to_executor(
    registry,
):
    seen = {}
    durable_prompt = (
        "风格：自然学术表达。减少模板化连接词，保持正式、克制、可复核。\n"
        "均衡改写密度：在保留原意的前提下调整句式、节奏和连接方式。\n"
        "硬性边界：不新增事实、案例、数据、作者、引用、实验结果或结论。"
    )

    async def executor(**kwargs):
        seen.update(kwargs)
        return await _successful_executor(**kwargs)

    context = ToolContext(
        run=_run(),
        document=_document(),
        provider=RecordingProvider(),
        artifact_store=RecordingArtifactStore(),
        segment_executor=executor,
        before_provider_call=InMemoryProviderCallGate(2),
        rewrite_concurrency=1,
        candidate_count=1,
        registry=registry,
        style_prompt_override=durable_prompt,
    )

    result = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 1},
        context,
    )

    assert result.status == "succeeded"
    assert seen["style_prompt_override"] == durable_prompt
    assert seen["style_sample"] is None
    assert "私密" not in str(result.model_dump())


@pytest.mark.asyncio
async def test_generate_all_failures_return_stable_safe_error(tool_context):
    async def executor(**kwargs):
        raise RuntimeError("api-key-and-provider-body")

    context = tool_context.with_segment_executor(executor)
    result = await context.registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 1},
        context,
    )

    assert result.status == "failed"
    assert result.error.code == "segment_execution_failed"
    assert result.error.retryable is True
    assert "api-key" not in str(result.model_dump())


@pytest.mark.asyncio
async def test_quality_classification_is_complete_disjoint_and_demo_never_passes(
    tool_context,
):
    segment_one = next(item for item in tool_context.document.segments if item.seg_id == 1)
    segment_three = next(item for item in tool_context.document.segments if item.seg_id == 3)
    segment_one.status = "done"
    segment_one.rewritten = "demo rewrite"
    segment_one.quality_report = QualityReport(
        action="pass",
        evidence_level="demo",
        meaning_check_status="not_checked",
        integrity_status="passed",
    )
    segment_three.status = "failed"
    segment_three.quality_report = None

    result = await tool_context.registry.execute(
        "quality.evaluate", {"segment_ids": [1, 3]}, tool_context
    )

    assert result.status == "succeeded"
    assert result.facts == {
        "evaluated_ids": [1, 3],
        "evaluated_count": 2,
        "hard_failure_ids": [],
        "retryable_ids": [3],
        "review_ids": [1],
        "passed_ids": [],
    }
    groups = [
        set(result.facts[name])
        for name in (
            "hard_failure_ids",
            "retryable_ids",
            "review_ids",
            "passed_ids",
        )
    ]
    assert set().union(*groups) == {1, 3}
    assert all(
        not left & right
        for index, left in enumerate(groups)
        for right in groups[index + 1 :]
    )


@pytest.mark.asyncio
async def test_quality_classifies_integrity_failure_as_hard_failure(tool_context):
    segment = next(item for item in tool_context.document.segments if item.seg_id == 1)
    segment.status = "done"
    segment.rewritten = "tampered"
    segment.quality_report = QualityReport(
        action="retry",
        evidence_level="local_heuristic",
        integrity_status="failed",
        integrity_issues=["number_changed"],
    )

    result = await tool_context.registry.execute(
        "quality.evaluate", {"segment_ids": [1]}, tool_context
    )

    assert result.facts["hard_failure_ids"] == [1]
    assert result.facts["retryable_ids"] == []


@pytest.mark.parametrize(
    ("report_values", "status", "rewritten", "expected_group"),
    [
        (
            {"action": "pass", "meaning_check_status": "failed", "integrity_status": "passed"},
            "done",
            "rewrite",
            "hard_failure_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "passed", "integrity_status": "failed"},
            "done",
            "rewrite",
            "hard_failure_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "needs_review", "integrity_status": "passed"},
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "not_checked", "integrity_status": "passed"},
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "passed", "integrity_status": "not_checked"},
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "pass", "evidence_level": "demo", "meaning_check_status": "passed", "integrity_status": "passed"},
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "review", "meaning_check_status": "passed", "integrity_status": "passed"},
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "review", "meaning_check_status": "passed", "integrity_status": "passed"},
            "failed",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "needs_review", "integrity_status": "passed"},
            "failed",
            "rewrite",
            "review_ids",
        ),
        (
            {"action": "pass", "meaning_check_status": "passed", "integrity_status": "passed"},
            "done",
            "",
            "review_ids",
        ),
        (
            {
                "action": "pass",
                "evidence_level": "local_heuristic",
                "meaning_check_status": "passed",
                "integrity_status": "passed",
            },
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {
                "action": "pass",
                "evidence_level": "external_detector",
                "meaning_check_status": "passed",
                "integrity_status": "passed",
            },
            "done",
            "rewrite",
            "review_ids",
        ),
        (
            {
                "action": "pass",
                "evidence_level": "provider_review",
                "meaning_check_status": "passed",
                "integrity_status": "passed",
            },
            "done",
            "rewrite",
            "passed_ids",
        ),
    ],
)
@pytest.mark.asyncio
async def test_quality_classification_requires_complete_positive_evidence(
    tool_context, report_values, status, rewritten, expected_group
):
    segment = next(item for item in tool_context.document.segments if item.seg_id == 1)
    segment.status = status
    segment.rewritten = rewritten
    segment.quality_report = QualityReport(**report_values)

    result = await tool_context.registry.execute(
        "quality.evaluate", {"segment_ids": [1]}, tool_context
    )

    groups = (
        "hard_failure_ids",
        "retryable_ids",
        "review_ids",
        "passed_ids",
    )
    assert result.facts[expected_group] == [1]
    assert sum(len(result.facts[group]) for group in groups) == 1


@pytest.mark.asyncio
async def test_retry_rejects_segment_without_failed_or_retry_quality_state(tool_context):
    segment = next(item for item in tool_context.document.segments if item.seg_id == 1)
    segment.status = "done"
    segment.quality_report = QualityReport(
        action="pass", evidence_level="local_heuristic", integrity_status="passed"
    )

    result = await tool_context.registry.execute(
        "rewrite.retry_segments",
        {"segment_ids": [1], "candidate_count": 1},
        tool_context,
    )

    assert result.status == "rejected"
    assert result.error.code == "retry_not_allowed"
    assert tool_context.provider.calls == []


@pytest.mark.asyncio
async def test_retry_returns_fresh_canonical_classification(tool_context):
    segment = next(item for item in tool_context.document.segments if item.seg_id == 3)
    segment.status = "failed"

    result = await tool_context.registry.execute(
        "rewrite.retry_segments",
        {"segment_ids": [3]},
        tool_context,
    )

    assert result.status == "succeeded"
    assert result.facts == {
        "retried_ids": [3],
        "retried_count": 1,
        "failed_count": 0,
        "hard_failure_ids": [],
        "retryable_ids": [],
        "review_ids": [],
        "passed_ids": [3],
    }
    assert segment.status == "done"


def test_tool_context_defensively_copies_repository_run(registry):
    original = _run()
    context = ToolContext(
        run=original,
        document=_document(),
        provider=RecordingProvider(),
        artifact_store=RecordingArtifactStore(),
        segment_executor=_successful_executor,
        rewrite_concurrency=1,
        candidate_count=1,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(1),
    )

    context.run.usage.provider_calls = 7

    assert original.usage.provider_calls == 0
    assert context.run is not original
    with pytest.raises(ValidationError):
        context.run.constraints.authorized_editable_ids = (999,)


def test_tool_context_rejects_missing_provider_gate(registry):
    provider = RecordingProvider()
    with pytest.raises(ValueError, match="before_provider_call"):
        ToolContext(
            run=_run(),
            document=_document(),
            provider=provider,
            artifact_store=RecordingArtifactStore(),
            segment_executor=_successful_executor,
            rewrite_concurrency=1,
            candidate_count=1,
            registry=registry,
            before_provider_call=None,
        )
    assert provider.calls == []


@pytest.mark.asyncio
async def test_frozen_candidate_count_ignores_later_live_settings_change(
    monkeypatch, registry
):
    from app.config import get_settings

    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")
    get_settings.cache_clear()
    run = AgentRunSnapshot(
        run_id="run-frozen-candidates",
        doc_id="doc-frozen-candidates",
        goal="Use the frozen candidate limit.",
        constraints={
            "language": "zh",
            "strength": "strong",
            "candidate_count": 2,
            "authorized_editable_ids": [1],
        },
        budget={"max_provider_calls": 10},
        planner="deterministic",
        status="executing",
    )
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document = Document(
        doc_id="doc-frozen-candidates",
        filename="paper.docx",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            segment,
        ],
    )
    provider = RecordingProvider("围绕这一方法，现有研究更关注其在不同样本中的适用边界。")
    context = ToolContext(
        run=run,
        document=document,
        provider=provider,
        artifact_store=RecordingArtifactStore(),
        segment_executor=rewrite_segment_with_retry,
        rewrite_concurrency=1,
        candidate_count=2,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(10),
    )

    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "3")
    get_settings.cache_clear()
    result = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 2},
        context,
    )

    assert result.status == "succeeded"
    assert len(provider.calls) == 2
    assert {call["options"]["candidate_count"] for call in provider.calls} == {2}
    assert result.facts["candidate_count"] == 2
    assert segment.quality_report is not None
    assert segment.quality_report.candidate_count == 2


@pytest.mark.asyncio
async def test_recovered_run_is_the_only_candidate_authority_end_to_end(
    tmp_path, monkeypatch, registry
):
    from app.config import get_settings

    database = tmp_path / "agent.sqlite3"
    repository = AgentRepository(database)
    repository.initialize()
    repository.create_run(
        AgentRunSnapshot(
            run_id="run-recovered-candidates",
            doc_id="doc-recovered-candidates",
            goal="Use the recovered frozen candidate limit.",
            constraints={
                "language": "zh",
                "strength": "strong",
                "candidate_count": 2,
                "authorized_editable_ids": [1],
            },
            budget={"max_provider_calls": 10},
            planner="deterministic",
            status="executing",
        )
    )
    restored = AgentRepository(database).get_run("run-recovered-candidates")
    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "3")
    get_settings.cache_clear()

    facts = {
        "document.inspect": {"editable_ids": [1]},
        "diagnostics.run": {"recommended_scope": [1]},
        "rewrite.propose_scope": {"proposed_ids": [1]},
    }
    decision = await DeterministicPlanner(candidate_count=1).propose(
        PlannerContext(run=restored, facts=facts, recent_events=[])
    )
    approval = AgentPolicy(candidate_count=3).evaluate(
        restored, decision, PolicyContext()
    )
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document = Document(
        doc_id=restored.doc_id,
        filename="paper.docx",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            segment,
        ],
    )
    provider = RecordingProvider(
        "围绕这一方法，现有研究更关注其在不同样本中的适用边界。"
    )
    context = ToolContext(
        run=restored,
        document=document,
        provider=provider,
        artifact_store=RecordingArtifactStore(),
        segment_executor=rewrite_segment_with_retry,
        rewrite_concurrency=1,
        candidate_count=restored.constraints.candidate_count,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(10),
    )
    result = await registry.execute(decision.tool_name, decision.arguments, context)

    assert decision.arguments["candidate_count"] == 2
    assert approval.allowed is True
    assert approval.provider_call_cost == 2
    assert result.facts["candidate_count"] == 2
    assert len(provider.calls) == 2
    assert {call["options"]["candidate_count"] for call in provider.calls} == {2}


@pytest.mark.parametrize(
    ("strength", "heading"),
    [
        ("strong", "方法"),
        ("strong", None),
        ("light", "文献综述"),
    ],
)
@pytest.mark.asyncio
async def test_frozen_candidate_upper_bound_keeps_single_candidate_sections(
    strength, heading
):
    provider = RecordingProvider("围绕这一方法，现有研究更关注其适用边界。")
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document_segments = [segment]
    if heading is not None:
        document_segments.insert(
            0, Segment(seg_id=0, type="heading", level=1, text=heading)
        )
    document = Document(
        doc_id="doc-single-candidate",
        filename="paper.docx",
        language="zh",
        segments=document_segments,
    )

    await rewrite_segment_with_retry(
        provider=provider,
        document=document,
        segment=segment,
        language="zh",
        strength=strength,
        preset="scientific_paper",
        protected_terms=[],
        style_profile="academic_natural",
        change_density="balanced",
        style_sample=None,
        before_provider_call=InMemoryProviderCallGate(3),
        candidate_count_override=3,
    )

    assert len(provider.calls) == 1
    assert provider.calls[0]["options"]["candidate_count"] == 1
    assert segment.quality_report is not None
    assert segment.quality_report.candidate_count == 1


@pytest.mark.asyncio
async def test_artifact_failure_rolls_back_every_requested_segment(registry):
    class FailingStore:
        def save(self, document, source_bytes=None):
            raise OSError("disk details must not escape")

    document = _document()
    before = {
        segment.seg_id: segment.model_dump(mode="python")
        for segment in document.segments
        if segment.seg_id in {1, 3}
    }
    context = ToolContext(
        run=_run(),
        document=document,
        provider=RecordingProvider(),
        artifact_store=FailingStore(),
        segment_executor=_successful_executor,
        rewrite_concurrency=2,
        candidate_count=1,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(4),
    )

    result = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1, 3], "candidate_count": 1},
        context,
    )

    assert result.status == "failed"
    assert result.error.code == "artifact_persistence_failed"
    assert result.mutations == []
    after = {
        segment.seg_id: segment.model_dump(mode="python")
        for segment in document.segments
        if segment.seg_id in {1, 3}
    }
    assert after == before
    assert next(item for item in document.segments if item.seg_id == 3).failure_code == (
        "segment_execution_failed"
    )


@pytest.mark.parametrize(
    ("exception", "code", "retryable", "checkpoint_reason"),
    [
        (QualityCheckFailed("secret hard detail"), "quality_hard_failure", False, "quality_hard_failure"),
        (QualityCheckRetry("secret retry detail"), "quality_retry_exhausted", True, "quality_retry_exhausted"),
        (ProviderCallRejected("secret rejection detail"), "provider_call_rejected", False, "provider_call_rejected"),
        (ProviderCallBudgetExhausted("secret budget detail"), "provider_budget_exhausted", False, "provider_budget_exhausted"),
        (ProviderCallCancelled("secret cancel detail"), "provider_call_cancelled", False, "run_cancelled"),
    ],
)
@pytest.mark.asyncio
async def test_segment_executor_exceptions_have_typed_safe_results(
    registry, exception, code, retryable, checkpoint_reason
):
    executor_calls = 0

    async def executor(**kwargs):
        nonlocal executor_calls
        executor_calls += 1
        raise exception

    context = ToolContext(
        run=_run(authorized=(1,), protected=()),
        document=_document(),
        provider=RecordingProvider(),
        artifact_store=RecordingArtifactStore(),
        segment_executor=executor,
        rewrite_concurrency=1,
        candidate_count=1,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(2),
    )

    result = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 1},
        context,
    )

    assert result.status == "failed"
    assert result.error.code == code
    assert result.error.retryable is retryable
    assert result.error.checkpoint_reason == checkpoint_reason
    assert "secret" not in str(result.model_dump())
    segment = next(item for item in context.document.segments if item.seg_id == 1)
    assert segment.failure_code == code
    if isinstance(exception, QualityCheckFailed):
        assert segment.quality_report is not None
        assert segment.quality_report.action == "fail"
    evaluated = await registry.execute(
        "quality.evaluate", {"segment_ids": [1]}, context
    )
    if isinstance(exception, QualityCheckRetry):
        assert evaluated.facts["retryable_ids"] == [1]
    elif isinstance(exception, QualityCheckFailed):
        assert evaluated.facts["hard_failure_ids"] == [1]
        assert evaluated.facts["retryable_ids"] == []
    else:
        assert evaluated.facts["review_ids"] == [1]
        assert evaluated.facts["retryable_ids"] == []

    if not retryable:
        retried = await registry.execute(
            "rewrite.retry_segments", {"segment_ids": [1]}, context
        )
        assert retried.status == "rejected"
        assert retried.error.code == "retry_not_allowed"
        assert executor_calls == 1


@pytest.mark.asyncio
async def test_real_integrity_retry_is_persisted_as_hard_and_cannot_retry(registry):
    class IntegrityBreakingProvider(RecordingProvider):
        async def rewrite(self, text, language, strength, options):
            self.calls.append({"text": text, "options": dict(options)})
            return RewriteResult(
                rewritten_text="研究于2021年覆盖200家企业。",
                raw={},
                provider="test",
            )

    provider = IntegrityBreakingProvider()
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="研究于2020年覆盖100家企业。",
    )
    document = Document(
        doc_id="doc-real-hard-quality",
        filename="paper.docx",
        language="zh",
        segments=[segment],
    )
    run = AgentRunSnapshot(
        run_id="run-real-hard-quality",
        doc_id=document.doc_id,
        goal="Preserve integrity.",
        constraints={
            "language": "zh",
            "strength": "light",
            "authorized_editable_ids": [1],
        },
        budget={"max_provider_calls": 10},
        planner="deterministic",
        status="executing",
    )
    context = ToolContext(
        run=run,
        document=document,
        provider=provider,
        artifact_store=RecordingArtifactStore(),
        segment_executor=rewrite_segment_with_retry,
        rewrite_concurrency=1,
        candidate_count=1,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(10),
    )

    generated = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 1},
        context,
    )
    evaluated = await registry.execute(
        "quality.evaluate", {"segment_ids": [1]}, context
    )
    retried = await registry.execute(
        "rewrite.retry_segments", {"segment_ids": [1]}, context
    )

    assert generated.error.code == "quality_hard_failure"
    assert generated.error.retryable is False
    assert segment.failure_code == "quality_hard_failure"
    assert segment.quality_report is not None
    assert segment.quality_report.integrity_status == "failed"
    assert evaluated.facts["hard_failure_ids"] == [1]
    assert evaluated.facts["retryable_ids"] == []
    assert retried.status == "rejected"
    assert retried.error.code == "retry_not_allowed"
    assert len(provider.calls) == 3


@pytest.mark.parametrize(
    "report_values",
    [
        {"action": "fail", "meaning_check_status": "passed", "integrity_status": "passed"},
        {"action": "retry", "meaning_check_status": "failed", "integrity_status": "passed"},
        {"action": "retry", "meaning_check_status": "passed", "integrity_status": "failed"},
    ],
)
@pytest.mark.asyncio
async def test_quality_retry_with_existing_hard_report_maps_to_hard_failure(
    registry, report_values
):
    async def executor(**kwargs):
        kwargs["segment"].quality_report = QualityReport(
            evidence_level="provider_review",
            **report_values,
        )
        raise QualityCheckRetry("secret detail")

    context = ToolContext(
        run=_run(authorized=(1,), protected=()),
        document=_document(),
        provider=RecordingProvider(),
        artifact_store=RecordingArtifactStore(),
        segment_executor=executor,
        rewrite_concurrency=1,
        candidate_count=1,
        registry=registry,
        before_provider_call=InMemoryProviderCallGate(2),
    )

    result = await registry.execute(
        "rewrite.generate_candidates",
        {"segment_ids": [1], "candidate_count": 1},
        context,
    )

    assert result.error.code == "quality_hard_failure"
    assert result.error.retryable is False
    assert context.document.segments[1].failure_code == "quality_hard_failure"


@pytest.mark.asyncio
async def test_retry_tool_rejects_hard_report_even_with_retryable_failure_code(
    tool_context,
):
    executor_calls = 0

    async def executor(**kwargs):
        nonlocal executor_calls
        executor_calls += 1
        return await _successful_executor(**kwargs)

    segment = next(item for item in tool_context.document.segments if item.seg_id == 1)
    segment.status = "failed"
    segment.failure_code = "quality_retry_exhausted"
    segment.quality_report = QualityReport(
        action="retry",
        evidence_level="provider_review",
        meaning_check_status="passed",
        integrity_status="failed",
    )
    context = tool_context.with_segment_executor(executor)

    result = await context.registry.execute(
        "rewrite.retry_segments", {"segment_ids": [1]}, context
    )

    assert result.status == "rejected"
    assert result.error.code == "retry_not_allowed"
    assert executor_calls == 0


@pytest.mark.asyncio
async def test_mixed_failure_priority_is_independent_of_requested_id_order(registry):
    failures = (
        ("provider_call_cancelled", lambda: ProviderCallCancelled("cancel secret")),
        ("provider_call_rejected", lambda: ProviderCallRejected("reject secret")),
        ("provider_budget_exhausted", lambda: ProviderCallBudgetExhausted("budget secret")),
        ("quality_hard_failure", lambda: QualityCheckFailed("quality hard secret")),
        ("quality_retry_exhausted", lambda: QualityCheckRetry("quality retry secret")),
        ("segment_execution_failed", lambda: RuntimeError("generic secret")),
    )

    async def execute(ids):
        factories = {index: factory for index, (_, factory) in enumerate(failures)}

        async def executor(**kwargs):
            raise factories[kwargs["segment"].seg_id]()

        document = Document(
            doc_id="doc-priority",
            filename="paper.docx",
            segments=[
                Segment(seg_id=index, type="paragraph", text=f"segment-{index}")
                for index in range(len(failures))
            ],
        )
        run = AgentRunSnapshot(
            run_id="run-priority",
            doc_id=document.doc_id,
            goal="Return one stable top-level failure.",
            constraints={
                "language": "zh",
                "strength": "light",
                "authorized_editable_ids": list(range(len(failures))),
            },
            budget={"max_provider_calls": 20},
            planner="deterministic",
            status="executing",
        )
        context = ToolContext(
            run=run,
            document=document,
            provider=RecordingProvider(),
            artifact_store=RecordingArtifactStore(),
            segment_executor=executor,
            rewrite_concurrency=6,
            candidate_count=1,
            registry=registry,
            before_provider_call=InMemoryProviderCallGate(20),
        )
        return await registry.execute(
            "rewrite.generate_candidates",
            {"segment_ids": ids, "candidate_count": 1},
            context,
        )

    for priority_index, (expected_code, _) in enumerate(failures):
        ids = list(range(priority_index, len(failures)))
        forward = await execute(ids)
        reversed_result = await execute(list(reversed(ids)))

        assert forward == reversed_result
        assert forward.error.code == expected_code


class FirstNoOpThenCleanProvider(RecordingProvider):
    async def rewrite(self, text, language, strength, options):
        self.calls.append({"text": text, "options": dict(options)})
        rewritten = text if len(self.calls) == 1 else "完全不同的安全改写内容。"
        return RewriteResult(rewritten_text=rewritten, raw={}, provider="test")


@pytest.mark.asyncio
async def test_one_remaining_call_blocks_quality_retry_before_second_provider_call():
    provider = FirstNoOpThenCleanProvider()
    gate = InMemoryProviderCallGate(1)
    segment = Segment(seg_id=1, type="paragraph", text="需要进行改写的原始学术段落。")
    document = Document(
        doc_id="gate-doc",
        filename="gate.docx",
        language="zh",
        segments=[segment],
    )

    with pytest.raises(ProviderCallBudgetExhausted):
        await rewrite_segment_with_retry(
            provider=provider,
            document=document,
            segment=segment,
            language="zh",
            strength="light",
            preset="scientific_paper",
            protected_terms=[],
            style_profile="academic_natural",
            change_density="balanced",
            style_sample=None,
            before_provider_call=gate,
        )

    assert len(provider.calls) == 1
    assert gate.reserved_calls == 1


@pytest.mark.asyncio
async def test_one_remaining_call_blocks_second_best_of_n_candidate(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")
    get_settings.cache_clear()
    provider = RecordingProvider("完全重组后的学术表达，仍保留原有论点。")
    gate = InMemoryProviderCallGate(1)
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document = Document(
        doc_id="candidate-gate-doc",
        filename="gate.docx",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            segment,
        ],
    )

    with pytest.raises(ProviderCallBudgetExhausted):
        await rewrite_segment_with_retry(
            provider=provider,
            document=document,
            segment=segment,
            language="zh",
            strength="strong",
            preset="scientific_paper",
            protected_terms=[],
            style_profile="academic_natural",
            change_density="balanced",
            style_sample=None,
            before_provider_call=gate,
        )

    assert len(provider.calls) == 1
    assert gate.reserved_calls == 1


@pytest.mark.asyncio
async def test_atomic_gate_caps_concurrent_segment_provider_calls():
    class ConcurrencyProvider(RecordingProvider):
        async def rewrite(self, text, language, strength, options):
            self.calls.append({"text": text, "options": dict(options)})
            return RewriteResult(
                rewritten_text=f"经调整后，{text}的表达更加清晰。",
                raw={},
                provider="test",
            )

    provider = ConcurrencyProvider()
    gate = InMemoryProviderCallGate(2)
    document = Document(
        doc_id="concurrent-gate-doc",
        filename="gate.docx",
        language="zh",
        segments=[
            Segment(seg_id=index, type="paragraph", text=f"原始学术段落{index}。")
            for index in range(1, 4)
        ],
    )

    outcomes = await asyncio.gather(
        *(
            rewrite_segment_with_retry(
                provider=provider,
                document=document,
                segment=segment,
                language="zh",
                strength="light",
                preset="scientific_paper",
                protected_terms=[],
                style_profile="academic_natural",
                change_density="balanced",
                style_sample=None,
                before_provider_call=gate,
            )
            for segment in document.segments
        ),
        return_exceptions=True,
    )

    assert len(provider.calls) == 2
    assert gate.reserved_calls == 2
    assert sum(isinstance(item, ProviderCallBudgetExhausted) for item in outcomes) == 1


@pytest.mark.asyncio
async def test_cancelled_gate_prevents_every_new_provider_call():
    provider = RecordingProvider()
    gate = InMemoryProviderCallGate(3)
    await gate.cancel()
    segment = Segment(seg_id=1, type="paragraph", text="原始段落。")
    document = Document(
        doc_id="cancel-gate-doc",
        filename="gate.docx",
        language="zh",
        segments=[segment],
    )

    with pytest.raises(ProviderCallCancelled):
        await rewrite_segment_with_retry(
            provider=provider,
            document=document,
            segment=segment,
            language="zh",
            strength="light",
            preset="scientific_paper",
            protected_terms=[],
            style_profile="academic_natural",
            change_density="balanced",
            style_sample=None,
            before_provider_call=gate,
        )

    assert provider.calls == []
    assert gate.reserved_calls == 0


@pytest.mark.asyncio
async def test_cancellation_after_first_call_blocks_quality_retry():
    gate = InMemoryProviderCallGate(3)

    class CancellingProvider(RecordingProvider):
        async def rewrite(self, text, language, strength, options):
            self.calls.append({"text": text, "options": dict(options)})
            await gate.cancel()
            return RewriteResult(rewritten_text=text, raw={}, provider="test")

    provider = CancellingProvider()
    segment = Segment(seg_id=1, type="paragraph", text="需要改写的学术段落。")
    document = Document(
        doc_id="cancel-after-call-doc",
        filename="gate.docx",
        language="zh",
        segments=[segment],
    )

    with pytest.raises(ProviderCallCancelled):
        await rewrite_segment_with_retry(
            provider=provider,
            document=document,
            segment=segment,
            language="zh",
            strength="light",
            preset="scientific_paper",
            protected_terms=[],
            style_profile="academic_natural",
            change_density="balanced",
            style_sample=None,
            before_provider_call=gate,
        )

    assert len(provider.calls) == 1
    assert gate.reserved_calls == 1
