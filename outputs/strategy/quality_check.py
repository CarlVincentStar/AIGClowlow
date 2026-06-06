# -*- coding: utf-8 -*-
"""
改写质量自检 — 供后端任务执行器调用。
对改写后的文本做多维质量评估，输出通过/需重试/失败的判定。

设计原则：
  - 规则检（快速、确定性）为主；可选模型检（需额外 API 调用）为辅
  - 聚焦两个维度：原意保持度 + 可读性
  - 输出明确信号：pass / retry / fail

用法：
    from quality_check import QualityChecker
    checker = QualityChecker()
    result = checker.check(original_text, rewritten_text, language="zh", strength="standard")

集成点：后端 services/task_runner.py 在每段改写完成后调用 check()，
        若 result.action == "retry" 则触发重试（最多 N 次），
        若 result.action == "fail" 则标记该段为 failed 不阻塞其余段。

依赖：
  - 可选：metrics.py（同目录下的量化指标脚本），用于句长和段落的统计层检查。
    如果不可用，本节退化为仅做基本规则检。
"""

import re
import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from enum import Enum


# ---- 尝试加载 metrics.py（可选依赖） ----
try:
    from metrics import analyze as metrics_analyze, score as metrics_score
    _METRICS_AVAILABLE = True
except ImportError:
    _METRICS_AVAILABLE = False


# ============================================================
# 数据类
# ============================================================

class CheckAction(str, Enum):
    PASS = "pass"      # 通过，提交结果
    RETRY = "retry"    # 存在问题但可重试修复
    FAIL = "fail"      # 严重问题，标记失败


@dataclass
class CheckIssue:
    """一条质量问题。"""
    category: str          # "meaning_preservation" | "readability" | "structural" | "redline"
    severity: str          # "critical" | "major" | "minor"
    description: str
    location_hint: str = ""  # 原文中的大致位置描述


@dataclass
class QualityResult:
    """质量检查结果。"""
    action: CheckAction = CheckAction.PASS
    overall_score: float = 100.0     # 0-100

    # 分项得分
    meaning_score: float = 100.0     # 原意保持度 0-100
    readability_score: float = 100.0 # 可读性 0-100
    structural_score: float = 100.0  # 结构/统计层得分 0-100
    redline_score: float = 100.0     # 红线违规（0=有违规，100=无违规）

    issues: List[CheckIssue] = field(default_factory=list)
    retry_hint: str = ""             # 给重试的提示（追加到 prompt）


# ============================================================
# 质量检查器
# ============================================================

class QualityChecker:
    """
    改写质量检查器。

    检查维度（按优先级）：
      1. 红线检查 — 致命错误（捏造数据、篡改引用、术语改变） → fail
      2. 原意保持 — 核心信息是否丢失或扭曲 → retry/fail
      3. 可读性 — 是否通顺自然 → retry
      4. 统计层 — 句长/段落分布是否达标 → retry
      5. 硬约束 — AI 套话是否清干净 → retry

    阈值设计原则：
      - 红线命中 1 条 = fail（不可通过重试修复，需人工干预）
      - 原意分数 < 70 = fail
      - 综合 < 60 = retry
      - 综合 ≥ 60 = pass
    """

    # ---- 中文红线词表 ----
    ZH_ABSOLUTE_REDLINE = [
        "证明了", "充分说明", "完全证实", "毫无疑问", "必然导致",
        "绝对", "全部", "所有", "总是", "必定",
    ]
    ZH_CLICHE_REDLINE = [
        "综上所述", "由此可见", "毋庸置疑", "不可否认", "显而易见", "众所周知",
        "不言而喻", "归根结底", "不难发现", "值得注意",
    ]
    ZH_AI_ADJ_REDLINE = [
        "深远的", "深刻的", "重大的", "全方位的", "颠覆性的",
        "不可或缺", "至关重要", "具有重要意义", "前景广阔",
    ]
    ZH_VAGUE_ATTRIBUTION = [
        "专家认为", "研究表明", "业内普遍认为", "有观点认为", "一些学者指出",
    ]

    # ---- 英文红线词表 ----
    EN_ABSOLUTE_REDLINE = [
        "proves", "conclusively demonstrates", "undoubtedly", "necessarily",
        "always", "inevitably", "without exception", "absolutely",
    ]
    EN_CLICHE_REDLINE = [
        "it is worth noting that", "it should be pointed out that",
        "it is important to highlight that", "it goes without saying that",
        "needless to say", "as is well known",
    ]
    EN_AI_ADJ_REDLINE = [
        "groundbreaking", "revolutionary", "transformative", "cutting-edge",
        "paramount", "unprecedented", "game-changing",
    ]
    EN_VAGUE_ATTRIBUTION = [
        "scholars argue", "research shows", "it is widely believed",
        "the literature suggests", "experts agree",
    ]

    def __init__(self, config: Optional[dict] = None):
        """
        Args:
            config: 自定义配置
                {
                    "language": "zh",                    # "zh" | "en"
                    "strength": "standard",              # "mild" | "standard" | "aggressive"
                    "enable_metrics": True,              # 是否启用 metrics.py 统计层检查
                    "min_meaning_score": 70,             # 原意最低通过分
                    "min_overall_score": 60,             # 综合最低通过分
                    "max_retries": 2,                    # 最多重试次数（外部使用）
                    "retry_temperature_boost": 0.1,      # 重试时 temperature 增量
                }
        """
        self.config = {
            "language": "zh",
            "strength": "standard",
            "enable_metrics": True,
            "min_meaning_score": 70,
            "min_overall_score": 60,
            "max_retries": 2,
            "retry_temperature_boost": 0.1,
        }
        if config:
            self.config.update(config)

    # ================================================================
    # 主接口
    # ================================================================

    def check(self, original: str, rewritten: str,
              language: Optional[str] = None,
              strength: Optional[str] = None) -> QualityResult:
        """
        对改写结果做质量检查。

        Args:
            original: 原始文本
            rewritten: 改写后文本
            language: 覆盖配置的 language
            strength: 覆盖配置的 strength

        Returns:
            QualityResult: pass / retry / fail + 分项得分 + issues
        """
        lang = language or self.config["language"]
        strg = strength or self.config["strength"]

        issues: List[CheckIssue] = []

        # === 1. 红线检查（致命） ===
        redline_score, redline_issues = self._check_redlines(original, rewritten, lang)
        issues.extend(redline_issues)
        critical_issues = [i for i in redline_issues if i.severity == "critical"]

        # === 2. 原意保持 ===
        meaning_score, meaning_issues = self._check_meaning(original, rewritten, lang)
        issues.extend(meaning_issues)

        # === 3. 可读性 ===
        readability_score, readability_issues = self._check_readability(rewritten, lang)
        issues.extend(readability_issues)

        # === 4. 统计层（structual） ===
        if self.config["enable_metrics"] and _METRICS_AVAILABLE:
            structural_score, structural_issues = self._check_structural(rewritten, lang, strg)
        else:
            structural_score, structural_issues = 100.0, []
        issues.extend(structural_issues)

        # === 5. 硬约束 ===
        constraint_score, constraint_issues = self._check_constraints(rewritten, lang)
        issues.extend(constraint_issues)

        # === 综合判定 ===
        # 权重：红线 0% / 原意 35% / 可读 25% / 统计 25% / 约束 15%
        overall = (
            meaning_score * 0.35 +
            readability_score * 0.25 +
            structural_score * 0.25 +
            constraint_score * 0.15
        )

        # 红线有 critical → 直接 fail
        if critical_issues:
            action = CheckAction.FAIL
        elif meaning_score < self.config["min_meaning_score"]:
            action = CheckAction.FAIL
        elif overall < self.config["min_overall_score"]:
            action = CheckAction.RETRY
        else:
            action = CheckAction.PASS

        # 生成重试提示
        retry_hint = ""
        if action == CheckAction.RETRY:
            retry_hint = self._build_retry_hint(issues, lang)

        return QualityResult(
            action=action,
            overall_score=round(overall, 1),
            meaning_score=round(meaning_score, 1),
            readability_score=round(readability_score, 1),
            structural_score=round(structural_score, 1),
            redline_score=round(redline_score, 1),
            issues=issues,
            retry_hint=retry_hint,
        )

    # ================================================================
    # 红线检查
    # ================================================================

    def _check_redlines(self, original: str, rewritten: str, lang: str) -> Tuple[float, List[CheckIssue]]:
        """检查致命红线：捏造数据、篡改引用、术语改变。"""
        issues = []

        # ---- 1. 数字一致性 ----
        orig_numbers = set(re.findall(r'\d+\.?\d*', original))
        rewritten_numbers = set(re.findall(r'\d+\.?\d*', rewritten))

        # 改写后不应出现原文中没有的数字（除非是占位符变更）
        new_numbers = rewritten_numbers - orig_numbers
        # 过滤掉明显的年份 1900-2030 和常见数字
        suspicious_new = []
        for n in new_numbers:
            f = float(n)
            if 1900 <= f <= 2030:
                continue  # 年份可能是从"上世纪九十年代"改写为"1990s"
            if f in (0, 0.0, 1, 1.0, 100, 100.0):
                continue
            suspicious_new.append(n)

        if suspicious_new:
            issues.append(CheckIssue(
                category="redline",
                severity="critical",
                description=f"改写后出现原文没有的数字: {suspicious_new[:5]}（可能是捏造）",
            ))

        # ---- 2. 引用完整性 ----
        # 中文引用：[1], [2-5], (张三, 2020)
        zh_cite_pat = r'\[[\d\-,; ]+\]|（[^）]{2,10}，\d{4}[a-z]?）|\([^)]{2,20},\s*\d{4}[a-z]?\)'
        orig_cites = set(re.findall(zh_cite_pat if lang == "zh" else r'\([^)]{2,20},\s*\d{4}[a-z]?\)|\[\d+\]', original))
        rewritten_cites = set(re.findall(zh_cite_pat if lang == "zh" else r'\([^)]{2,20},\s*\d{4}[a-z]?\)|\[\d+\]', rewritten))

        # 原文的引用不应丢失
        missing = orig_cites - rewritten_cites
        if missing:
            issues.append(CheckIssue(
                category="redline",
                severity="major",
                description=f"改写后丢失 {len(missing)} 条原文引用: {list(missing)[:3]}",
            ))

        # ---- 3. 术语一致性（快速抽样） ----
        # 提取原文中的专业术语（大写词汇、中文双字以上专名）
        if lang == "zh":
            terms_orig = set(re.findall(r'[\u4e00-\u9fff]{3,8}(?:模型|效应|理论|定理|方法|变量|指标|系数|指数|检验|回归|估计|样本|数据|分析)', original))
        else:
            terms_orig = set(re.findall(r'[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,4}', original))

        terms_missing = []
        for term in terms_orig:
            if term not in rewritten:
                # 简化版术语检查（实际可用编辑距离做更精确的检测）
                terms_missing.append(term)

        if len(terms_missing) > len(terms_orig) * 0.3 and len(terms_orig) > 3:
            issues.append(CheckIssue(
                category="redline",
                severity="major",
                description=f"改写后术语丢失过多 ({len(terms_missing)}/{len(terms_orig)}): {terms_missing[:5]}",
            ))

        # 计分：无 critical = 100；每多一个 major -10
        critical_count = sum(1 for i in issues if i.severity == "critical")
        major_count = sum(1 for i in issues if i.severity == "major")
        score = max(0, 100 - critical_count * 50 - major_count * 10)

        return score, issues

    # ================================================================
    # 原意保持检查
    # ================================================================

    def _check_meaning(self, original: str, rewritten: str, lang: str) -> Tuple[float, List[CheckIssue]]:
        """检查原意是否保持。"""
        issues = []

        # ---- 1. 长度漂移 ----
        orig_len = len(original)
        rewr_len = len(rewritten)
        ratio = rewr_len / orig_len if orig_len > 0 else 1.0

        if ratio < 0.5:
            issues.append(CheckIssue(
                category="meaning_preservation",
                severity="critical",
                description=f"改写后长度严重缩水（{rewr_len}/{orig_len} = {ratio:.1%}），可能丢失大量信息",
            ))
        elif ratio < 0.7:
            issues.append(CheckIssue(
                category="meaning_preservation",
                severity="major",
                description=f"改写后长度明显缩短（{rewr_len}/{orig_len} = {ratio:.1%}），请检查是否有信息遗漏",
            ))
        elif ratio > 1.5:
            issues.append(CheckIssue(
                category="meaning_preservation",
                severity="major",
                description=f"改写后长度膨胀过度（{rewr_len}/{orig_len} = {ratio:.1%}），可能添加了额外内容",
            ))

        # ---- 2. 关键词覆盖（快速语义保存估算） ----
        if lang == "zh":
            # 提取原文的独立词汇（基于标点和虚词分割后取 2-4 字片段，去重叠）
            # 使用更鲁棒的方法：提取所有非重叠的 2-3 字片段
            def extract_keywords(text: str) -> set:
                # 先去除数字、标点、英文
                cleaned = re.sub(r'[\d\s\W_a-zA-Z]+', '', text)
                # 用滑动窗口取 trigram（3 字）
                trigrams = set()
                for i in range(len(cleaned) - 2):
                    trigrams.add(cleaned[i:i+3])
                return trigrams

            orig_words = extract_keywords(original)
            rewr_words = extract_keywords(rewritten)

            # 过滤纯虚词 trigram
            stop_trigrams = {'因此','然而','此外','而且','但是','所以','从而','于是','进而',
                           '并且','以及','或者','可以','能够','可能','应该','已经','没有',
                           '一个','一种','这个','那个','这些','那些','不过','虽然','因为'}
            orig_content = orig_words - stop_trigrams
            rewr_content = rewr_words - stop_trigrams

            if orig_content:
                overlap = orig_content & rewr_content
                coverage = len(overlap) / len(orig_content)

                # 短文本（< 50 字符）放宽关键词覆盖率要求
                min_coverage = 0.20 if len(original) < 50 else 0.30

                if coverage < min_coverage * 0.5:
                    issues.append(CheckIssue(
                        category="meaning_preservation",
                        severity="major",  # 降级为 major，避免短文本误判
                        description=f"关键词覆盖率过低（{coverage:.1%}），原意可能严重偏离",
                    ))
                elif coverage < min_coverage:
                    issues.append(CheckIssue(
                        category="meaning_preservation",
                        severity="minor",
                        description=f"关键词覆盖率偏低（{coverage:.1%}），部分原意可能丢失",
                    ))
        else:
            # 英文：词级覆盖率（小写去重）
            import re as _re
            orig_words_en = set(_re.findall(r'\b[a-z]{3,}\b', original.lower()))
            rewr_words_en = set(_re.findall(r'\b[a-z]{3,}\b', rewritten.lower()))
            stop_en = {'the', 'and', 'that', 'this', 'with', 'for', 'from', 'have', 'are', 'was', 'were', 'been',
                      'which', 'their', 'they', 'not', 'but', 'has', 'had', 'its', 'can', 'may', 'also'}
            orig_en = orig_words_en - stop_en
            rewr_en = rewr_words_en - stop_en
            if orig_en:
                coverage = len(orig_en & rewr_en) / len(orig_en)
                if coverage < 0.3:
                    issues.append(CheckIssue(
                        category="meaning_preservation",
                        severity="critical",
                        description=f"Keyword coverage too low ({coverage:.1%}), meaning may be severely altered",
                    ))
                elif coverage < 0.5:
                    issues.append(CheckIssue(
                        category="meaning_preservation",
                        severity="major",
                        description=f"Keyword coverage low ({coverage:.1%}), partial meaning loss possible",
                    ))

        # 计分
        critical_count = sum(1 for i in issues if i.severity == "critical")
        major_count = sum(1 for i in issues if i.severity == "major")
        # 叠加长度漂移惩罚
        length_penalty = max(0, abs(1.0 - ratio) - 0.15) * 50  # 超出 ±15% 开始扣分
        score = max(0, 100 - critical_count * 40 - major_count * 15 - length_penalty)

        return score, issues

    # ================================================================
    # 可读性检查
    # ================================================================

    def _check_readability(self, rewritten: str, lang: str) -> Tuple[float, List[CheckIssue]]:
        """检查改写后文本的可读性。"""
        issues = []

        if lang == "zh":
            # ---- 中文可读性 ----

            # 1. 句长极值检查
            sentences = re.split(r'[。！？!?]', rewritten)
            sentences = [s.strip() for s in sentences if len(re.findall(r'[\u4e00-\u9fff]', s)) >= 2]

            if sentences:
                lens = [len(re.findall(r'[\u4e00-\u9fff]', s)) for s in sentences]

                # 超短句堆积（> 30% < 5 字）
                ultra_short = sum(1 for L in lens if L < 5)
                if ultra_short / len(lens) > 0.3:
                    issues.append(CheckIssue(
                        category="readability",
                        severity="major",
                        description=f"超短句（< 5 字）占比过高（{ultra_short}/{len(lens)} = {ultra_short/len(lens):.0%}），文本可能破碎",
                    ))

                # 超长句（> 100 字，单句难以理解）
                ultra_long = sum(1 for L in lens if L > 100)
                if ultra_long > 0:
                    issues.append(CheckIssue(
                        category="readability",
                        severity="minor",
                        description=f"存在 {ultra_long} 句超长句（> 100 字），可能影响阅读",
                    ))

            # 2. 生僻字/非通用字符检查
            rare_chars = re.findall(r'[㐀-䶵𠀀-𨏿]', rewritten)  # CJK 扩展区
            if rare_chars:
                issues.append(CheckIssue(
                    category="readability",
                    severity="major",
                    description=f"出现 {len(rare_chars)} 个生僻字/扩展区字符: {rare_chars[:5]}",
                ))

            # 3. 中英混排不当
            # 英文字母后紧跟中文字符无空格
            mixed_bad = re.findall(r'[a-zA-Z][\u4e00-\u9fff]', rewritten)
            if len(mixed_bad) > len(rewritten) * 0.01:  # > 1%
                issues.append(CheckIssue(
                    category="readability",
                    severity="minor",
                    description=f"中英混排格式可能不佳（{len(mixed_bad)} 处）",
                ))

        else:
            # ---- 英文可读性 ----

            # 1. 句子长度极值
            sents = re.split(r'(?<=[.!?])\s+', rewritten)
            if sents:
                lens = [len(s.split()) for s in sents if s.strip()]
                ultra_long = sum(1 for L in lens if L > 60)
                if ultra_long > 0:
                    issues.append(CheckIssue(
                        category="readability",
                        severity="minor",
                        description=f"{ultra_long} excessively long sentences (>60 words)",
                    ))

            # 2. 连续重复词
            words = re.findall(r'\b\w+\b', rewritten.lower())
            repeats = 0
            for i in range(len(words) - 1):
                if words[i] == words[i+1] and words[i] not in ('the', 'a', 'an', 'and', 'or', 'but'):
                    repeats += 1
            if repeats > 2:
                issues.append(CheckIssue(
                    category="readability",
                    severity="minor",
                    description=f"{repeats} consecutive word repetitions found",
                ))

            # 3. 全大写词（可能是尖叫式强调）
            allcaps = re.findall(r'\b[A-Z]{4,}\b', rewritten)
            if len(allcaps) > len(rewritten.split()) * 0.05:
                issues.append(CheckIssue(
                    category="readability",
                    severity="minor",
                    description=f"High density of ALL-CAPS words ({len(allcaps)})",
                ))

        major = sum(1 for i in issues if i.severity == "major")
        minor = sum(1 for i in issues if i.severity == "minor")
        score = max(0, 100 - major * 20 - minor * 5)

        return score, issues

    # ================================================================
    # 统计层检查（依赖 metrics.py）
    # ================================================================

    def _check_structural(self, rewritten: str, lang: str, strength: str) -> Tuple[float, List[CheckIssue]]:
        """统计层检查：句长 CV、段落节奏等。"""
        if not _METRICS_AVAILABLE:
            return 100.0, []

        issues = []
        m = metrics_analyze(rewritten, label="rewritten")
        if not m:
            return 100.0, []

        ms = metrics_score(m)

        # 自适应阈值：aggressive 要求更严，mild 放宽
        thresholds = {
            "mild":       {"cv": 0.30, "intra_cv": 0.30, "short10": 0.02, "short15": 0.10, "long": 0.05, "mid_max": 0.75},
            "standard":   {"cv": 0.45, "intra_cv": 0.45, "short10": 0.03, "short15": 0.15, "long": 0.10, "mid_max": 0.65},
            "aggressive": {"cv": 0.55, "intra_cv": 0.55, "short10": 0.05, "short15": 0.20, "long": 0.15, "mid_max": 0.55},
        }
        t = thresholds.get(strength, thresholds["standard"])

        if lang == "zh":
            # 段内句长 CV（最强信号）
            if m["段内句长CV"] < t["intra_cv"]:
                issues.append(CheckIssue(
                    category="structural",
                    severity="major",
                    description=f"段内句长 CV 偏低（{m['段内句长CV']} < {t['intra_cv']}），段内节奏仍平",
                    location_hint="检查每段内部是否有长短句对比",
                ))

            # 整体句长 CV
            if m["句长CV"] < t["cv"]:
                issues.append(CheckIssue(
                    category="structural",
                    severity="major" if m["句长CV"] < t["cv"] * 0.7 else "minor",
                    description=f"句长 CV 偏低（{m['句长CV']} < {t['cv']}）",
                ))

            # 短句配额
            if m["短句占比(<10)"] < t["short10"]:
                issues.append(CheckIssue(
                    category="structural",
                    severity="minor",
                    description=f"短句（<10字）占比偏低（{m['短句占比(<10)']} < {t['short10']}）",
                ))

            # 中句塌陷
            if m["中句占比(16-44)"] > t["mid_max"]:
                issues.append(CheckIssue(
                    category="structural",
                    severity="major",
                    description=f"中句占比过高（{m['中句占比(16-44)']} > {t['mid_max']}），句长塌陷到中段",
                ))

            # 长句
            if m["长句占比(≥45)"] < t["long"]:
                issues.append(CheckIssue(
                    category="structural",
                    severity="minor",
                    description=f"长句占比偏低（{m['长句占比(≥45)']} < {t['long']}），长句可能被误砍",
                ))

        score = ms if ms is not None else 60.0
        return score, issues

    # ================================================================
    # 硬约束检查
    # ================================================================

    def _check_constraints(self, rewritten: str, lang: str) -> Tuple[float, List[CheckIssue]]:
        """检查 AI 套话、绝对化断言等硬约束。"""
        issues = []

        if lang == "zh":
            # P01 四字套话 — aggressive 零容忍，mild 放宽
            cliche_count = sum(rewritten.count(w) for w in self.ZH_CLICHE_REDLINE)
            cliche_limit = {"mild": 3, "standard": 1, "aggressive": 0}.get(
                self.config["strength"], 1
            )
            if cliche_count > cliche_limit:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major" if cliche_count > 3 else "minor",
                    description=f"四字套话残留 {cliche_count} 处（上限 {cliche_limit}）",
                ))

            # P16 绝对化断言
            absol_count = sum(rewritten.count(w) for w in self.ZH_ABSOLUTE_REDLINE)
            absol_limit = {"mild": 2, "standard": 1, "aggressive": 0}.get(
                self.config["strength"], 1
            )
            if absol_count > absol_limit:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major",
                    description=f"绝对化断言 {absol_count} 处未降级（上限 {absol_limit}）",
                ))

            # P17 模糊归因
            vague_count = sum(rewritten.count(w) for w in self.ZH_VAGUE_ATTRIBUTION)
            if vague_count > 0:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major",
                    description=f"模糊归因 {vague_count} 处（'研究表明/专家认为'）未具体化",
                ))

            # P03 AI 高频形容词
            ai_adj_count = sum(rewritten.count(w) for w in self.ZH_AI_ADJ_REDLINE)
            adj_limit = {"mild": 5, "standard": 3, "aggressive": 1}.get(
                self.config["strength"], 3
            )
            if ai_adj_count > adj_limit:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="minor",
                    description=f"AI 高频形容词 {ai_adj_count} 个（上限 {adj_limit}）",
                ))

        else:
            # 英文约束
            cliche_count = sum(rewritten.lower().count(w) for w in self.EN_CLICHE_REDLINE)
            if cliche_count > 1:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major",
                    description=f"Filler phrases remain: {cliche_count} instances",
                ))

            absol_count = sum(rewritten.lower().count(w) for w in self.EN_ABSOLUTE_REDLINE)
            if absol_count > 0:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major",
                    description=f"Absolute claims not downgraded: {absol_count} instances",
                ))

            vague_count = sum(rewritten.lower().count(w) for w in self.EN_VAGUE_ATTRIBUTION)
            if vague_count > 0:
                issues.append(CheckIssue(
                    category="constraint",
                    severity="major",
                    description=f"Vague attribution: {vague_count} instances",
                ))

        major = sum(1 for i in issues if i.severity == "major")
        minor = sum(1 for i in issues if i.severity == "minor")
        score = max(0, 100 - major * 20 - minor * 5)

        return score, issues

    # ================================================================
    # 重试提示构建
    # ================================================================

    def _build_retry_hint(self, issues: List[CheckIssue], lang: str) -> str:
        """根据 issues 构建给下一轮重试的 prompt 追加指令。"""
        if not issues:
            return ""

        hints = []
        for issue in issues:
            if issue.severity == "major":
                hints.append(f"- {issue.description}")

        if lang == "zh":
            prefix = "\n\n【上一轮问题，本轮请修复】\n"
        else:
            prefix = "\n\n[Issues from previous attempt — please fix in this round]\n"

        return prefix + "\n".join(hints[:5]) if hints else ""


# ============================================================
# 便捷函数
# ============================================================

def quick_check(original: str, rewritten: str,
                language: str = "zh", strength: str = "standard") -> QualityResult:
    """一行调用：快速质量检查。"""
    checker = QualityChecker({"language": language, "strength": strength})
    return checker.check(original, rewritten)


# ============================================================
# 自测
# ============================================================

if __name__ == "__main__":
    # 测试 1: 正常改写 → 应通过
    orig = "本研究基于2015-2023年的面板数据，实证检验了数字化转型对企业绩效的影响。结果表明，数字化转型显著促进了企业绩效提升。"
    rewr = "我们利用2015-2023年面板数据，估计了数字化转型对企业全要素生产率的影响。结果显示，数字化程度提高与企业绩效改善存在正向关联。"
    result = quick_check(orig, rewr)
    assert result.action in (CheckAction.PASS, CheckAction.RETRY), f"正常改写应通过或重试: {result.action}"
    print(f"✓ 测试1: action={result.action.value}, score={result.overall_score}")
    if result.issues:
        for i in result.issues:
            print(f"  - [{i.severity}] {i.description}")

    # 测试 2: 数字被删改 → 应检测到问题
    orig2 = "在2015-2023年间，我们收集了N=15,230家企业的面板数据。回归系数 β=0.42，在1%水平上显著（p<0.01）。"
    rewr2 = "在2010-2018年间，我们收集了N=8,000家企业的面板数据。回归系数 β=0.15，在5%水平上显著（p=0.04）。"
    result = quick_check(orig2, rewr2)
    has_number_issue = any("原文没有的数字" in i.description for i in result.issues)
    print(f"✓ 测试2: action={result.action.value}, 检测到数字变化={has_number_issue}")
    if result.issues:
        for i in result.issues:
            print(f"  - [{i.severity}] {i.description}")

    # 测试 3: AI 套话残留 → 应 retry
    orig3 = "综上所述，数字化转型具有重要意义，值得注意。"
    rewr3 = "综上所述，数字化转型毋庸置疑地具有深远的重大意义，值得注意。"  # 套话反而更多了
    result = quick_check(orig3, rewr3, strength="aggressive")
    print(f"✓ 测试3: action={result.action.value}, 套话检测:")
    if result.issues:
        for i in result.issues:
            print(f"  - [{i.severity}] {i.description}")

    # 测试 4: 英文测试
    orig4 = "This study demonstrates that the intervention significantly improves outcomes."
    rewr4 = "Our analysis provides evidence that the intervention is associated with improved outcomes, though causality cannot be conclusively established in this observational setting (N=1,234)."
    result = quick_check(orig4, rewr4, language="en", strength="standard")
    print(f"✓ 测试4 (EN): action={result.action.value}, score={result.overall_score}")

    print("\n所有自测完成 ✓")
