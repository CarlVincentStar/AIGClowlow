from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal


_EXACT_SENSITIVE = {
    "authorization",
    "cookie",
    "api_key",
    "token",
    "secret",
    "raw",
    "segment_text",
    "original_text",
    "rewritten_text",
    "style_sample",
    "request_headers",
}
_SUFFIX_SENSITIVE = {
    "authorization",
    "cookie",
    "api_key",
    "token",
    "secret",
    "raw",
    "segment_text",
    "original_text",
    "rewritten_text",
    "style_sample",
    "request_headers",
}
_PREFIX_SENSITIVE = {
    "raw",
    "segment_text",
    "original_text",
    "rewritten_text",
    "style_sample",
    "request_headers",
    "authorization",
    "cookie",
    "api_key",
    "secret",
}


def _sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    folded = key.casefold()
    if folded in _EXACT_SENSITIVE:
        return True
    if folded in {"token_count", "raw_count"}:
        return False
    if any(folded.endswith("_" + suffix) for suffix in _SUFFIX_SENSITIVE):
        return True
    if any(folded.startswith(prefix + "_") for prefix in _PREFIX_SENSITIVE):
        return True
    # token_count and raw_count are operational metrics, not secret values.
    return False


def _sanitize(value: Any, *, sensitive: bool = False) -> tuple[Any, bool]:
    if sensitive:
        return "[REDACTED]", True
    if isinstance(value, str):
        if len(value) > 500:
            return value[:500], True
        return value, False
    if value is None or isinstance(value, (bool, int, float)):
        return value, False
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        redacted = False
        for key, item in value.items():
            output_key = key if isinstance(key, str) else str(key)
            sanitized, changed = _sanitize(item, sensitive=_sensitive_key(key))
            result[output_key] = sanitized
            redacted = redacted or changed
        return result, redacted
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        result = []
        redacted = False
        for item in value:
            sanitized, changed = _sanitize(item)
            result.append(sanitized)
            redacted = redacted or changed
        return result, redacted
    return str(value), False


def redact_event_payload(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], Literal["clean", "redacted"]]:
    """Return a JSON-shaped, recursively redacted copy of an event payload."""
    sanitized, changed = _sanitize(payload)
    if not isinstance(sanitized, dict):
        # Mapping input always produces a dict; this keeps the public type stable.
        sanitized = dict(sanitized)
    return sanitized, "redacted" if changed else "clean"
