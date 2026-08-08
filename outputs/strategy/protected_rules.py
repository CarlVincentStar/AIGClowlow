# -*- coding: utf-8 -*-
"""
保护区识别规则 — 供后端文档解析服务调用。
识别文档中不应该被改写的"保护区"内容，标记为 segment.protected = True。

设计原则（PRD　§ 4.3）：
  - 参考文献、公式、代码块、专有名词、直接引用、数据 → 不改写
  - 图片/表格占位符 → 不改写
  - 用户显式标记的保护区 → 不改写

用法：
    from protected_rules import ProtectionClassifier
    classifier = ProtectionClassifier()
    result = classifier.classify(text, seg_type="paragraph")
    # result.is_protected: bool
    # result.reason: str — 为什么被保护
    # result.sub_spans: list[(start, end, label)] — 段内子保护区（用于局部保护）

集成点：后端 `services/parse.py` 解析文档时，对每个 segment 调用 classify()，
        将返回 is_protected=True 的 segment 标记为 protected=True，并在调用
        RewriteProvider.rewrite() 时将 protected_context 传入。
"""

import re
from dataclasses import dataclass, field
from typing import List, Tuple, Optional


# ============================================================
# 数据类
# ============================================================

@dataclass
class ProtectionResult:
    """单段文本的保护判定结果。"""
    is_protected: bool = False
    reason: str = ""                     # 为什么被保护
    confidence: float = 1.0             # 置信度 0-1
    sub_spans: List[Tuple[int, int, str]] = field(default_factory=list)
    # sub_spans: 段内需要局部保护的字区间 [(start_char, end_char, label), ...]
    # 例如：段落中嵌入了一条参考文献 [1]，则该区间标记为 ("citation") 不被改写
    # 后端可据此对段落做"局部屏蔽"——将保护区内容替换为占位符，改写后还原


@dataclass
class SegmentInfo:
    """供 classify() 使用的段元信息。"""
    text: str
    seg_type: str = "paragraph"         # "heading" | "paragraph" | "table_cell" | "caption"
    level: Optional[int] = None          # 标题层级
    prev_seg_text: Optional[str] = None  # 前一段文本（用于跨段引用检测）
    next_seg_text: Optional[str] = None  # 后一段文本


# ============================================================
# 保护区分类器
# ============================================================

class ProtectionClassifier:
    """
    保护区判定器。

    默认规则（按优先级排序）：
      1. 参考文献条目 — 全文保护
      2. 公式 / 数学表达式 — 全文保护
      3. 图片/表格占位符 — 全文保护
      4. 代码块 — 全文保护
      5. 直接引用（引号括起） — 段内子区间保护
      6. 数据/统计值 — 段内子区间保护（保留数值，但周围文字可改写）
      7. 专有名词 / 机构名 — 段内子区间保护
      8. 章节标题中的编号 — 局部保护
      9. 致谢 / 声明 / 作者信息 — 全文保护

    用户可通过 rules_config 自定义规则优先级和阈值。
    """

    # ---- 正则 / 关键词 ----

    # 参考文献特征（中/英）
    REFERENCE_PATTERNS = [
        # 中文参考文献格式
        r'^\s*\[\d+\]',                          # [1] 开头
        r'^\s*[①②③④⑤⑥⑦⑧⑨⑩]\s',             # 带圈数字
        # 英文参考文献格式
        r'^\s*[A-Z][a-z]+,\s+[A-Z]\.',           # Smith, J.
        r'^\s*[A-Z][a-z]+,\s+[A-Z][a-z]+\s',     # Smith, John
        r'\(\d{4}[a-z]?\)',                      # (2020a)
        r'doi\s*:\s*\S+',                         # DOI
        r'ISBN\s*[\d\-X]+',                       # ISBN
        r'arXiv\s*:\s*\S+',                       # arXiv
    ]

    # 编号参考文献条目（如 "1. 张三. 某研究[J]. 2020." / "1. Smith, J. ..."）。
    # v1.0 修正：编号本身不是证据 —— 必须同时满足
    #   (a) 作者标记：编号后紧跟中文姓名(2-4字)+句读/逗号，或英文 "Surname, I."
    #   (b) 文献学标记：[J]/[M]/[D]/[C] 等文献类型号、doi/DOI、四位年份、
    #       出版社、Journal、Vol. 之一出现在该段中
    # 旧规则的"中文名,中文名"分支会把 "3、张华认为，该方法有效。" 这类
    # 正文句误保护；只看编号+单名则反向漏保护 "1. 张三. 某研究[J]. 2020."。
    # 不要恢复宽泛的 ^\s*\d+[\.\、]（会整段误保护编号正文段）。
    NUMBERED_PREFIX_PATTERN = re.compile(r"^\s*\d+[\.\、]\s*")
    NUMBERED_AUTHOR_PATTERN = re.compile(
        r"^\s*\d+[\.\、]\s*"
        r"(?:"
        # 中文作者：单作者"张三." 或多作者"张三, 李四."（第二个名字后也须句读，
        # 避免 "王某指出，该方法…" 这类 主语+动词+逗号 的正文句误判为作者）
        r"[一-鿿]{2,4}\s*(?:[.．。]|[,，、]\s*[一-鿿]{2,4}\s*[,，、.．。])"
        r"|[A-Z][a-z]+,\s+[A-Z]\."          # Smith, J.
        r"|[A-Z][a-z]+,\s+[A-Z][a-z]+\b"    # Smith, John
        r")"
    )
    BIBLIOGRAPHIC_EVIDENCE_PATTERN = re.compile(
        r"\[[JMDCANRSZ]\]"                  # GB/T 7714 文献类型标识
        r"|doi\s*:?\s*\S+|DOI\s*:?\s*\S+"
        r"|\b(?:19|20)\d{2}\b"              # 四位年份
        r"|出版社|学报|期刊"
        r"|\bJournal\b|\bProceedings\b|\bVol\.|\bpp\.\b"
        , re.IGNORECASE
    )

    # 参考文献段落特征（整段判定）
    REFERENCE_SECTION_HEADERS = [
        '参考文献', 'References', 'Bibliography',
        '文献', '引用文献', '参考', '书目',
    ]

    # 公式特征
    FORMULA_PATTERNS = [
        # LaTeX 公式
        r'\$\$.+?\$\$',          # 块级公式
        r'\$.+?\$',              # 行内公式
        r'\\begin\{equation\}',  # equation 环境
        r'\\begin\{align\}',     # align 环境
        r'\\begin\{gather\}',    # gather 环境
        r'\\frac\{',             # 分数
        r'\\sum_',               # 求和
        r'\\int_',               # 积分
        r'\\prod_',              # 连乘
        r'\\sqrt\{',             # 根号
        r'\\alpha|\\beta|\\gamma|\\delta|\\epsilon|\\theta|\\lambda|\\mu|\\sigma|\\omega',  # 希腊字母
        # 纯数学文本模式
        r'^\s*[∀∃∂∇∫∑∏√∞≈≠≤≥±×÷∈∉⊂⊃∪∩∧∨¬→←↔⇒⇐⇔]\s*$',
        r'^\s*[\(\)\[\]\{\}⟨⟩\^\_\+\-\*\/\=<>|&‖′″]\s*$',
        # 纯数字+算符+变量的短行（要求至少含一个数学算符，避免误判普通英文标题）
        r'^\s*(?=.*[=+\-*/^_<>])[\(\)\[\]A-Za-z0-9_\s\^\+\-\*\/\=\.\,\;\:]{3,80}\s*$',
    ]

    # 图表占位符
    FIGURE_TABLE_PATTERNS = [
        r'\[图\s*\d+[：:].*?\]',          # [图 1: ...]
        r'\[表\s*\d+[：:].*?\]',          # [表 1: ...]
        r'\[Figure\s*\d+[：:].*?\]',
        r'\[Table\s*\d+[：:].*?\]',
        r'<img\s+.*?>',                    # HTML img
        r'!\[.*?\]\(.*?\)',               # Markdown 图片
    ]

    # 代码块
    CODE_PATTERNS = [
        r'```[\s\S]*?```',                 # Markdown 代码块
        r'^\s{4,}\S',                      # 缩进代码
        r'^\s*[a-zA-Z_]\w*\s*[\(]\s*[\)]\s*[\{:]',  # 函数定义
        r'^\s*(def|class|function|import|from|return|if|for|while|try|except)\s',
        r'^\s*(public|private|protected|static|void|int|float|string|bool)\s',
    ]

    # 引号括起的直接引用
    QUOTE_PATTERNS = [
        r'["""][^"""]{10,}["""]',          # 中文引号
        r'"[^"]{10,}"',                    # 英文双引号
        r"'[^']{10,}'",                    # 英文单引号
        r'「[^」]{10,}」',                   # 日式引号
        r'『[^』]{10,}』',
    ]

    # 数据/统计值 — 局部保护
    DATA_PATTERNS = [
        r'\d+\.?\d*\s*[%％]',              # 百分比
        r'\d+\.\d{2,}',                    # 高精度小数（可能是 p 值、系数）
        r'[pP]\s*[<>=≤≥]\s*0?\.\d+',      # p < 0.05, p=0.031
        r'[tT]\s*[=＝]\s*\-?\d+\.\d+',     # t = 3.81
        r'[Nn]\s*[=＝]\s*\d+',             # N = 1234
        r'\d{4}\s*[—–\-]\s*\d{4}',         # 年份范围 2015-2023
        r'[ββ]\s*[=＝]\s*\-?\d+\.\d+',    # β = 0.42
        r'[RrR²²]\s*[=＝]\s*\d+\.\d+',    # R² = 0.85
    ]

    # 专有名词模式（机构名、人名、地名、理论名）
    PROPER_NOUN_PATTERNS = [
        r'[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+',       # 多词英文专名：World Trade Organization
        r'[A-Z]{2,}',                              # 全大写缩写：OECD, DID, IV
        r'[\u4e00-\u9fff]{2,4}(?:大学|学院|研究所|研究院|中心|医院|银行|公司|集团|基金会|学会|协会|委员会|部|厅|局|处|司)',  # 中文机构
        r'[\u4e00-\u9fff]{1,3}(?:省|市|县|区|镇|乡|村)',  # 地名
        r'(?:定理|定律|效应|模型|理论|假说|猜想|引理|推论|方程|不等式|公式)',  # 理论/模型名
        r'(?:ChatGPT|GPT|Claude|Gemini|DeepSeek|Llama|BERT)',  # 已知 AI 模型名
    ]

    # 章节标题编号模式
    HEADING_NUMBER_PATTERNS = [
        r'^[一二三四五六七八九十]+[、．.]',
        r'^[（(][一二三四五六七八九十]+[)）]',
        r'^\d+(?:\.\d+)*\s+',
        r'^第[一二三四五六七八九十\d]+[章节]',
    ]

    # 不需要改写的内容类型
    NON_REWRITE_SECTION_HEADERS = [
        '致谢', 'Acknowledgments', 'Acknowledgements',
        '声明', 'Declaration', '原创性声明',
        '作者简介', '作者信息', 'Author Information',
        '附录', 'Appendix',
        '注释', 'Notes',
        '参考文献', 'References',
    ]

    def __init__(self, rules_config: Optional[dict] = None):
        """
        Args:
            rules_config: 自定义规则配置，可覆盖默认规则。
                {
                    "protect_references": True,
                    "protect_formulas": True,
                    "protect_code": True,
                    "protect_quotes": True,
                    "protect_data_values": True,
                    "protect_proper_nouns": True,
                    "protect_heading_numbers": True,
                    "protect_acknowledgments": True,
                    "data_value_mode": "local",    # "local"=段内子区间保护 / "full"=整段保护
                    "quote_mode": "local",          # "local"=段内子区间保护 / "full"=整段保护
                    "min_quote_length": 10,         # 最短引用字符数（小于此不保护）
                }
        """
        self.config = {
            "protect_references": True,
            "protect_formulas": True,
            "protect_figure_placeholders": True,
            "protect_code": True,
            "protect_quotes": True,
            "protect_data_values": True,
            "protect_proper_nouns": True,
            "protect_heading_numbers": True,
            "protect_acknowledgments": True,
            "data_value_mode": "local",     # 数据/统计值只做局部保护（保留值，改文字）
            "quote_mode": "local",           # 引用做局部保护
            "min_quote_length": 10,
        }
        if rules_config:
            self.config.update(rules_config)

    # ================================================================
    # 主接口
    # ================================================================

    def classify(self, seg: SegmentInfo) -> ProtectionResult:
        """
        判定一个段是否应被保护（不改写）。

        Args:
            seg: SegmentInfo 对象，含文本、类型、上下文等。

        Returns:
            ProtectionResult: is_protected + reason + sub_spans
        """
        text = seg.text
        if not text or not text.strip():
            return ProtectionResult()

        # 按优先级依次检查

        # 1. 参考文献条目 → 整段保护
        result = self._check_reference_entry(seg)
        if result.is_protected:
            return result

        # 2. 公式/数学表达式 → 整段保护
        result = self._check_formula(text)
        if result.is_protected:
            return result

        # 3. 图表占位符 → 整段保护
        result = self._check_figure_placeholder(text)
        if result.is_protected:
            return result

        # 4. 代码块 → 整段保护
        result = self._check_code(text)
        if result.is_protected:
            return result

        # 5. 致谢/声明/作者信息标题 → 整段保护
        result = self._check_acknowledgment(seg)
        if result.is_protected:
            return result

        # 6. 以下是"部分保护"——整段可改写，但特定子区间保留原样
        sub_spans = []

        # 6a. 直接引用（引号内）→ 子区间保护
        if self.config["protect_quotes"]:
            sub_spans.extend(self._find_quotes(text))

        # 6b. 数据/统计值 → 子区间保护
        if self.config["protect_data_values"]:
            sub_spans.extend(self._find_data_values(text))

        # 6c. 专有名词 → 子区间保护
        if self.config["protect_proper_nouns"]:
            sub_spans.extend(self._find_proper_nouns(text))

        # 6d. 标题编号 → 子区间保护
        if self.config["protect_heading_numbers"] and seg.seg_type == "heading":
            sub_spans.extend(self._find_heading_numbers(text))

        # 去重、排序、合并重叠
        sub_spans = self._merge_spans(sub_spans)

        if sub_spans:
            return ProtectionResult(
                is_protected=False,  # 不是整段保护
                reason=f"段内含 {len(sub_spans)} 处子保护区",
                sub_spans=sub_spans,
            )

        return ProtectionResult()

    # ================================================================
    # 各规则检查方法
    # ================================================================

    def _check_reference_entry(self, seg: SegmentInfo) -> ProtectionResult:
        """检查是否为参考文献条目。"""
        if not self.config["protect_references"]:
            return ProtectionResult()

        text = seg.text.strip()

        # 如果前一段是"参考文献"标题，当前段很可能是条目
        if seg.prev_seg_text:
            prev = seg.prev_seg_text.strip()
            for header in self.REFERENCE_SECTION_HEADERS:
                if header in prev:
                    return ProtectionResult(
                        is_protected=True,
                        reason=f"位于'{header}'之后的参考文献条目"
                    )

        # 编号参考文献条目（"1. 张三. 某研究[J]. 2020." / "1. Smith, J. ..."）。
        # 需要 作者标记 + 文献学证据 同时成立；普通编号正文段
        # （"1. 本文围绕…" / "3、张华认为，…"）缺少文献学证据，不会命中。
        if (
            self.NUMBERED_PREFIX_PATTERN.match(text)
            and self.NUMBERED_AUTHOR_PATTERN.match(text)
            and self.BIBLIOGRAPHIC_EVIDENCE_PATTERN.search(text)
        ):
            return ProtectionResult(
                is_protected=True,
                reason="参考文献编号条目",
                confidence=0.9,
            )

        # 检查自身是否匹配参考文献格式
        for pat in self.REFERENCE_PATTERNS:
            if re.match(pat, text):
                return ProtectionResult(
                    is_protected=True,
                    reason=f"匹配参考文献格式: {pat}"
                )

        # 检查自身是否为"参考文献"标题
        for header in self.REFERENCE_SECTION_HEADERS:
            if header in text and len(text) < 30:
                return ProtectionResult(
                    is_protected=True,
                    reason=f"参考文献章节标题: '{header}'"
                )

        return ProtectionResult()

    def _check_formula(self, text: str) -> ProtectionResult:
        """检查是否为公式或数学表达式。"""
        if not self.config["protect_formulas"]:
            return ProtectionResult()

        # 纯 LaTeX 公式段 → 整段保护
        for pat in self.FORMULA_PATTERNS:
            matches = re.findall(pat, text)
            if matches:
                # 如果公式占据整段的大部分，保护整段
                matched_len = sum(len(m) for m in matches)
                if matched_len > len(text) * 0.5:
                    return ProtectionResult(
                        is_protected=True,
                        reason=f"数学公式/LaTeX: {pat[:40]}..."
                    )

        return ProtectionResult()

    def _check_figure_placeholder(self, text: str) -> ProtectionResult:
        """检查是否为图片/表格占位符。"""
        if not self.config["protect_figure_placeholders"]:
            return ProtectionResult()

        for pat in self.FIGURE_TABLE_PATTERNS:
            if re.search(pat, text):
                return ProtectionResult(
                    is_protected=True,
                    reason=f"图片/表格占位符: {pat[:40]}..."
                )

        return ProtectionResult()

    def _check_code(self, text: str) -> ProtectionResult:
        """检查是否为代码块。"""
        if not self.config["protect_code"]:
            return ProtectionResult()

        # Markdown 代码块
        if text.startswith("```"):
            return ProtectionResult(
                is_protected=True,
                reason="Markdown 代码块"
            )

        # 代码特征：多行缩进、关键字
        lines = text.split("\n")
        code_lines = 0
        for line in lines:
            for pat in self.CODE_PATTERNS[2:]:  # 后 4 个模式
                if re.match(pat, line):
                    code_lines += 1
                    break

        if code_lines >= len(lines) * 0.6 and len(lines) >= 2:
            return ProtectionResult(
                is_protected=True,
                reason="代码特征（函数定义/关键字/缩进）"
            )

        return ProtectionResult()

    def _check_acknowledgment(self, seg: SegmentInfo) -> ProtectionResult:
        """检查是否为致谢/声明/作者信息。"""
        if not self.config["protect_acknowledgments"]:
            return ProtectionResult()

        text = seg.text.strip()
        for header in self.NON_REWRITE_SECTION_HEADERS:
            if text.startswith(header) or (header in text and len(text) < 40):
                return ProtectionResult(
                    is_protected=True,
                    reason=f"不需改写的内容: '{header}'"
                )

        return ProtectionResult()

    # ================================================================
    # 子区间查找方法
    # ================================================================

    def _find_quotes(self, text: str) -> List[Tuple[int, int, str]]:
        """查找引号内的直接引用。"""
        spans = []
        for pat in self.QUOTE_PATTERNS:
            for m in re.finditer(pat, text):
                if m.end() - m.start() >= self.config["min_quote_length"]:
                    spans.append((m.start(), m.end(), "quote"))
        return spans

    def _find_data_values(self, text: str) -> List[Tuple[int, int, str]]:
        """查找数据/统计值。"""
        spans = []
        for pat in self.DATA_PATTERNS:
            for m in re.finditer(pat, text):
                spans.append((m.start(), m.end(), "data_value"))
        return spans

    def _find_proper_nouns(self, text: str) -> List[Tuple[int, int, str]]:
        """查找专有名词。"""
        spans = []
        for pat in self.PROPER_NOUN_PATTERNS:
            for m in re.finditer(pat, text):
                # 排除过短的匹配（如单独的 "AI" 出现在正常句子中）
                if m.end() - m.start() >= 3:
                    spans.append((m.start(), m.end(), "proper_noun"))
        return spans

    def _find_heading_numbers(self, text: str) -> List[Tuple[int, int, str]]:
        """查找标题中的编号部分。"""
        spans = []
        for pat in self.HEADING_NUMBER_PATTERNS:
            m = re.match(pat, text)
            if m:
                spans.append((m.start(), m.end(), "heading_number"))
                break
        return spans

    # ================================================================
    # 工具方法
    # ================================================================

    def _merge_spans(self, spans: List[Tuple[int, int, str]]) -> List[Tuple[int, int, str]]:
        """去重、排序、合并重叠区间。重叠时取更大的区间。"""
        if not spans:
            return []

        # 按起始位置排序
        spans = sorted(spans, key=lambda x: (x[0], -x[1]))

        merged = []
        current = spans[0]
        for span in spans[1:]:
            if span[0] <= current[1]:  # 重叠
                # 合并：取更大的结束位置，标签用更优先的（data_value > quote > proper_noun）
                priority = {"data_value": 0, "quote": 1, "proper_noun": 2, "heading_number": 3}
                if priority.get(span[2], 99) < priority.get(current[2], 99):
                    label = span[2]
                else:
                    label = current[2]
                current = (current[0], max(current[1], span[1]), label)
            else:
                merged.append(current)
                current = span
        merged.append(current)

        # 去重（完全相同）
        seen = set()
        unique = []
        for s in merged:
            key = (s[0], s[1])
            if key not in seen:
                seen.add(key)
                unique.append(s)

        return unique


# ============================================================
# 便捷函数（供后端直接 import 使用）
# ============================================================

# 全局单例
_classifier: Optional[ProtectionClassifier] = None


def get_classifier(rules_config: Optional[dict] = None) -> ProtectionClassifier:
    """获取（或创建）保护区分类器实例。"""
    global _classifier
    if _classifier is None or rules_config is not None:
        _classifier = ProtectionClassifier(rules_config)
    return _classifier


def is_protected(text: str, seg_type: str = "paragraph",
                 prev_text: Optional[str] = None,
                 next_text: Optional[str] = None) -> ProtectionResult:
    """
    便捷函数：判定一段文本是否应被保护。

    Args:
        text: 段文本内容
        seg_type: "heading" | "paragraph" | "table_cell" | "caption"
        prev_text: 前一段文本（用于判断是否在参考文献区域内）
        next_text: 后一段文本

    Returns:
        ProtectionResult
    """
    classifier = get_classifier()
    seg = SegmentInfo(
        text=text,
        seg_type=seg_type,
        prev_seg_text=prev_text,
        next_seg_text=next_text,
    )
    return classifier.classify(seg)


# ============================================================
# 与 RewriteProvider 的集成示例
# ============================================================

def mask_protected_spans(text: str, sub_spans: List[Tuple[int, int, str]]) -> Tuple[str, dict]:
    """
    将段内的子保护区替换为占位符，返回掩码后的文本和还原映射表。
    改写服务对掩码文本做改写，再根据映射表还原保护区。

    Args:
        text: 原始文本
        sub_spans: ProtectionResult.sub_spans

    Returns:
        (masked_text, placeholder_map)
        placeholder_map: {placeholder_id: original_text}
    """
    if not sub_spans:
        return text, {}

    # 按起始位置倒序排列（从后往前替换，避免索引偏移）
    spans = sorted(sub_spans, key=lambda x: x[0], reverse=True)
    placeholder_map = {}
    masked = text

    for i, (start, end, label) in enumerate(spans):
        placeholder_id = f"__PROTECTED_{label}_{i}__"
        original = masked[start:end]
        placeholder_map[placeholder_id] = original
        masked = masked[:start] + placeholder_id + masked[end:]

    return masked, placeholder_map


def restore_protected_spans(rewritten: str, placeholder_map: dict) -> str:
    """将改写后的文本中的占位符还原为原始保护区内容。"""
    result = rewritten
    for placeholder_id, original in placeholder_map.items():
        result = result.replace(placeholder_id, original)
    return result


# ============================================================
# 自测
# ============================================================

if __name__ == "__main__":
    # 测试 1: 参考文献条目
    seg = SegmentInfo(text="[1] Smith, J. (2020). A study of AI detection. Journal of Testing, 15(3), 200-215.")
    result = is_protected(seg.text)
    assert result.is_protected, f"应该识别参考文献条目: {result}"
    print(f"✓ 测试1通过: 参考文献 → {result.reason}")

    # 测试 2: 公式
    seg = SegmentInfo(text="$$y_i = \\beta_0 + \\beta_1 x_i + \\epsilon_i$$")
    result = is_protected(seg.text)
    assert result.is_protected, f"应该识别公式: {result}"
    print(f"✓ 测试2通过: 公式 → {result.reason}")

    # 测试 3: 含数据的普通段落（子区间保护）
    seg = SegmentInfo(text="回归结果显示，数字化转型的系数 β=0.42，在 1% 水平上显著（p<0.01），N=15230。")
    result = is_protected(seg.text)
    assert not result.is_protected, f"普通段落不应整段保护: {result}"
    assert len(result.sub_spans) > 0, f"应该找到数据子区间: {result}"
    print(f"✓ 测试3通过: 数据子区间 → {result.sub_spans}")

    # 测试 4: 代码块
    seg = SegmentInfo(text="def calculate_score(text):\n    tokens = tokenize(text)\n    return len(tokens)")
    result = is_protected(seg.text)
    assert result.is_protected, f"应该识别代码块: {result}"
    print(f"✓ 测试4通过: 代码块 → {result.reason}")

    # 测试 5: 引号内引用（子区间保护）
    seg = SegmentInfo(text='正如 Smith (2020) 所指出，"AI-generated text typically exhibits lower burstiness in sentence-length distribution compared to human writing。"这一发现对我们的分析至关重要。')
    result = is_protected(seg.text)
    assert not result.is_protected, f"含引用的段落不应整段保护"
    quote_spans = [s for s in result.sub_spans if s[2] == "quote"]
    assert len(quote_spans) > 0, f"应该找到引用子区间: {result}"
    print(f"✓ 测试5通过: 引用子区间 → {quote_spans}")

    # 测试 6: 掩码-还原回环
    text = '系数 β=0.42（p<0.01），N=15230，"significant effect"'
    seg = SegmentInfo(text=text)
    result = is_protected(seg.text)
    masked, pmap = mask_protected_spans(text, result.sub_spans)
    restored = restore_protected_spans(masked, pmap)
    assert restored == text, f"掩码-还原回环失败:\n原始: {text}\n掩码: {masked}\n还原: {restored}"
    print(f"✓ 测试6通过: 掩码-还原回环正确")

    # 测试 7: 致谢标题
    seg = SegmentInfo(text="致谢")
    result = is_protected(seg.text)
    assert result.is_protected, f"应该保护致谢标题: {result}"
    print(f"✓ 测试7通过: 致谢 → {result.reason}")

    # 测试 8: 位于参考文献标题之后的条目
    seg = SegmentInfo(
        text="Smith, J. (2020). Title of paper. Journal, 10(2), 100-120.",
        prev_seg_text="参考文献"
    )
    result = is_protected(seg.text, prev_text=seg.prev_seg_text)
    assert result.is_protected, f"参考文献标题后的条目应该被保护: {result}"
    print(f"✓ 测试8通过: 参考文献后条目 → {result.reason}")

    print("\n所有自测通过 ✓")
