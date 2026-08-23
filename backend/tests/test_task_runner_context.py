import pytest

from app.models.document import Document, Segment
from app.models.provider import RewriteResult
from app.services.segment_executor import rewrite_segment_with_retry
from app.services.store import DOCUMENTS, TASKS
from app.services.task_runner import run_rewrite_task


class CapturingProvider:
    def __init__(self):
        self.options_by_text = {}

    async def rewrite(self, text, language, strength, options):
        self.options_by_text[text] = dict(options)
        return RewriteResult(rewritten_text=f"改写：{text}", raw={}, provider="capture")


@pytest.mark.asyncio
async def test_task_runner_passes_neighbor_context(monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-context"] = Document(
        doc_id="doc-context",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="研究背景"),
            Segment(seg_id=1, type="paragraph", text="上一段介绍问题来源。"),
            Segment(seg_id=2, type="paragraph", text="当前段需要改写。"),
            Segment(seg_id=3, type="paragraph", text="下一段进入方法。"),
        ],
    )
    TASKS["task-context"] = {
        "task_id": "task-context",
        "doc_id": "doc-context",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("task-context", "doc-context", "zh", "standard", [])

    options = provider.options_by_text["当前段需要改写。"]
    assert "上一段介绍问题来源" in options["context_before"]
    assert "下一段进入方法" in options["context_after"]
    # Context is provided to the provider but is never emitted as a rewrite.
    assert "改写：当前段需要改写。" == DOCUMENTS["doc-context"].segments[2].rewritten


@pytest.mark.asyncio
async def test_public_segment_executor_builds_neighbor_and_section_context(monkeypatch):
    monkeypatch.setenv("REWRITE_QUALITY_CHECK", "false")
    provider = CapturingProvider()
    segment = Segment(seg_id=2, type="paragraph", text="当前段需要改写。")
    document = Document(
        doc_id="doc-public-context",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            Segment(seg_id=1, type="paragraph", text="上一段介绍问题来源。"),
            segment,
            Segment(seg_id=3, type="paragraph", text="下一段进入方法。"),
        ],
    )

    result = await rewrite_segment_with_retry(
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
    )

    options = provider.options_by_text[segment.text]
    assert "上一段介绍问题来源" in options["context_before"]
    assert "下一段进入方法" in options["context_after"]
    assert options["section_kind"] == "literature_review"
    assert options["section_heading"] == "文献综述"
    assert result.rewritten_text == "改写：当前段需要改写。"
    assert segment.status == "pending"
    assert segment.rewritten is None


@pytest.mark.asyncio
async def test_task_runner_passes_section_profile_to_provider(monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-profile"] = Document(
        doc_id="doc-profile",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            Segment(seg_id=1, type="paragraph", text="首先，相关研究表明该机制具有重要意义。"),
        ],
    )
    TASKS["task-profile"] = {
        "task_id": "task-profile",
        "doc_id": "doc-profile",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("task-profile", "doc-profile", "zh", "strong", [])

    options = provider.options_by_text["首先，相关研究表明该机制具有重要意义。"]
    assert options["section_kind"] == "literature_review"
    assert options["section_heading"] == "文献综述"
    assert options["humanizer_profile"] == "zh_scientific_humanized"
    assert options["humanizer_sources"]
    assert DOCUMENTS["doc-profile"].meta["rewrite"]["humanizer_profile"] == "zh_scientific_humanized"
    assert DOCUMENTS["doc-profile"].meta["rewrite"]["humanizer_profiles"] == ["zh_scientific_humanized"]


@pytest.mark.asyncio
async def test_task_runner_records_style_meta_without_raw_sample(monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-style"] = Document(
        doc_id="doc-style",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="引言"),
            Segment(seg_id=1, type="paragraph", text="首先，本文研究数字化转型问题。"),
        ],
    )
    TASKS["task-style"] = {
        "task_id": "task-style",
        "doc_id": "doc-style",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    secret_sample = "这是一段非常独特的私密风格样例文本仅供指纹分析"
    await run_rewrite_task(
        "task-style",
        "doc-style",
        "zh",
        "strong",
        [],
        None,
        "scientific_paper",
        None,
        "custom",
        "assertive",
        secret_sample,
    )

    meta = DOCUMENTS["doc-style"].meta["rewrite"]
    assert meta["style_profile"] == "custom"
    assert meta["change_density"] == "assertive"
    assert meta["style_sample_configured"] is True
    # The raw style sample must never be persisted in run meta.
    assert secret_sample not in str(meta)
    options = provider.options_by_text["首先，本文研究数字化转型问题。"]
    assert options["style_profile"] == "custom"
    assert options["change_density"] == "assertive"
    assert options["style_sample_configured"] is True
    # And the distilled prompt carries no raw sample either.
    assert secret_sample not in options["system_prompt"]


@pytest.mark.asyncio
async def test_task_runner_meta_records_single_conservative_profile(monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-methods-meta"] = Document(
        doc_id="doc-methods-meta",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="研究方法"),
            Segment(seg_id=1, type="paragraph", text="本文采用固定效应模型估计变量之间的关系。"),
        ],
    )
    TASKS["task-methods-meta"] = {
        "task_id": "task-methods-meta",
        "doc_id": "doc-methods-meta",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("task-methods-meta", "doc-methods-meta", "zh", "strong", [])

    meta = DOCUMENTS["doc-methods-meta"].meta["rewrite"]
    assert meta["humanizer_profile"] == "zh_scientific_conservative"
    assert meta["humanizer_profiles"] == ["zh_scientific_conservative"]
    assert meta["prompt_profile"] == "zh_standard_academic_rewrite"
    assert meta["prompt_profiles"] == ["zh_standard_academic_rewrite"]
    assert meta["section_kinds"] == ["methods"]


@pytest.mark.asyncio
async def test_task_runner_meta_records_mixed_profiles_for_mixed_sections(monkeypatch):
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-mixed-meta"] = Document(
        doc_id="doc-mixed-meta",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="文献综述"),
            Segment(seg_id=1, type="paragraph", text="首先，相关研究表明该机制具有重要意义。"),
            Segment(seg_id=2, type="heading", level=1, text="研究方法"),
            Segment(seg_id=3, type="paragraph", text="本文采用固定效应模型估计变量之间的关系。"),
        ],
    )
    TASKS["task-mixed-meta"] = {
        "task_id": "task-mixed-meta",
        "doc_id": "doc-mixed-meta",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task("task-mixed-meta", "doc-mixed-meta", "zh", "strong", [])

    meta = DOCUMENTS["doc-mixed-meta"].meta["rewrite"]
    assert meta["humanizer_profile"] == "mixed"
    assert set(meta["humanizer_profiles"]) == {
        "zh_scientific_humanized",
        "zh_scientific_conservative",
    }
    assert meta["prompt_profile"] == "mixed"
    assert set(meta["prompt_profiles"]) == {
        "zh_strong_academic_rewrite",
        "zh_standard_academic_rewrite",
    }
    assert set(meta["section_kinds"]) == {"literature_review", "methods"}
    assert meta["humanizer_sources"]


@pytest.mark.asyncio
async def test_task_runner_meta_keeps_string_fields_when_no_targets(monkeypatch):
    """空 targets（全部被保护）时，meta 旧字段必须保持前端契约的 string 类型。

    strategy_strength / prompt_profile / system_prompt_source 在前端 RewriteMeta
    中是必填 string；空 targets 下回退为按请求语言+强度的确定性取值（与任何
    具体段落无关，不是猜测），数组字段为空，humanizer_profile 为 None（可空）。
    """
    provider = CapturingProvider()
    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: provider)
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: False)

    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-empty-meta"] = Document(
        doc_id="doc-empty-meta",
        filename="paper.txt",
        language="zh",
        segments=[
            Segment(seg_id=0, type="heading", level=1, text="研究方法"),
            Segment(seg_id=1, type="paragraph", text="本文采用固定效应模型估计变量之间的关系。"),
        ],
    )
    TASKS["task-empty-meta"] = {
        "task_id": "task-empty-meta",
        "doc_id": "doc-empty-meta",
        "status": "queued",
        "processed": 0,
        "total": 0,
        "logs": [],
        "created_at": 0,
    }

    # 用户把唯一正文段也标记为保护 → rewrite targets 为空。
    await run_rewrite_task("task-empty-meta", "doc-empty-meta", "zh", "strong", [1])

    meta = DOCUMENTS["doc-empty-meta"].meta["rewrite"]
    assert meta["strategy_strength"] == "aggressive"
    assert meta["requested_strategy_strength"] == "aggressive"
    assert meta["prompt_profile"] == "zh_strong_academic_rewrite"
    assert "prompts_zh.md" in meta["system_prompt_source"]
    assert isinstance(meta["strategy_strength"], str)
    assert isinstance(meta["prompt_profile"], str)
    assert isinstance(meta["system_prompt_source"], str)
    assert meta["humanizer_profile"] is None
    assert meta["humanizer_profiles"] == []
    assert meta["humanizer_sources"] == []
    assert meta["prompt_profiles"] == []
    assert meta["section_kinds"] == []
    assert provider.options_by_text == {}


@pytest.mark.asyncio
async def test_task_runner_missing_document_marks_failed_with_clear_error():
    DOCUMENTS.clear()
    TASKS.clear()
    TASKS["task-missing-doc"] = {
        "task_id": "task-missing-doc",
        "doc_id": "missing-doc",
        "status": "queued",
        "processed": 0,
        "total": 1,
        "logs": [],
        "created_at": 0,
    }

    await run_rewrite_task(
        "task-missing-doc",
        "missing-doc",
        "zh",
        "standard",
        [],
    )

    task = TASKS["task-missing-doc"]
    assert task["status"] == "failed"
    assert task["processed"] == 0
    assert task["total"] == 1
    assert task["error"] == "Document not found: missing-doc"
    assert "finished_at" in task
