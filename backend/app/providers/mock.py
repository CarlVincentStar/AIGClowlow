import re
from typing import Any

from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider
from app.services.text_cleanup import strip_legacy_mock_prefix


class MockProvider(RewriteProvider):
    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        retry_hint = options.get("quality_retry_hint")
        rewritten = _demo_rewrite(text, language=language, strength=strength)
        # v1.7 expression-style density: assertive demos do a little more
        # same-length academic synonym work so the user can see change_density
        # actually affect the output. Conservative/balanced keep the base demo
        # rewrite. Applied only for zh; never adds AI-cliché / colloquial wording.
        change_density = options.get("change_density")
        if language == "zh" and change_density:
            rewritten = _apply_density_variation(rewritten, change_density=change_density)
        # v1.5 best-of-N: later candidates apply a deterministic, distinct
        # variation so the candidate selector has genuinely different options to
        # compare (and tests can assert candidate divergence). Candidate 1 keeps
        # the plain demo rewrite.
        candidate_index = int(options.get("candidate_index") or 1)
        if language == "zh" and candidate_index > 1:
            rewritten = _apply_candidate_variation(
                rewritten,
                candidate_index=candidate_index,
            )
        # A retry hint means the previous attempt was judged insufficient (most
        # commonly: change ratio too low). Apply a stronger, meaning-preserving
        # variation on top of the demo rewrite so the next audit can pass without
        # inflating length past the audit's length-ratio cap.
        if retry_hint:
            rewritten = _force_demo_variation(rewritten, language=language)
        return RewriteResult(
            rewritten_text=rewritten,
            raw={"mock": True, "options": options},
            provider="mock",
        )


# Demo suffixes that ``_demo_rewrite_zh`` may append when no replacement fired.
# On a retry we strip these first so the forced variation re-expresses the body
# (same-length synonym swaps) instead of stacking more appended text, which would
# otherwise push the length ratio past the audit cap.
_ZH_DEMO_SUFFIXES = (
    "（已做轻度语言润色）",
    "这一表述在语序和衔接上已作较大调整。",
    "这一表述已按学术语气重新梳理。",
)

# Meaning-preserving academic synonym swaps used to force a visible, same-length
# change on retry. Kept clean of AI-cliché / soft-template / colloquial wording so
# the next audit does not flag the forced variation.
_ZH_FORCE_SYNONYMS = [
    ("重点关注", "着重考察"),
    ("展开讨论", "进行探讨"),
    ("实验设计", "实验方案"),
    ("本文", "该研究"),
    ("围绕", "紧扣"),
    ("强调", "突出"),
    ("所有", "全部"),
    ("结果", "成果"),
    ("需要", "应当"),
    ("自行", "独立"),
    ("遵守", "恪守"),
    ("规范", "准则"),
    ("以及", "和"),
    ("表述", "说法"),
    ("方法", "方式"),
    ("提出", "给出"),
    ("分析", "剖析"),
    ("验证", "检验"),
]


def _force_demo_variation(text: str, language: str) -> str:
    """Guarantee a visible change when a retry hint asks for a real rewrite."""
    source = strip_legacy_mock_prefix(text).strip()
    if language == "en":
        return f"{source} The wording has been revised again to improve flow while preserving the original meaning."

    for suffix in _ZH_DEMO_SUFFIXES:
        if source.endswith(suffix):
            source = source[: -len(suffix)].rstrip()
            break

    rewritten = source
    for old, new in _ZH_FORCE_SYNONYMS:
        rewritten = rewritten.replace(old, new)

    # v1.0 fix: synonym swaps alone often change far LESS than the first demo
    # attempt (which appends a suffix), so a standard-strength retry used to be
    # deterministically worse and the segment failed after 3 attempts. For
    # multi-sentence paragraphs, deterministically rotate the sentence order:
    # this guarantees a change ratio well above the standard floor without
    # inflating length past the audit cap.
    sentences = [part for part in re.findall(r"[^。！？]+[。！？]?", rewritten) if part.strip()]
    if len(sentences) >= 2:
        rewritten = "".join([sentences[-1], *sentences[:-1]])
        if not rewritten.endswith(("。", "！", "？")):
            rewritten += "。"
        return rewritten

    # Single-sentence fallback: append a light restructuring note so the output
    # is still visibly different (short segments use a relaxed change floor).
    if rewritten == source:
        joiner = "" if source.endswith(("。", "！", "？")) else "。"
        rewritten = f"{source}{joiner}此处在句式与衔接上又作了调整，但保留原有含义。"
    return rewritten


# Same-length academic synonym swaps used to make an "assertive" density demo
# visibly diverge from conservative/balanced. Kept clean of AI-cliché / colloquial
# wording so the audit does not flag the variation.
_ZH_DENSITY_SYNONYMS = [
    ("研究", "考察"),
    ("方法", "方式"),
    ("提出", "给出"),
    ("表明", "显示"),
    ("分析", "剖析"),
    ("影响", "作用"),
]


def _apply_density_variation(text: str, change_density: str) -> str:
    """Make change_density visibly affect the demo output.

    ``assertive`` applies a few extra same-length synonym swaps; ``conservative``
    and ``balanced`` keep the base demo rewrite unchanged (do-no-harm).
    """
    if change_density != "assertive":
        return text
    rewritten = text
    for old, new in _ZH_DENSITY_SYNONYMS:
        rewritten = rewritten.replace(old, new)
    return rewritten or text


def _apply_candidate_variation(text: str, candidate_index: int) -> str:
    """Deterministically diverge a later candidate's demo rewrite.

    Strips ordered connectors and swaps templated four-char phrases so candidate
    >=2 differs from candidate 1 without introducing AI-cliché residue.
    """
    source = strip_legacy_mock_prefix(text).strip()
    replacements = [
        ("首先，", ""),
        ("其次，", ""),
        ("最后，", ""),
        ("具有重要意义", "需要结合具体条件判断"),
        ("具有重要作用", "在不同样本中呈现出差异化作用"),
        ("由此可见，", ""),
        ("综上所述，", ""),
    ]
    rewritten = source
    for old, new in replacements:
        rewritten = rewritten.replace(old, new)
    if candidate_index >= 3:
        rewritten = rewritten.replace("这一表述在语序和衔接上已作较大调整。", "")
        rewritten = rewritten.replace("这一表述已按学术语气重新梳理。", "")
    return rewritten.strip() or source


def _demo_rewrite(text: str, language: str, strength: str) -> str:
    """Deterministic local rewrite for demos; real quality comes from API mode."""
    source = strip_legacy_mock_prefix(text)
    if language == "en":
        return _demo_rewrite_en(source, strength)
    return _demo_rewrite_zh(source, strength)


def _demo_rewrite_zh(text: str, strength: str) -> str:
    replacements = [
        ("综上所述，", ""),
        ("由此可见，", ""),
        ("值得注意的是，", ""),
        ("因此，", "基于这一点，"),
        ("此外，", "相应地，"),
        ("重要作用", "实际作用"),
    ]
    rewritten = text
    for old, new in replacements:
        rewritten = rewritten.replace(old, new)

    rewritten = re.sub(
        r"([^，。；;]+?)显著影响([^，。；;]+)",
        r"\1对\2产生较为明显的影响",
        rewritten,
    )

    if strength == "light":
        suffix = "（已做轻度语言润色）"
    elif strength == "strong":
        suffix = "这一表述在语序和衔接上已作较大调整。"
    else:
        suffix = "这一表述已按学术语气重新梳理。"

    if rewritten == text:
        joiner = "" if rewritten.endswith(("。", "！", "？", ".", "!", "?")) else "。"
        rewritten = f"{rewritten}{joiner}{suffix}"
    return rewritten


def _demo_rewrite_en(text: str, strength: str) -> str:
    replacements = [
        ("It is worth noting that ", ""),
        ("Furthermore, ", ""),
        ("Moreover, ", ""),
        ("plays a crucial role", "has a measurable role"),
        ("significant impact", "observable effect"),
    ]
    rewritten = text
    for old, new in replacements:
        rewritten = rewritten.replace(old, new)

    suffix = {
        "light": " The wording has been lightly polished.",
        "strong": " The sentence order and transitions have been substantially revised.",
    }.get(strength, " The expression has been reorganized in a more academic tone.")
    if rewritten == text:
        rewritten = f"{rewritten.rstrip()}{suffix}"
    return rewritten
