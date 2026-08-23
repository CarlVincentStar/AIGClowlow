import json
from math import inf, nan

import pytest

from app.agent.domain import FrozenJsonList, FrozenJsonObject
from app.agent.redaction import redact_event_payload


def test_exact_sensitive_keys_are_redacted_case_insensitively():
    payload = {
        "Authorization": "Bearer very-secret",
        "COOKIE": "session-secret",
        "api_key": "key-secret",
        "Token": "token-secret",
        "secret": "secret-value",
        "raw": "raw-value",
        "segment_text": "segment-value",
        "original_text": "original-value",
        "rewritten_text": "rewritten-value",
        "style_sample": "style-value",
        "request_headers": {"Authorization": "nested-secret"},
    }
    redacted, status = redact_event_payload(payload)
    assert status == "redacted"
    assert all(value == "[REDACTED]" for value in redacted.values())


def test_sensitive_variants_are_redacted_but_safe_near_misses_are_not():
    payload = {
        "provider_api_key": "a",
        "access_token": "b",
        "client_secret": "c",
        "raw_response": "d",
        "token_count": 12,
        "raw_count": 7,
        "provider_token_count": 13,
        "provider_raw_count": 8,
        "raw_count_response": "secret raw response",
        "token_count_value": "secret token value",
        "tokenizer": "safe",
        "secretary": "safe",
    }
    redacted, status = redact_event_payload(payload)
    assert status == "redacted"
    assert redacted["provider_api_key"] == "[REDACTED]"
    assert redacted["access_token"] == "[REDACTED]"
    assert redacted["client_secret"] == "[REDACTED]"
    assert redacted["raw_response"] == "[REDACTED]"
    assert redacted["token_count"] == 12
    assert redacted["raw_count"] == 7
    assert redacted["provider_token_count"] == 13
    assert redacted["provider_raw_count"] == 8
    assert redacted["raw_count_response"] == "[REDACTED]"
    assert redacted["token_count_value"] == "[REDACTED]"
    assert redacted["tokenizer"] == "safe"
    assert redacted["secretary"] == "safe"


def test_nested_mappings_sequences_and_frozen_json_values_are_sanitized():
    payload = FrozenJsonObject(
        {
            "nested": FrozenJsonObject(
                {
                    "style_sample": "secret",
                    "items": FrozenJsonList([{"raw_response": "secret"}, "ok"]),
                }
            )
        }
    )
    redacted, status = redact_event_payload(payload)
    assert status == "redacted"
    assert redacted == {
        "nested": {
            "style_sample": "[REDACTED]",
            "items": [{"raw_response": "[REDACTED]"}, "ok"],
        }
    }
    assert type(redacted) is dict
    assert type(redacted["nested"]["items"]) is list
    json.dumps(redacted)


def test_long_strings_are_capped_and_marked_redacted():
    redacted, status = redact_event_payload({"safe": "x" * 501, "nested": ["y" * 600]})
    assert status == "redacted"
    assert redacted == {"safe": "x" * 500, "nested": ["y" * 500]}


def test_clean_payload_returns_clean_without_changing_json_shape():
    payload = {"count": 2, "ok": True, "none": None, "items": ["short", {"safe": "value"}]}
    redacted, status = redact_event_payload(payload)
    assert status == "clean"
    assert redacted == payload
    assert redacted is not payload
    assert redacted["items"] is not payload["items"]


def test_redaction_never_mutates_input():
    payload = {"nested": {"token": "secret"}, "items": ["x" * 501]}
    original = {"nested": {"token": "secret"}, "items": ["x" * 501]}
    redact_event_payload(payload)
    assert payload == original
    assert payload["nested"]["token"] == "secret"
    assert len(payload["items"][0]) == 501


class DangerousString:
    def __str__(self):
        raise AssertionError("secret object stringification must not be called")


def test_nonfinite_and_unsupported_values_are_safely_redacted_without_stringifying():
    redacted, status = redact_event_payload(
        {"nan": nan, "positive_inf": inf, "negative_inf": -inf, "object": DangerousString()}
    )
    assert status == "redacted"
    assert redacted == {
        "nan": "[REDACTED]",
        "positive_inf": "[REDACTED]",
        "negative_inf": "[REDACTED]",
        "object": "[REDACTED]",
    }
    json.dumps(redacted, allow_nan=False)


def test_non_string_keys_are_safe_deterministic_and_marked_redacted():
    redacted, status = redact_event_payload({1: "one", "1": "string-one", 2: "two"})
    assert status == "redacted"
    assert redacted == {"<int>": "one", "1": "string-one", "<int>~2": "two"}
    json.dumps(redacted, allow_nan=False)


def test_oversized_keys_are_hashed_capped_collision_safe_and_redacted():
    long_prefix = "safe-prefix-" + "x" * 600
    second_long_key = "safe-prefix-" + "x" * 599 + "y"
    sensitive_long_key = "provider_api_key_" + "secret" * 120
    payload = {
        long_prefix: "first",
        second_long_key: "second",
        sensitive_long_key: "do-not-retain",
    }
    redacted, status = redact_event_payload(payload)
    assert status == "redacted"
    assert len(redacted) == 3
    assert all(isinstance(key, str) and len(key) <= 500 for key in redacted)
    assert len(set(redacted)) == 3
    assert "do-not-retain" not in json.dumps(redacted)
    assert "[REDACTED]" in redacted.values()
    json.dumps(redacted, allow_nan=False)
    assert long_prefix not in redacted
    assert second_long_key not in redacted
    assert sensitive_long_key not in redacted
    assert payload[long_prefix] == "first"
    assert payload[sensitive_long_key] == "do-not-retain"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("provider_raw_count", 1),
        ("provider_token_count", 2),
        ("raw_count_response", "[REDACTED]"),
        ("token_count_value", "[REDACTED]"),
        ("secret_token_count", "[REDACTED]"),
        ("api_key_raw_count", "[REDACTED]"),
        ("authorization_token_count", "[REDACTED]"),
    ],
)
def test_metric_exemption_only_skips_terminal_metric_match(key, expected):
    redacted, status = redact_event_payload({key: expected if expected != "[REDACTED]" else "secret"})
    assert redacted[key] == expected
    assert status == ("clean" if expected != "[REDACTED]" else "redacted")
