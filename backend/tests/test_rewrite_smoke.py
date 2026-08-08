import pytest

from tools.rewrite_smoke import (
    assert_result_rows_have_quality_reports,
    restore_payload,
    schema_has_segment_quality_report,
    should_switch_to_mock,
)


def test_should_switch_to_mock_when_not_running_real_and_provider_is_real():
    settings = {
        "rewrite_provider": "provider_a",
        "rewrite_api_base_url": "https://api.deepseek.com",
        "rewrite_model": "deepseek-v4-pro",
        "rewrite_quality_check": True,
    }

    assert should_switch_to_mock(settings, run_real=False) is True


def test_should_not_switch_to_mock_when_real_run_requested():
    settings = {"rewrite_provider": "provider_a"}

    assert should_switch_to_mock(settings, run_real=True) is False


def test_restore_payload_does_not_include_api_key():
    settings = {
        "rewrite_provider": "provider_a",
        "rewrite_api_base_url": "https://api.deepseek.com",
        "rewrite_api_key_configured": True,
        "rewrite_model": "deepseek-v4-pro",
        "rewrite_quality_check": True,
    }

    payload = restore_payload(settings)

    assert payload == {
        "rewrite_provider": "provider_a",
        "rewrite_api_base_url": "https://api.deepseek.com",
        "rewrite_model": "deepseek-v4-pro",
        "rewrite_quality_check": True,
    }
    assert "rewrite_api_key" not in payload


def test_schema_has_segment_quality_report_detects_current_schema():
    schema = {
        "components": {
            "schemas": {
                "Segment": {
                    "properties": {
                        "seg_id": {"type": "integer"},
                        "quality_report": {"anyOf": []},
                    }
                }
            }
        }
    }

    assert schema_has_segment_quality_report(schema) is True


def test_schema_has_segment_quality_report_rejects_stale_schema():
    schema = {
        "components": {
            "schemas": {
                "Segment": {
                    "properties": {
                        "seg_id": {"type": "integer"},
                        "error": {"anyOf": []},
                    }
                }
            }
        }
    }

    assert schema_has_segment_quality_report(schema) is False


def test_assert_result_rows_have_quality_reports_rejects_missing_report():
    rows = [
        {
            "seg_id": 1,
            "status": "done",
            "original": "原文",
            "rewritten": "改写",
            "quality_report": None,
        }
    ]

    with pytest.raises(RuntimeError, match="quality_report"):
        assert_result_rows_have_quality_reports(rows)


def test_assert_result_rows_have_quality_reports_allows_failed_row_with_report():
    rows = [
        {
            "seg_id": 1,
            "status": "failed",
            "original": "原文",
            "rewritten": None,
            "quality_report": {
                "action": "retry",
                "overall_score": 50,
                "changed_ratio": 0.18,
                "attempts": 3,
                "issues": ["疑似语病或搭配问题"],
                "retry_hint": "请重新改写。",
            },
        }
    ]

    assert_result_rows_have_quality_reports(rows)
