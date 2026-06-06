# -*- coding: utf-8 -*-
"""
humanize-academic-zh 抗检测量化自检脚本。

针对中文学术文本，计算与知网/维普/GPTZero 判别强相关的可量化指标
（统计层阈值经 49-voidborne 的 HC3-Chinese 数据集 Cohen's d 校准）：
  - 句长突发性：整体句长 CV(d=1.22)、**段内句长 CV(d=-2.08，最强单信号)**、
    短句(<10 字 d=1.21 / ≤15 字)、长句、中句占比
  - 段落节奏：段长 CV(d=-1.49)、跨段 trigram 重复(d=+1.13)、逗号密度(d=-0.47)
  - 表层套话：四字套话密度、AI 高频形容词密度
  - 句法机械度：段首显性连接词频率、模板句式命中数
  - 语气：绝对化断言密度、hedge（学术谦逊）密度

用法：
    python3 metrics.py <file.md|file.txt> [file2 ...]
    python3 metrics.py --compare 原文.md 改写.md

不联网、不调用真实检测器；给的是"结构性信号"的客观量度，
用来回答"改写到底动没动检测器真正看的东西"。
"""
import re
import sys
import statistics

# ---------- 词表 ----------
CLICHE_4 = [
    "综上所述", "由此可见", "毋庸置疑", "不可否认", "显而易见", "众所周知",
    "不言而喻", "归根结底", "不难发现", "值得注意", "总而言之", "总的来说",
    "换句话说", "一言以蔽之", "据此可知", "如前所述",
]
AI_ADJ = [
    "深远的", "深刻的", "重大的", "显著的", "全面的", "系统的", "多维的",
    "全方位的", "立体化的", "颠覆性的", "革命性的", "前瞻性的", "不可或缺",
    "至关重要", "广阔的前景", "具有重要意义", "重要意义", "有益参考", "奠定了基础",
]
ABSOLUTE = [
    "证明了", "充分说明", "完全证实", "毫无疑问", "必然导致", "必然", "绝对",
    "全部", "所有", "总是", "一定能", "必定", "充分体现", "充分证明",
]
HEDGE = [
    "可能", "或许", "在一定程度上", "在本文样本中", "似乎", "倾向于", "大致",
    "通常", "往往", "尚未", "受限于", "有待", "不一定", "并非", "未必",
    "较", "相对", "初步",
]
# 段首显性连接词
HEAD_CONN = [
    "此外", "而且", "并且", "然而", "因此", "所以", "从而", "于是", "进而",
    "另外", "首先", "其次", "再次", "最后", "总之", "综上", "由此",
]
# AI 偏爱的模板句式（句法机械度）
TEMPLATE_PAT = [
    r"由于.{0,20}?[，,].{0,20}?(因此|故|从而)",
    r"作为.{0,15}?的(重要)?(载体|角色|功能|手段|存在)",
    r"在.{0,20}?的基础上",
    r"随着.{0,20}?的(不断)?(发展|推进|深入)",
    r"扮演着.{0,15}?的角色",
    r"起到了.{0,15}?的作用",
    r"为.{0,20}?提供了.{0,10}?(参考|基础|借鉴|思路)",
]


def split_sentences(text):
    """按中文句末标点切句，剥离 markdown 标记与公式行。"""
    # 去掉代码块/表格/标题/引用标记
    lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#") or s.startswith(">") or s.startswith("|"):
            continue
        if s.startswith("**关键词") or s.startswith("关键词"):
            continue
        lines.append(s)
    body = "".join(lines)
    # 按句末标点切分（保留分号为弱边界不切，模拟"句子"）
    parts = re.split(r"(?<=[。！？!?])", body)
    sents = []
    for p in parts:
        p = p.strip()
        # 只统计含中文的句子，去掉纯标点/空
        zh = re.findall(r"[一-鿿]", p)
        if len(zh) >= 2:
            sents.append((p, len(zh)))  # 句长以中文字符数计
    return sents


def count_terms(text, terms):
    return sum(text.count(t) for t in terms)


def count_head_conn(sents):
    n = 0
    for s, _ in sents:
        head = s[:3]
        for c in HEAD_CONN:
            if s.startswith(c):
                n += 1
                break
    return n


def count_templates(text):
    n = 0
    for pat in TEMPLATE_PAT:
        n += len(re.findall(pat, text))
    return n


def para_bodies(text):
    """按空行分段，返回每段正文字符串（剥离标题/表格/引用行）。"""
    bodies = []
    for block in re.split(r"\n\s*\n", text):
        body = "".join(
            ln.strip() for ln in block.splitlines()
            if ln.strip() and not ln.strip().startswith(("#", ">", "|"))
        )
        if len(re.findall(r"[一-鿿]", body)) >= 20:  # 只统计正文段
            bodies.append(body)
    return bodies


def para_lengths(text):
    """每段中文字符数。"""
    return [len(re.findall(r"[一-鿿]", b)) for b in para_bodies(text)]


def sent_lens_of(body):
    """对单段正文切句，返回每句中文字符数。"""
    out = []
    for p in re.split(r"(?<=[。！？!?])", body):
        zh = len(re.findall(r"[一-鿿]", p))
        if zh >= 2:
            out.append(zh)
    return out


def intra_para_cv(text):
    """段内句长 CV（HC3 最强单信号，d=-2.08）：每段内部句长的变异系数，
    再对所有 ≥3 句的段落取平均。AI 文本段内句长高度均匀 → 该值偏低。"""
    cvs = []
    for b in para_bodies(text):
        sl = sent_lens_of(b)
        if len(sl) >= 3:
            m = statistics.mean(sl)
            if m:
                cvs.append(statistics.pstdev(sl) / m)
    return statistics.mean(cvs) if cvs else 0.0


def cross_para_trigram_repeat(text):
    """跨段 trigram 重复率（HC3 d=+1.13）：出现在 ≥2 个段落里的字符三元组
    占全部不同三元组的比例。AI 文本爱跨段复用相同短语 → 该值偏高。"""
    paras = para_bodies(text)
    if len(paras) < 2:
        return 0.0
    seen = {}
    for i, b in enumerate(paras):
        s = re.sub(r"[^一-鿿]", "", b)
        grams = {s[j:j + 3] for j in range(len(s) - 2)}
        for g in grams:
            seen.setdefault(g, set()).add(i)
    if not seen:
        return 0.0
    repeated = sum(1 for g, ps in seen.items() if len(ps) >= 2)
    return repeated / len(seen)


def comma_density(text):
    """逗号密度（HC3 d=-0.47）：每千字逗号数（，、）。仅作参考。"""
    body = "".join(para_bodies(text))
    zh = len(re.findall(r"[一-鿿]", body))
    commas = body.count("，") + body.count("、") + body.count(",")
    return round(commas / zh * 1000, 1) if zh else 0.0


def analyze(text, label=""):
    sents = split_sentences(text)
    lens = [n for _, n in sents]
    total_zh = sum(lens)
    nsent = len(lens)
    if nsent == 0:
        print(f"[{label}] 无可分析句子")
        return None

    mean = statistics.mean(lens)
    sd = statistics.pstdev(lens) if nsent > 1 else 0.0
    cv = sd / mean if mean else 0.0
    short10 = sum(1 for L in lens if L < 10)
    short = sum(1 for L in lens if L <= 15)
    long = sum(1 for L in lens if L >= 45)
    mid = nsent - short - long

    per_k = lambda c: round(c / total_zh * 1000, 2)  # 每千字密度

    cliche = count_terms(text, CLICHE_4)
    ai_adj = count_terms(text, AI_ADJ)
    absol = count_terms(text, ABSOLUTE)
    hedge = count_terms(text, HEDGE)
    headc = count_head_conn(sents)
    templ = count_templates(text)

    plens = para_lengths(text)
    if len(plens) > 1:
        pmean = statistics.mean(plens)
        pcv = statistics.pstdev(plens) / pmean if pmean else 0.0
    else:
        pcv = 0.0

    m = {
        "label": label,
        "字数(中文)": total_zh,
        "句数": nsent,
        "句长均值": round(mean, 1),
        "句长标准差": round(sd, 1),
        "句长CV": round(cv, 3),
        "段内句长CV": round(intra_para_cv(text), 3),
        "短句占比(<10)": round(short10 / nsent, 3),
        "短句占比(≤15)": round(short / nsent, 3),
        "中句占比(16-44)": round(mid / nsent, 3),
        "长句占比(≥45)": round(long / nsent, 3),
        "段落数": len(plens),
        "段长CV": round(pcv, 3),
        "跨段trigram重复": round(cross_para_trigram_repeat(text), 3),
        "逗号密度/千字": comma_density(text),
        "四字套话/千字": per_k(cliche),
        "AI形容词/千字": per_k(ai_adj),
        "绝对化/千字": per_k(absol),
        "hedge/千字": per_k(hedge),
        "段首连接词/百句": round(headc / nsent * 100, 1),
        "模板句式命中": templ,
        "模板句式/千字": per_k(templ),
    }
    return m


# ---------- 评分（越高越像人类，0-100）----------
def score(m):
    """把核心指标折成一个 0-100 的抗检测分。仅作相对比较参考。

    权重偏向知网 AMLC 的高敏感信号：句长突发性 > 句法机械度 > 表层套话。
    burstiness 部分新增「中句塌陷」惩罚——清完套话后句子全挤进中段，
    是改写"看起来干净却仍被高判"的头号原因。
    """
    s = 0.0
    # === 句长突发性（最重要，48 分）===
    # 段内句长 CV 是 HC3 最强单信号（d=-2.08），权重最高
    s += min(m["段内句长CV"] / 0.55, 1.0) * 16          # 段内 CV 目标 ≥0.55
    s += min(m["句长CV"] / 0.60, 1.0) * 12              # 整体 CV 目标 ≥0.60
    s += min(m["短句占比(≤15)"] / 0.20, 1.0) * 7        # 短句目标 ≥20%
    s += min(m["长句占比(≥45)"] / 0.15, 1.0) * 7        # 长句目标 ≥15%
    s += max(0, 1 - max(0, m["中句占比(16-44)"] - 0.55) / 0.30) * 6  # 中句 ≤55% 才满分
    # === 段落节奏（知网深层信号，12 分）===
    s += min(m["段长CV"] / 0.45, 1.0) * 7               # 段长 CV 目标 ≥0.45
    s += max(0, 1 - m["跨段trigram重复"] / 0.12) * 5    # 跨段重复 <0.12 满分
    # === 句法机械度（18 分，越低越好）===
    s += max(0, 1 - m["模板句式/千字"] / 2.0) * 11
    s += max(0, 1 - m["段首连接词/百句"] / 20.0) * 7
    # === 表层套话（14 分，越低越好）===
    s += max(0, 1 - m["四字套话/千字"] / 2.0) * 6
    s += max(0, 1 - m["AI形容词/千字"] / 3.0) * 4
    s += max(0, 1 - m["绝对化/千字"] / 2.0) * 4
    # === hedge（8 分）===
    s += min(m["hedge/千字"] / 6.0, 1.0) * 8
    return round(s, 1)


def print_metrics(m):
    print(f"\n===== {m['label']} =====")
    order = [
        "字数(中文)", "句数", "句长均值", "句长标准差", "句长CV", "段内句长CV",
        "短句占比(<10)", "短句占比(≤15)", "中句占比(16-44)", "长句占比(≥45)",
        "段落数", "段长CV", "跨段trigram重复", "逗号密度/千字",
        "四字套话/千字", "AI形容词/千字", "绝对化/千字", "hedge/千字",
        "段首连接词/百句", "模板句式命中", "模板句式/千字",
    ]
    for k in order:
        print(f"  {k:<16} {m[k]}")
    print(f"  {'抗检测分(0-100)':<16} {score(m)}")


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(1)
    compare = False
    if args[0] == "--compare":
        compare = True
        args = args[1:]
    ms = []
    for path in args:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        label = path.split("/")[-1]
        m = analyze(txt, label)
        if m:
            ms.append(m)
            print_metrics(m)
    if compare and len(ms) >= 2:
        a, b = ms[0], ms[1]
        print("\n===== 对比（后 - 前）=====")
        for k in ["句长CV", "段内句长CV", "短句占比(≤15)", "中句占比(16-44)",
                  "长句占比(≥45)", "段长CV", "跨段trigram重复", "四字套话/千字",
                  "AI形容词/千字", "绝对化/千字", "hedge/千字",
                  "段首连接词/百句", "模板句式/千字"]:
            d = round(b[k] - a[k], 3)
            arrow = "↑" if d > 0 else ("↓" if d < 0 else "=")
            print(f"  {k:<16} {a[k]} → {b[k]}  ({arrow}{abs(d)})")
        print(f"  {'抗检测分':<16} {score(a)} → {score(b)}  "
              f"({'↑' if score(b) > score(a) else '↓'}{abs(round(score(b)-score(a),1))})")


if __name__ == "__main__":
    main()
