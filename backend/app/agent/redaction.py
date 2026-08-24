from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from hashlib import sha256
from math import isfinite
from typing import Any, Literal


_EXACT_SENSITIVE = {
    "authorization",
    "auth",
    "cookie",
    "cookies",
    "set_cookie",
    "request_cookies",
    "proxy_authorization",
    "api_key",
    "token",
    "secret",
    "password",
    "credential",
    "credentials",
    "header",
    "headers",
    "raw",
    "segment_text",
    "original_text",
    "rewritten_text",
    "style_sample",
    "request_headers",
}
_SUFFIX_SENSITIVE = {
    "authorization",
    "auth",
    "cookie",
    "cookies",
    "set_cookie",
    "request_cookies",
    "proxy_authorization",
    "api_key",
    "token",
    "secret",
    "password",
    "credential",
    "credentials",
    "header",
    "headers",
    "raw",
    "segment_text",
    "original_text",
    "rewritten_text",
    "style_sample",
    "request_headers",
}
_KEY_SEPARATOR = re.compile(r"[^a-z0-9]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CREDENTIAL_HEADER_NAME = (
    r"(?:proxy[\s_.-]*authorization|authorization|"
    r"set[\s_.-]*cookie|cookie)"
)
_CREDENTIAL_HEADER_LINE = re.compile(
    rf"(?i)(?P<prefix>(?<![A-Za-z0-9_])(?P<header_quote>[\"']?)"
    rf"{_CREDENTIAL_HEADER_NAME}(?P=header_quote)"
    r"[\t ]*[:=][\t ]*)"
    r"[^\r\n]*"
)
_TEXT_CREDENTIAL_KEY = (
    rf"(?:access[\s_.-]*token|x[\s_.-]*api[\s_.-]*key|"
    rf"api[\s_.-]*key|{_CREDENTIAL_HEADER_NAME}|auth|token|secret|"
    r"password|credentials?)"
)
_TEXT_CREDENTIAL_VALUE = (
    r'(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|'
    r"(?:basic|bearer)\s+[^\s,;}\]]+|[^\s,;}\]]+)"
)
_CREDENTIAL_ASSIGNMENT = re.compile(
    rf"(?i)(?P<prefix>(?:\"{_TEXT_CREDENTIAL_KEY}\"|"
    rf"'{_TEXT_CREDENTIAL_KEY}'|{_TEXT_CREDENTIAL_KEY})\s*[:=]\s*)"
    r"(?!\[REDACTED\](?:$|[\s,;}\]]))"
    rf"{_TEXT_CREDENTIAL_VALUE}"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[^\s,;]+")


def _redact_credential_text(value: str) -> tuple[str, bool]:
    result = _CREDENTIAL_HEADER_LINE.sub(
        lambda match: f"{match.group('prefix')}[REDACTED]", value
    )
    result = _CREDENTIAL_ASSIGNMENT.sub(
        lambda match: f"{match.group('prefix')}[REDACTED]", result
    )
    result = _BEARER.sub("Bearer [REDACTED]", result)
    return result, result != value


def _sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    separated = _CAMEL_BOUNDARY.sub("_", key)
    folded = _KEY_SEPARATOR.sub("_", separated.casefold()).strip("_")
    if folded in _EXACT_SENSITIVE:
        return True
    # Mixed-case spellings such as ``AuTh`` can create an artificial camel
    # boundary (``au_th``).  Compare the compact exact form as well so casing
    # cannot be used to bypass a sensitive container key.
    compact = folded.replace("_", "")
    if compact in {item.replace("_", "") for item in _EXACT_SENSITIVE}:
        return True
    segments = folded.split("_")
    for sensitive in _SUFFIX_SENSITIVE:
        pattern = sensitive.split("_")
        width = len(pattern)
        for index in range(len(segments) - width + 1):
            if segments[index : index + width] != pattern:
                continue
            following = index + width
            if (
                sensitive in {"token", "raw", "style_sample"}
                and following < len(segments)
                and segments[following]
                == ("configured" if sensitive == "style_sample" else "count")
                and following + 1 == len(segments)
            ):
                continue
            return True
    # token_count and raw_count (including prefixed variants) are metrics.
    return False


def _safe_key(key: Any) -> tuple[str, bool]:
    if not isinstance(key, str):
        return f"<{type(key).__name__}>", True
    sanitized, changed = _redact_credential_text(key)
    if len(sanitized) <= 500:
        return sanitized, changed
    digest = sha256(sanitized.encode("utf-8")).hexdigest()[:16]
    return f"{sanitized[:483]}~{digest}", True


def _unique_key(key: str, existing: Mapping[str, Any]) -> tuple[str, bool]:
    if key not in existing:
        return key, False
    suffix = 2
    while True:
        marker = f"~{suffix}"
        candidate = f"{key[: 500 - len(marker)]}{marker}"
        if candidate not in existing:
            return candidate, True
        suffix += 1


def _sanitize(value: Any, *, sensitive: bool = False) -> tuple[Any, bool]:
    if sensitive:
        return "[REDACTED]", True
    if isinstance(value, str):
        value, credentials_redacted = _redact_credential_text(value)
        if len(value) > 500:
            return value[:500], True
        return value, credentials_redacted
    if value is None or isinstance(value, (bool, int)):
        return value, False
    if isinstance(value, float):
        if isfinite(value):
            return value, False
        return "[REDACTED]", True
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        redacted = False
        for key, item in value.items():
            output_key, key_changed = _safe_key(key)
            output_key, collided = _unique_key(output_key, result)
            key_changed = key_changed or collided
            sanitized, changed = _sanitize(item, sensitive=_sensitive_key(key))
            result[output_key] = sanitized
            redacted = redacted or key_changed or changed
        return result, redacted
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        result = []
        redacted = False
        for item in value:
            sanitized, changed = _sanitize(item)
            result.append(sanitized)
            redacted = redacted or changed
        return result, redacted
    return "[REDACTED]", True


def redact_event_payload(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], Literal["clean", "redacted"]]:
    """Return a JSON-shaped, recursively redacted copy of an event payload."""
    sanitized, changed = _sanitize(payload)
    if not isinstance(sanitized, dict):
        # Mapping input always produces a dict; this keeps the public type stable.
        sanitized = dict(sanitized)
    return sanitized, "redacted" if changed else "clean"
