from io import BytesIO

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult
from app.services.strategy import (
    build_rewrite_options,
    check_quality,
    classify_protection,
    map_strength_for_strategy,
)


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Meaning-preserving rewrite -> quality checker passes.
_GOOD_PARA = (
    "本研究基于2015-2023年的面板数据，实证检验了数字化转型对企业绩效的影响。"
    "结果表明，数字化转型显著促进了企业绩效提升。"
)
_GOOD_REWRITE = (
    "我们利用2015-2023年的面板数据，估计了数字化转型对企业全要素生产率的作用。"
    "研究发现，数字化程度的提高与企业绩效的改善存在正向关联。"
)
# Tampered numbers -> hard redline -> quality checker fails.
_BAD_PARA = "本研究在2015年至2023年期间共收集了15230家上市企业的面板数据并完成了实证分析。"
_BAD_REWRITE = "本研究在2010年至2018年期间共收集了8000家上市企业的面板数据并完成了实证分析。"


def test_strength_mapping_matches_frontend_contract():
    assert map_strength_for_strategy("light") == "mild"
    assert map_strength_for_strategy("standard") == "standard"
    assert map_strength_for_strategy("strong") == "aggressive"


def test_rewrite_options_include_strategy_params():
    options = build_rewrite_options(
        seg_id=2, segment_type="paragraph", language="zh", strength="strong"
    )

    assert options["seg_id"] == 2
    assert options["segment_type"] == "paragraph"
    assert options["strategy_strength"] == "aggressive"
    assert options["temperature"] == 0.8
    assert options["top_p"] == 0.95
    assert "prompt_profile" in options


def test_classify_protection_marks_reference_entries():
    result = classify_protection("[1] 张三. 某研究[J]. 2020.", seg_type="paragraph")

    assert result.is_protected is True


def test_classify_protection_keeps_normal_paragraph_unprotected():
    result = classify_protection(
        "本文提出了一种融合语义特征的检测框架，并在多个数据集上验证其有效性。",
        seg_type="paragraph",
    )

    assert result.is_protected is False


@pytest.mark.parametrize(
    "heading",
    ["Abstract", "Introduction", "Methods", "Results", "Discussion"],
)
def test_common_english_headings_are_not_formula_protected(heading):
    result = classify_protection(heading, seg_type="heading", level=2)

    assert result.is_protected is False


def test_short_equation_still_protected():
    result = classify_protection("x = y + 1", seg_type="paragraph")

    assert result.is_protected is True


def test_check_quality_returns_action_for_clean_rewrite():
    original = "本研究基于面板数据，实证检验了数字化转型对企业绩效的影响。"
    rewritten = "我们利用面板数据，估计了数字化转型对企业绩效的作用。"

    result = check_quality(original, rewritten, language="zh", strength="standard")

    # Clean meaning-preserving rewrite should pass or be retryable, never fail.
    assert result.action in ("pass", "retry")


def test_quality_gate_disabled_by_default_keeps_rewrite(monkeypatch):
    """With the quality gate off (default), even a tampered rewrite is kept."""

    class TamperProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_BAD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: TamperProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_BAD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "done"


def test_quality_gate_fails_segment_on_redline_when_enabled(monkeypatch):
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: True)

    class TamperProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_BAD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: TamperProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_BAD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed_with_errors"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "failed"


def test_quality_gate_passes_good_rewrite_when_enabled(monkeypatch):
    monkeypatch.setattr("app.services.task_runner._quality_enabled", lambda: True)

    class GoodProvider:
        async def rewrite(self, text, language, strength, options):
            return RewriteResult(rewritten_text=_GOOD_REWRITE, raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: GoodProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes([_GOOD_PARA]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"
    seg = client.get(f"/api/result/{upload['doc_id']}").json()["segments"][0]
    assert seg["status"] == "done"
    assert seg["rewritten"] == _GOOD_REWRITE


def test_strategy_options_passed_to_provider(monkeypatch):
    seen = {}

    class CapturingProvider:
        async def rewrite(self, text, language, strength, options):
            seen.update(options)
            return RewriteResult(rewritten_text=f"ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: CapturingProvider())
    client = TestClient(app)
    upload = client.post(
        "/api/upload", files={"file": ("p.docx", _docx_bytes(["普通段落内容。"]), _DOCX_MIME)}
    ).json()
    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "strong", "protected_seg_ids": []},
    ).json()["task_id"]
    client.get(f"/api/tasks/{task_id}")
    assert seen["strategy_strength"] == "aggressive"
    assert seen["temperature"] == 0.8
    assert seen["prompt_profile"] == "zh_strong_academic_rewrite"
