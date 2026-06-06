# -*- coding: utf-8 -*-
"""humanize-academic-zh 整包完整性 + 交叉引用闭环自检。"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), 'humanize-academic-zh')

# ---------- 工具 ----------
def read(path):
    with open(os.path.join(ROOT, path), encoding='utf-8') as f:
        return f.read()

def lines_of(path):
    return read(path).splitlines()

def ok(b):
    return "✓" if b else "✗"

results = {"pass": 0, "fail": 0, "warn": 0}

def check(label, cond, warn=False):
    if cond:
        results["pass"] += 1
        print(f"  ✓ {label}")
    elif warn:
        results["warn"] += 1
        print(f"  ⚠ {label}")
    else:
        results["fail"] += 1
        print(f"  ✗ {label}")

# ---------- 1. 文件清单完整性 ----------
print("=== 1. 文件清单完整性 ===")
expected = [
    "SKILL.md", "SYSTEM_PROMPT.md", "README.md", "CHANGELOG.md", "LICENSE",
    "references/patterns.md", "references/academic-sections.md",
    "references/scoring.md", "references/detector-mapping.md",
    "references/examples.md", "references/tier-wordlist.md",
    "references/vip-redundancy.md", "references/metrics.py",
    "references/statistical-signals.md",
]
for p in expected:
    check(f"{p} 存在", os.path.exists(os.path.join(ROOT, p)))

# ---------- 2. SKILL.md § 章节预算 ----------
print("\n=== 2. SKILL.md § 章节结构 ===")
skill_lines = lines_of("SKILL.md")
headings = [(i + 1, l.rstrip()) for i, l in enumerate(skill_lines) if l.startswith('## §')]
check(f"§ 数量 = 15（实际 {len(headings)}）", len(headings) == 15)
budget = {1:30, 2:40, 3:80, 4:30, 5:35, 6:130, 7:30, 8:55, 9:42,
          10:30, 11:32, 12:40, 13:65, 14:30, 15:32}
print("  各 § 行数 / 预算（更新后预算）:")
for i in range(len(headings)):
    n1, t1 = headings[i]
    snum = int(t1.split()[2])
    n2 = headings[i + 1][0] if i + 1 < len(headings) else len(skill_lines) + 1
    actual = n2 - n1
    b = budget.get(snum, '?')
    status = ok(isinstance(b, int) and actual <= b)
    print(f"    § {snum}: {actual} 行 / 预算 {b} {status}")

check(f"SKILL.md 总行数 ≤ 630（实际 {len(skill_lines)}）", len(skill_lines) <= 630)

# ---------- 3. § 11 检测器名称一致性 ----------
print("\n=== 3. § 11 五检测器一致性（SKILL / SYSTEM_PROMPT / detector-mapping）===")
skill_text = read("SKILL.md")
sp_text = read("SYSTEM_PROMPT.md")
dm_text = read("references/detector-mapping.md")
detectors = ['知网 AMLC', '万方', '维普通达', 'Turnitin 中文版', 'GPTZero 中文']
for name in detectors:
    check(f"SKILL.md 含 {name}", name in skill_text)
    check(f"SYSTEM_PROMPT.md 含 {name}", name in sp_text)
    check(f"detector-mapping.md 含 {name}", name in dm_text)

# ---------- 4. 12 章节一致性 ----------
print("\n=== 4. 12 章节一致性 ===")
chapters = ['摘要', '引言', '文献综述', '假设', '数据', '模型',
            '基准结果', '机制', '异质性', '稳健性', '讨论', '结论']
asec = read("references/academic-sections.md")
s10 = skill_text.find('## § 10')
e10 = skill_text.find('## § 11')
sec10 = skill_text[s10:e10]
for ch in chapters:
    check(f"§ 10 含「{ch}」", ch in sec10)
    check(f"academic-sections.md 含「{ch}」", ch in asec)

# ---------- 5. references/*.md 交叉引用闭环 ----------
print("\n=== 5. SKILL.md / SYSTEM_PROMPT.md 中 references/*.md 引用是否真实存在 ===")
ref_pattern = re.compile(r'references/([a-z0-9_-]+\.(?:md|py))')
referenced = set()
for doc in ["SKILL.md", "SYSTEM_PROMPT.md", "README.md"]:
    for m in ref_pattern.finditer(read(doc)):
        referenced.add(m.group(1))
print(f"  被引用的 references 文件：{sorted(referenced)}")
for f in sorted(referenced):
    check(f"references/{f} 实际存在", os.path.exists(os.path.join(ROOT, "references", f)))

actual_refs = set(os.listdir(os.path.join(ROOT, "references")))
unused = actual_refs - referenced
if unused:
    for f in sorted(unused):
        check(f"references/{f} 未在 SKILL/SYSTEM_PROMPT/README 中被引用（孤儿文件）", False, warn=True)
else:
    check("所有 references/*.md 均被引用，无孤儿文件", True)

# ---------- 6. 触发词一致性 ----------
print("\n=== 6. 触发词在 SKILL.md / README.md 之间一致 ===")
skill_triggers_block = re.search(r'triggers:\n((?:  - .+\n)+)', skill_text)
if skill_triggers_block:
    skill_triggers = re.findall(r'  - (.+)', skill_triggers_block.group(1))
    print(f"  SKILL.md triggers ({len(skill_triggers)} 条): {skill_triggers[:3]}...")
    readme = read("README.md")
    core_triggers = ["降 AIGC 检测率", "中文论文降 AI 率"]
    for t in core_triggers:
        check(f"README 含核心触发词「{t}」", t in readme)
else:
    check("SKILL.md frontmatter 含 triggers", False)

# ---------- 7. README ↔ 实际行数一致 ----------
print("\n=== 7. README 中行数说明 vs 实际行数 ===")
readme = read("README.md")
file_line_pairs = [
    ("SKILL.md", 618),
    ("SYSTEM_PROMPT.md", 623),
    ("patterns.md", 655),
    ("academic-sections.md", 312),
    ("scoring.md", 302),
    ("detector-mapping.md", 178),
    ("examples.md", 437),
]
for fname, expected_n in file_line_pairs:
    path = "references/" + fname if fname not in ("SKILL.md", "SYSTEM_PROMPT.md") else fname
    actual_n = len(lines_of(path))
    check(f"{fname} 实际 {actual_n} 行 = 预期 {expected_n}", actual_n == expected_n)
    # README 提到的行数也应一致
    m = re.search(rf'{re.escape(fname)}[^\n]*?（(\d+)\s*行', readme)
    if m:
        readme_n = int(m.group(1))
        check(f"README 写 {fname} = {readme_n} 行（与实际 {actual_n} 一致）", readme_n == actual_n)

# ---------- 8. 数字承诺与实际一致 ----------
print("\n=== 8. 关键数字承诺一致性 ===")
# 22 类模式
p_count = len(re.findall(r'^###?\s*P\d{2}\b', read("references/patterns.md"), re.M))
check(f"patterns.md 实际 P## 条目数 = 22（实际 {p_count}）", p_count == 22, warn=(p_count != 22))
# 18 组案例
ex_count = len(re.findall(r'^##\s*案例\s*\d+|^###\s*案例\s*\d+|案例\s*\d+[：:]', read("references/examples.md"), re.M))
print(f"  examples.md 案例匹配数：{ex_count}（README 写 18 组）")
# 6 维评分（在 scoring.md 中找维度数）
scoring = read("references/scoring.md")
dims_found = sum(1 for d in ["具体性", "节奏性", "谨慎性", "隐衔接", "研究者语气", "抗检测性"] if d in scoring)
check(f"scoring.md 含全部 6 维评分维度（实际 {dims_found}/6）", dims_found == 6)

# ---------- 总结 ----------
print("\n" + "=" * 60)
print(f"总计：{results['pass']} 通过 / {results['fail']} 失败 / {results['warn']} 警告")
print("=" * 60)
sys.exit(0 if results['fail'] == 0 else 1)
