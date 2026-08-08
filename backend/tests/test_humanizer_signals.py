from app.services.humanizer_signals import (
    compute_humanizer_signals,
    score_rewrite_candidate,
)


def test_signal_detection_counts_ai_phrases_and_rhythm_flatness():
    text = (
        "首先，该方法具有重要意义。其次，该机制具有重要作用。"
        "最后，该结论具有重要价值。"
    )

    signals = compute_humanizer_signals(text)

    assert signals.risk_score >= 30
    assert "具有重要意义" in signals.ai_phrase_hits
    assert "首先" in signals.connector_hits
    assert signals.sentence_count == 3


def test_candidate_score_rewards_risk_reduction_without_fact_change():
    original = "首先，该方法具有重要意义。其次，该机制具有重要作用。"
    rewritten = "围绕这一方法，现有研究更关注它在不同样本中的适用边界；该机制的作用也需要结合具体条件判断。"

    score = score_rewrite_candidate(
        original,
        rewritten,
        section_kind="literature_review",
        strength="strong",
        hard_issue_count=0,
    )

    assert score.risk_before > score.risk_after
    assert score.risk_delta > 0
    assert score.score > 0
    assert "risk_reduced" in score.reasons


def test_candidate_score_penalizes_worse_ai_template_residue():
    original = "该模型解释变量之间的关系。"
    rewritten = "综上所述，该模型具有重要意义，并且由此可见其前景广阔。"

    score = score_rewrite_candidate(
        original,
        rewritten,
        section_kind="discussion",
        strength="standard",
        hard_issue_count=0,
    )

    assert score.risk_after > score.risk_before
    assert score.score < 0
    assert "risk_increased" in score.reasons


def test_conservative_methods_section_allows_small_safe_change():
    original = "本文采用固定效应模型估计数字化转型对企业绩效的影响。"
    rewritten = "本文采用固定效应模型，估计数字化转型对企业绩效的影响。"

    score = score_rewrite_candidate(
        original,
        rewritten,
        section_kind="methods",
        strength="standard",
        hard_issue_count=0,
    )

    assert score.score >= 0
    assert "conservative_section" in score.reasons
