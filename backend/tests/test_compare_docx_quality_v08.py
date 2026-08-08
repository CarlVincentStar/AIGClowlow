from backend.tools.compare_docx_quality import (
    analyze_text_pair,
    format_markdown_report,
)


def test_analyze_text_pair_reports_paragraph_level_risks():
    original = "\n".join(
        [
            "随着技术发展，系统研究具有重要意义。",
            "结果表明，该方法具有显著优势。",
        ]
    )
    rewritten = "\n".join(
        [
            "技术条件变化后，相关问题开始变得清楚。",
            "结果表明，该方法仍有一定优势。### 主要改写操作说明1. **句法深度重组**：原文被调整。",
        ]
    )

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["paragraph_count_original"] == 2
    assert metrics["paragraph_count_rewritten"] == 2
    assert metrics["paragraph_risks"]
    assert metrics["paragraph_risks"][0]["index"] == 2
    assert "wrapper" in metrics["paragraph_risks"][0]["reasons"]
    assert metrics["risk_level"] == "high"


def test_analyze_text_pair_keeps_v07_style_baseline_low_risk():
    original = "综上所述，该方法具有重要意义。由此可见，研究仍需进一步推进。" * 3
    rewritten = "该方法的价值主要体现在样本解释力上，后续仍需扩大数据来源。" * 3

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["length_ratio"] <= 1.12
    assert metrics["ai_phrase_reduction_ratio"] >= 0.75
    assert metrics["wrapper_hits"] == []
    assert metrics["risk_level"] == "low"


def test_analyze_text_pair_reviews_residual_soft_template_phrases():
    original = "随着样本扩大，结果表明模型解释力进一步提升。"
    rewritten = "随着样本扩大，结果表明模型解释力进一步提升。"

    metrics = analyze_text_pair(original, rewritten)

    assert metrics["soft_template_hits_total"] >= 3
    assert metrics["risk_level"] in {"medium", "high"}


def test_format_markdown_report_includes_key_metrics_and_risks():
    metrics = {
        "original_chars": 100,
        "rewritten_chars": 106,
        "length_ratio": 1.06,
        "similarity": 0.55,
        "original_ai_phrase_hits_total": 36,
        "rewritten_ai_phrase_hits_total": 6,
        "ai_phrase_reduction_ratio": 0.8333,
        "soft_template_hits_total": 2,
        "wrapper_hits": [],
        "risk_level": "low",
        "paragraph_risks": [
            {
                "index": 3,
                "reasons": ["soft_template_density"],
                "length_ratio": 1.1,
                "wrapper_hits": [],
                "soft_template_hits": {"进一步": 3},
                "preview": "进一步分析显示...",
            }
        ],
    }

    report = format_markdown_report(metrics)

    assert "# Rewrite Quality Report" in report
    assert "Length ratio: 106.0%" in report
    assert "AI phrase hits: 36 -> 6" in report
    assert "Risk level: low" in report
    assert "Paragraph 3" in report
