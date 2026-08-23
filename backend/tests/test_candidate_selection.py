from app.config import Settings


def test_candidate_settings_are_bounded():
    settings = Settings(REWRITE_CANDIDATES_STANDARD=9, REWRITE_CANDIDATES_STRONG=0)

    assert settings.rewrite_candidates_standard == 3
    assert settings.rewrite_candidates_strong == 1


import pytest

from app.models.document import Document, Segment
from app.models.provider import RewriteResult
from app.services.segment_executor import rewrite_segment_with_retry
from app.services.store import DOCUMENTS, TASKS
from app.services.task_runner import run_rewrite_task


class CandidateProvider:
    def __init__(self):
        self.options_seen = []

    async def rewrite(self, text, language, strength, options):
        self.options_seen.append(dict(options))
        candidate_index = options["candidate_index"]
        if candidate_index == 1:
            return RewriteResult(
                rewritten_text="综上所述，该方法具有重要意义，并且由此可见其前景广阔。",
                raw={},
                provider="candidate",
            )
        return RewriteResult(
            rewritten_text="围绕这一方法，现有研究更关注它在不同样本中的适用边界；该机制的作用也需要结合具体条件判断。",
            raw={},
            provider="candidate",
        )


class SingleCandidateProvider:
    """Returns a clean, methods-appropriate rewrite that passes audit on the
    first attempt, so the methods test can assert exactly one provider call."""

    def __init__(self):
        self.options_seen = []

    async def rewrite(self, text, language, strength, options):
        self.options_seen.append(dict(options))
        return RewriteResult(
            rewritten_text="采用固定效应模型，本文估计了变量间的关系。",
            raw={},
            provider="candidate",
        )


@pytest.mark.asyncio
async def test_high_risk_discursive_segment_selects_best_candidate(monkeypatch):
    provider = CandidateProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)
    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-candidates"] = Document(
        doc_id="doc-candidates",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            Segment(seg_id=1, type="paragraph", text="首先，该方法具有重要意义。其次，该机制具有重要作用。"),
        ],
    )
    TASKS["candidate-task"] = {
        "task_id": "candidate-task",
        "doc_id": "doc-candidates",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("candidate-task", "doc-candidates", "zh", "strong", [])

    segment = DOCUMENTS["doc-candidates"].segments[1]
    assert segment.status == "done"
    assert segment.rewritten.startswith("围绕这一方法")
    assert segment.quality_report is not None
    assert segment.quality_report.selected_candidate == 2
    assert segment.quality_report.candidate_count == 2
    assert len(segment.quality_report.candidate_scores) == 2
    assert {options["candidate_index"] for options in provider.options_seen} == {1, 2}


@pytest.mark.asyncio
async def test_methods_section_stays_single_candidate(monkeypatch):
    provider = SingleCandidateProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)
    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "3")

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-method-one"] = Document(
        doc_id="doc-method-one",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="研究方法"),
            Segment(seg_id=1, type="paragraph", text="本文采用固定效应模型估计变量之间的关系。"),
        ],
    )
    TASKS["task-method-one"] = {
        "task_id": "task-method-one",
        "doc_id": "doc-method-one",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("task-method-one", "doc-method-one", "zh", "strong", [])

    assert len(provider.options_seen) == 1
    assert provider.options_seen[0]["candidate_count"] == 1
    segment = DOCUMENTS["doc-method-one"].segments[1]
    assert segment.status == "done"


from app.config import get_settings
from app.services.task_runner import _rewrite_with_retry


class FirstCandidateValueErrorProvider:
    def __init__(self):
        self.options_seen = []

    async def rewrite(self, text, language, strength, options):
        self.options_seen.append(dict(options))
        if options["candidate_index"] == 1:
            raise ValueError("ProviderA returned explanation/wrapper labels instead of pure rewritten text")
        return RewriteResult(
            rewritten_text="围绕这一方法，现有研究更关注它在不同样本中的适用边界；该机制的作用也需要结合具体条件判断。",
            raw={},
            provider="candidate",
        )


@pytest.mark.asyncio
async def test_candidate_value_error_does_not_block_later_candidates(monkeypatch):
    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    get_settings.cache_clear()

    provider = FirstCandidateValueErrorProvider()
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )

    result = await _rewrite_with_retry(
        provider,
        segment,
        language="zh",
        strength="strong",
        context={"section_kind": "literature_review"},
    )

    assert result.rewritten_text.startswith("围绕这一方法")
    assert [options["candidate_index"] for options in provider.options_seen] == [1, 2]
    assert segment.quality_report is not None
    assert segment.quality_report.selected_candidate == 2
    assert segment.quality_report.candidate_count == 2
    assert segment.quality_report.candidate_scores[0]["candidate_index"] == 1
    assert segment.quality_report.candidate_scores[0]["action"] == "fail"
    assert "wrapper" in "；".join(segment.quality_report.candidate_scores[0]["issues"])


@pytest.mark.asyncio
async def test_candidate_validation_error_is_sanitized_before_quality_artifact(monkeypatch):
    secret = "api-key-secret-provider-body"

    class Provider:
        def __init__(self):
            self.calls = 0

        async def rewrite(self, text, language, strength, options):
            self.calls += 1
            if self.calls == 1:
                raise ValueError(secret)
            return RewriteResult(
                rewritten_text="围绕这一方法，现有研究更关注它在不同样本中的适用边界。",
                raw={},
                provider="candidate",
            )

    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    get_settings.cache_clear()
    provider = Provider()
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document = Document(
        doc_id="doc-sanitized-candidate",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            segment,
        ],
    )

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
    )

    assert segment.quality_report is not None
    assert secret not in str(segment.quality_report.model_dump())
    assert segment.quality_report.candidate_scores[0]["issues"] == [
        "provider output was invalid"
    ]


@pytest.mark.asyncio
async def test_public_segment_executor_preserves_best_of_n_selection(monkeypatch):
    monkeypatch.setenv("REWRITE_CANDIDATES_STRONG", "2")
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    get_settings.cache_clear()

    provider = CandidateProvider()
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="首先，该方法具有重要意义。其次，该机制具有重要作用。",
    )
    document = Document(
        doc_id="doc-public-candidates",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            segment,
        ],
    )

    result = await rewrite_segment_with_retry(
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
    )

    assert result.rewritten_text.startswith("围绕这一方法")
    assert [options["candidate_index"] for options in provider.options_seen] == [1, 2]
    assert segment.quality_report is not None
    assert segment.quality_report.selected_candidate == 2
    assert segment.quality_report.candidate_count == 2
    assert len(segment.quality_report.candidate_scores) == 2


class RetryHintProvider:
    def __init__(self):
        self.options_seen = []

    async def rewrite(self, text, language, strength, options):
        self.options_seen.append(dict(options))
        if len(self.options_seen) == 1:
            return RewriteResult(rewritten_text=text, raw={}, provider="candidate")
        return RewriteResult(
            rewritten_text="采用固定效应估计后，变量之间的关系得到识别。",
            raw={},
            provider="candidate",
        )


@pytest.mark.asyncio
async def test_public_segment_executor_threads_retry_hint(monkeypatch):
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    get_settings.cache_clear()
    provider = RetryHintProvider()
    segment = Segment(
        seg_id=1,
        type="paragraph",
        text="本文采用固定效应模型估计变量之间的关系。",
    )
    document = Document(
        doc_id="doc-public-retry",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="研究方法"),
            segment,
        ],
    )

    result = await rewrite_segment_with_retry(
        provider=provider,
        document=document,
        segment=segment,
        language="zh",
        strength="standard",
        preset="scientific_paper",
        protected_terms=[],
        style_profile="academic_natural",
        change_density="balanced",
        style_sample=None,
    )

    assert result.rewritten_text.startswith("采用固定效应估计后")
    assert len(provider.options_seen) == 2
    assert "quality_retry_hint" not in provider.options_seen[0]
    assert provider.options_seen[1]["quality_retry_hint"]
    assert segment.quality_report is not None
    assert segment.quality_report.attempts == 2


class AlwaysFailingProvider:
    def __init__(self):
        self.calls = 0

    async def rewrite(self, text, language, strength, options):
        self.calls += 1
        raise RuntimeError("provider unavailable")


@pytest.mark.asyncio
async def test_public_segment_executor_preserves_three_attempt_failure(monkeypatch):
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    get_settings.cache_clear()
    provider = AlwaysFailingProvider()
    segment = Segment(seg_id=1, type="paragraph", text="待改写内容。")
    document = Document(
        doc_id="doc-public-failure",
        filename="paper.txt",
        language="zh",
        segments=[segment],
    )

    with pytest.raises(RuntimeError, match="provider unavailable"):
        await rewrite_segment_with_retry(
            provider=provider,
            document=document,
            segment=segment,
            language="zh",
            strength="standard",
            preset="scientific_paper",
            protected_terms=[],
            style_profile="academic_natural",
            change_density="balanced",
            style_sample=None,
        )

    assert provider.calls == 3
    assert segment.quality_report is None
