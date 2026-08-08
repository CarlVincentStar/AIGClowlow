import re


LEGACY_MOCK_PREFIX = re.compile(r"^\[Mock rewritten\]\[[^\]]+\]\[[^\]]+\]\s*")


def strip_legacy_mock_prefix(text: str) -> str:
    """Remove the old demo-provider marker from text saved by earlier builds."""
    return LEGACY_MOCK_PREFIX.sub("", text).strip()
