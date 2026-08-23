import json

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
