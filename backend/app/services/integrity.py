"""Language-independent academic integrity anchors for rewrite hard-gating.

This module deliberately checks only lexical facts that can be compared
deterministically.  It does not claim semantic equivalence.  Width, spacing,
and common punctuation variants are normalized, while value/order changes,
protected-term case changes, negation changes, and comparison-direction
changes are treated as hard integrity failures.
"""

from __future__ import annotations

import re
import unicodedata
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class IntegrityStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"


AnchorKind = Literal[
    "numbers",
    "citations",
    "authors",
    "protected_terms",
    "negations",
    "negation_scopes",
    "comparisons",
    "comparison_relations",
]


class IntegrityIssue(BaseModel):
    code: str
    anchor: AnchorKind
    message: str


class IntegrityReport(BaseModel):
    status: IntegrityStatus
    issues: list[IntegrityIssue] = Field(default_factory=list)
    anchors_before: dict[str, list[str]] = Field(default_factory=dict)
    anchors_after: dict[str, list[str]] = Field(default_factory=dict)


_NUMBER_PATTERN = re.compile(
    r"[+-]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s*%)?"
)
_BRACKET_CITATION_PATTERN = re.compile(r"\[[0-9][0-9,;:\-–—\s]*\]")
_PARENTHETICAL_PATTERN = re.compile(r"\(([^()]{1,160})\)")
_YEAR_PATTERN = re.compile(r"(?:19|20)\d{2}[a-z]?", re.IGNORECASE)
_LATIN_NAME_PATTERN = re.compile(r"[A-Z][A-Za-z.'’\-]*")
_CJK_AUTHOR_PART_PATTERN = re.compile(r"[\u4e00-\u9fff·]{2,6}")
_NARRATIVE_LATIN_AUTHOR_PATTERN = re.compile(
    r"(?<![A-Za-z])(?P<authors>[A-Z][A-Za-z.'’\-]*"
    r"(?:\s+et\s+al\.?)?"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z.'’\-]*)*)\s*$"
)
_CJK_PERSON_NAME = (
    r"(?:(?:欧阳|司马|上官|诸葛|东方|皇甫|尉迟|公孙|慕容|司徒|令狐)"
    r"[\u4e00-\u9fff·]{1,2}|"
    r"[赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯管卢莫柯房裘缪解应宗丁宣贲邓郁单杭洪包诸左石崔吉龚程嵇邢滑裴陆荣翁荀羊甄曲封芮储靳邴松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全班仰秋仲伊宫宁仇栾暴甘厉戎祖武符刘景詹束龙叶幸司郜黎蓟薄印宿白怀蒲台从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻党翟谭贡劳逄姬申扶堵冉宰郦雍郤璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎连茹习艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公]"
    r"[\u4e00-\u9fff·]{1,2})"
)
_NARRATIVE_CJK_AUTHOR_PATTERN = re.compile(
    rf"(?<![\u4e00-\u9fffA-Za-z0-9·])(?P<authors>{_CJK_PERSON_NAME}(?:等)?"
    rf"(?:[、，,&和与]{_CJK_PERSON_NAME})*)\s*$"
)
_NARRATIVE_CJK_CONTEXT_AUTHOR_PATTERN = re.compile(
    rf"(?:根据|援引|参照|由)\s*(?P<authors>{_CJK_PERSON_NAME}(?:等)?"
    rf"(?:[、，,&和与]{_CJK_PERSON_NAME})*)\s*$"
)
_CJK_NARRATIVE_NON_AUTHOR_TERMS = {
    "报告",
    "表明",
    "方法",
    "方向",
    "发现",
    "结果",
    "模型",
    "年份",
    "期间",
    "季度",
    "认为",
    "研究",
    "显示",
    "指出",
    "月份",
}
_LATIN_AUTHOR_STOPWORDS = {
    "The",
    "This",
    "That",
    "Table",
    "Figure",
    "Appendix",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
    "Spring",
    "Summer",
    "Autumn",
    "Fall",
    "Winter",
}
_CJK_TIME_PREFIXES = ("截至", "截止", "约", "大约", "公元", "至", "自", "从")

_ZH_NEGATION_PATTERN = re.compile(
    # Longer forms come first so one semantic negation yields one anchor.
    # Common lexical prefixes (无人机/非线性/未知) are explicitly excluded.
    r"并非|并不|不是|没有|未能|不能|不会|不可|从未|否认|否定"
    r"|未(?!知|来|成年)"
    r"|无(?!人机|锡|穷|限|线性)"
    r"|非(?!常|线性|参数|正式|结构|对称|金属|洲|遗)"
    r"|不(?!仅|但|同)"
)
_EN_NEGATION_PATTERN = re.compile(
    r"\b(?:not|no|never|without|neither|nor|cannot|can't|won't|"
    r"isn't|aren't|wasn't|weren't|doesn't|don't|didn't|hasn't|haven't|hadn't)\b",
    re.IGNORECASE,
)

_ZH_COMPARISON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("increase", re.compile(r"增加|增长|上升|提高|提升|增强|扩大|改善|促进|正向")),
    ("decrease", re.compile(r"减少|下降|降低|减弱|缩小|恶化|抑制|负向")),
    ("higher", re.compile(r"高于|大于|超过|更多|较高|更高")),
    ("lower", re.compile(r"低于|小于|少于|更少|较低|更低")),
)
_EN_COMPARISON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "increase",
        re.compile(
            r"\b(?:increase[sd]?|increasing|rise[sn]?|rising|grew|grown|grow(?:s|ing)?|"
            r"improve[sd]?|improving|positive(?:ly)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "decrease",
        re.compile(
            r"\b(?:decrease[sd]?|decreasing|drop(?:s|ped|ping)?|fall(?:s|ing)?|fell|"
            r"fallen|reduce[sd]?|reducing|decline[sd]?|negative(?:ly)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "higher",
        re.compile(r"\b(?:higher|greater|more|above|exceed(?:s|ed|ing)?)\b", re.IGNORECASE),
    ),
    ("lower", re.compile(r"\b(?:lower|less|below)\b", re.IGNORECASE)),
)


def _normalize_width(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "").replace("’", "'")
    normalized = normalized.translate(
        str.maketrans({"٪": "%", "٫": ".", "٬": ",", "−": "-"})
    )
    # NFKC handles full-width digits; this also canonicalizes other Unicode Nd
    # forms (for example Arabic-Indic digits) without interpreting words.
    return "".join(
        str(unicodedata.decimal(char))
        if unicodedata.category(char) == "Nd"
        else char
        for char in normalized
    )


def _normalize_number(token: str) -> str:
    normalized = _normalize_width(token).replace(",", "")
    return re.sub(r"\s+", "", normalized)


def _number_anchors(text: str) -> list[str]:
    normalized = _normalize_width(text)
    anchors: list[str] = []
    for match in _NUMBER_PATTERN.finditer(normalized):
        token = match.group(0)
        if token.startswith(("-", "+")):
            preceding = normalized[: match.start()].rstrip()
            # A sign joining two numeric tokens is a range separator, not the
            # sign of the second value: 2015-2023 and [12-14].
            if preceding and preceding[-1].isdigit():
                token = token[1:].lstrip()
        anchors.append(_normalize_number(token))
    return anchors


def _normalize_citation(token: str) -> str:
    normalized = _normalize_width(token).translate(
        str.maketrans(
            {"，": ",", "；": ";", "：": ":", "–": "-", "—": "-", "−": "-"}
        )
    )
    return re.sub(r"\s+", "", normalized)


def _parse_author_expression(expression: str) -> list[str]:
    expression = expression.strip(" ,，")
    if not expression:
        return []

    if re.search(r"[\u4e00-\u9fff]", expression):
        cleaned = re.sub(r"等\.?$", "", expression.strip())
        if cleaned.startswith(_CJK_TIME_PREFIXES):
            return []
        parts = [part.strip().rstrip("等") for part in re.split(r"[、，,&和与]", cleaned)]
        if not parts or any(not _CJK_AUTHOR_PART_PATTERN.fullmatch(part) for part in parts):
            return []
        return parts

    cleaned = re.sub(r"\bet\s+al\.?", "", expression, flags=re.IGNORECASE)
    cleaned = re.sub(r"\band\b|&|,", " ", cleaned, flags=re.IGNORECASE)
    tokens = [token for token in cleaned.split() if token]
    if not tokens or any(not _LATIN_NAME_PATTERN.fullmatch(token) for token in tokens):
        return []
    authors = [token.rstrip(".") for token in tokens]
    if any(author in _LATIN_AUTHOR_STOPWORDS for author in authors):
        return []
    return authors


def _narrative_citation_authors(text_before_parenthesis: str) -> list[str]:
    match = _NARRATIVE_LATIN_AUTHOR_PATTERN.search(text_before_parenthesis)
    if match is not None:
        return _parse_author_expression(match.group("authors"))
    cjk_match = _NARRATIVE_CJK_AUTHOR_PATTERN.search(text_before_parenthesis)
    if cjk_match is None:
        cjk_match = _NARRATIVE_CJK_CONTEXT_AUTHOR_PATTERN.search(
            text_before_parenthesis
        )
    if cjk_match is None:
        return []
    expression = cjk_match.group("authors")
    if expression.rstrip("等") in _CJK_NARRATIVE_NON_AUTHOR_TERMS:
        return []
    return _parse_author_expression(expression)


def _parse_parenthetical_unit(unit: str) -> tuple[str, list[str]] | None:
    normalized = _normalize_width(unit).strip()
    year_match = _YEAR_PATTERN.search(normalized)
    if year_match is None:
        return None
    if _YEAR_PATTERN.search(normalized[year_match.end() :]) is not None:
        return None

    prefix = normalized[: year_match.start()].strip(" ,，")
    suffix = normalized[year_match.end() :].strip(" ,，")
    if suffix:
        return None
    year = year_match.group(0).lower()
    if not prefix:
        return (f"year:{year}", [])
    authors = _parse_author_expression(prefix)
    if not authors:
        return None
    return (f"authors:{'&'.join(authors)}:{year}", authors)


def _citation_and_author_anchors(text: str) -> tuple[list[str], list[str]]:
    normalized = _normalize_width(text)
    occurrences: list[tuple[int, str, list[str]]] = []

    for match in _BRACKET_CITATION_PATTERN.finditer(normalized):
        occurrences.append((match.start(), _normalize_citation(match.group(0)), []))

    for match in _PARENTHETICAL_PATTERN.finditer(normalized):
        units = re.split(r"[;；]", match.group(1))
        parsed_units = [_parse_parenthetical_unit(unit) for unit in units]
        if not parsed_units or any(parsed is None for parsed in parsed_units):
            continue
        canonical_units: list[str] = []
        authors: list[str] = []
        for parsed in parsed_units:
            assert parsed is not None
            canonical, unit_authors = parsed
            canonical_units.append(canonical)
            authors.extend(unit_authors)
        if len(canonical_units) == 1 and not authors and canonical_units[0].startswith("year:"):
            authors = _narrative_citation_authors(normalized[: match.start()])
            if authors:
                year = canonical_units[0].removeprefix("year:")
                canonical_units[0] = f"authors:{'&'.join(authors)}:{year}"
        occurrences.append((match.start(), ";".join(canonical_units), authors))

    citations: list[str] = []
    authors: list[str] = []
    for _, citation, citation_authors in sorted(occurrences, key=lambda item: item[0]):
        citations.append(citation)
        authors.extend(citation_authors)
    return citations, authors


def _protected_term_anchors(text: str, protected_terms: list[str]) -> list[str]:
    normalized = _normalize_width(text)
    occurrences: list[tuple[int, str]] = []
    for raw_term in protected_terms:
        term = _normalize_width(raw_term).strip()
        if not term:
            continue
        canonical_term = re.sub(r"\s+", " ", term)
        parts = re.split(r"\s+", term)
        pattern = re.compile(r"\s+".join(re.escape(part) for part in parts))
        for match in pattern.finditer(normalized):
            occurrences.append((match.start(), canonical_term))
    return [term for _, term in sorted(occurrences, key=lambda item: (item[0], item[1]))]


def _negation_anchors(text: str, language: str) -> list[str]:
    normalized = _normalize_width(text)
    pattern = _EN_NEGATION_PATTERN if language == "en" else _ZH_NEGATION_PATTERN
    return ["negation" for _ in pattern.finditer(normalized)]


_EN_SUBJECT_TRAILING_WORDS = {
    "am",
    "are",
    "be",
    "been",
    "being",
    "did",
    "do",
    "does",
    "had",
    "has",
    "have",
    "is",
    "markedly",
    "remain",
    "remains",
    "significantly",
    "slightly",
    "statistically",
    "substantially",
    "was",
    "were",
}
_EN_GENERIC_METRIC_WORDS = {
    "comparison",
    "level",
    "mean",
    "rate",
    "score",
    "value",
}
_EN_LEADING_WORDS = {"a", "an", "but", "the", "whereas", "while"}
_ZH_NEGATION_LEFT_PREDICATES = (
    "保持",
    "维持",
    "认为",
    "表明",
    "显示",
    "支持",
    "达到",
    "存在",
    "发生",
    "具有",
)
_EN_GROUP_TARGET_PATTERN = re.compile(r"\bgroup\s+[a-z0-9][a-z0-9-]*\b", re.IGNORECASE)


def _left_clause(text: str, end: int, language: str) -> str:
    prefix = text[:end]
    boundary = re.compile(
        r"(?:[.!?;,:]|\b(?:but|whereas|while)\b)" if language == "en" else r"[。！？；;，,：:]",
        re.IGNORECASE,
    )
    matches = list(boundary.finditer(prefix))
    return prefix[matches[-1].end() :] if matches else prefix


def _right_clause(text: str, start: int, language: str) -> str:
    suffix = text[start:]
    boundary = re.compile(
        r"(?:[.!?;,:]|\b(?:but|whereas|while)\b)" if language == "en" else r"[。！？；;，,：:]",
        re.IGNORECASE,
    )
    match = boundary.search(suffix)
    return suffix[: match.start()] if match else suffix


def _normalize_local_operand(fragment: str, language: str) -> str:
    normalized = _normalize_width(fragment).strip().lower()
    if language != "en":
        normalized = re.sub(r"[\s的]+$", "", normalized)
        normalized = re.sub(r"(?:仍然|依然|显著|明显|相对|较)$", "", normalized)
        normalized = re.sub(r"(?:的)?(?:均值|数值|水平|比例|得分)$", "", normalized)
        return re.sub(r"\s+", "", normalized).strip("'\"()[]{}")

    words = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", normalized)
    while words and words[0] in _EN_LEADING_WORDS:
        words.pop(0)
    while words and words[-1] in _EN_SUBJECT_TRAILING_WORDS:
        words.pop()
    if len(words) >= 2 and words[-2] == "in" and words[-1].isdigit():
        del words[-2:]
    while words and words[-1] in _EN_GENERIC_METRIC_WORDS:
        words.pop()
    return " ".join(words[-8:])


def _negation_scope_anchors(text: str, language: str) -> list[str]:
    normalized = _normalize_width(text)
    pattern = _EN_NEGATION_PATTERN if language == "en" else _ZH_NEGATION_PATTERN
    anchors: list[str] = []
    for match in pattern.finditer(normalized):
        left = _left_clause(normalized, match.start(), language)
        if language != "en" and left.endswith(_ZH_NEGATION_LEFT_PREDICATES):
            subject = next(
                predicate
                for predicate in _ZH_NEGATION_LEFT_PREDICATES
                if left.endswith(predicate)
            )
        else:
            subject = _normalize_local_operand(left, language)
        if language == "en" and not subject:
            sentence_suffix = re.split(r"[.!?;]", normalized[match.end() :], maxsplit=1)[0]
            targets = _EN_GROUP_TARGET_PATTERN.findall(sentence_suffix)
            subject = "&".join(target.lower() for target in targets)
        if subject:
            anchors.append(f"subject:{subject}")
    return anchors


def _comparison_anchors(text: str, language: str) -> list[str]:
    normalized = _normalize_width(text)
    patterns = _EN_COMPARISON_PATTERNS if language == "en" else _ZH_COMPARISON_PATTERNS
    occurrences: list[tuple[int, int, str]] = []
    for direction, pattern in patterns:
        occurrences.extend(
            (match.start(), match.end(), direction) for match in pattern.finditer(normalized)
        )
    # Keep order and repetition so two relations cannot swap subjects while
    # retaining the same unordered set of direction words.
    return [direction for _, _, direction in sorted(occurrences)]


def _comparison_relation_anchors(text: str, language: str) -> list[str]:
    normalized = _normalize_width(text)
    patterns = _EN_COMPARISON_PATTERNS if language == "en" else _ZH_COMPARISON_PATTERNS
    occurrences: list[tuple[int, int, str, str]] = []
    for direction, pattern in patterns:
        occurrences.extend(
            (match.start(), match.end(), direction, match.group(0).lower())
            for match in pattern.finditer(normalized)
        )

    anchors: list[str] = []
    for start, end, direction, operator in sorted(occurrences):
        if direction not in {"higher", "lower"}:
            continue
        left = _left_clause(normalized, start, language)
        right = _right_clause(normalized, end, language)
        subject_fragment = left
        object_fragment = right

        if language == "en":
            direct_object = operator in {"above", "below"} or operator.startswith("exceed")
            than_match = re.match(r"\s+than\s+(.+)$", right, re.IGNORECASE)
            qualified_than_match = re.match(
                r"\s+[^,;:.!?]{1,80}?\s+than\s+(.+)$", right, re.IGNORECASE
            )
            if direct_object:
                object_fragment = right
            elif than_match is not None:
                object_fragment = than_match.group(1)
            elif operator in {"more", "less"} and qualified_than_match is not None:
                object_fragment = qualified_than_match.group(1)
            else:
                inverse = re.match(
                    r"\s*(?P<object>.+?)\s+(?:comparison|benchmark)\s+"
                    r"(?:leaves?|finds?|shows?)\s+(?P<subject>.+?)\s*$",
                    left,
                    re.IGNORECASE,
                )
                if inverse is None:
                    continue
                subject_fragment = inverse.group("subject")
                object_fragment = inverse.group("object")

        subject = _normalize_local_operand(subject_fragment, language)
        object_ = _normalize_local_operand(object_fragment, language)
        if subject and object_:
            anchors.append(f"{direction}|subject:{subject}|object:{object_}")
    return anchors


def extract_integrity_anchors(
    text: str,
    *,
    language: str,
    protected_terms: list[str] | None = None,
) -> dict[str, list[str]]:
    citations, authors = _citation_and_author_anchors(text)
    return {
        "numbers": _number_anchors(text),
        "citations": citations,
        "authors": authors,
        "protected_terms": _protected_term_anchors(text, protected_terms or []),
        "negations": _negation_anchors(text, language),
        "negation_scopes": _negation_scope_anchors(text, language),
        "comparisons": _comparison_anchors(text, language),
        "comparison_relations": _comparison_relation_anchors(text, language),
    }


_ISSUE_MESSAGES: dict[AnchorKind, str] = {
    "numbers": "数字、年份或百分比的值、数量或顺序发生变化。",
    "citations": "引用标记、作者年份或引用顺序发生变化。",
    "authors": "引文中的作者姓名或作者顺序发生变化。",
    "protected_terms": "用户保护术语丢失、增添、改序或大小写发生变化。",
    "negations": "否定关系发生变化，需要核对原意。",
    "negation_scopes": "否定词对应的局部主体发生变化，需要核对原意。",
    "comparisons": "增减、高低或比较方向发生变化，需要核对原意。",
    "comparison_relations": "局部比较关系的主体或客体发生变化，需要核对原意。",
}


def _issue_message(anchor: AnchorKind, before: list[str], after: list[str]) -> str:
    return f"{_ISSUE_MESSAGES[anchor]} 原文锚点 {before[:8]}，改写后锚点 {after[:8]}。"


def check_integrity(
    original: str,
    rewritten: str,
    *,
    language: str,
    protected_terms: list[str] | None = None,
) -> IntegrityReport:
    """Compare deterministic academic anchors in all languages and sections."""

    before = extract_integrity_anchors(
        original,
        language=language,
        protected_terms=protected_terms,
    )
    after = extract_integrity_anchors(
        rewritten,
        language=language,
        protected_terms=protected_terms,
    )
    issues: list[IntegrityIssue] = []
    for anchor in (
        "numbers",
        "citations",
        "authors",
        "protected_terms",
        "negations",
        "negation_scopes",
        "comparisons",
        "comparison_relations",
    ):
        if before[anchor] != after[anchor]:
            issues.append(
                IntegrityIssue(
                    code=f"{anchor}_changed",
                    anchor=anchor,
                    message=_issue_message(anchor, before[anchor], after[anchor]),
                )
            )
    return IntegrityReport(
        status=IntegrityStatus.FAILED if issues else IntegrityStatus.PASSED,
        issues=issues,
        anchors_before=before,
        anchors_after=after,
    )
