# -*- coding: utf-8 -*-
"""humanize-academic-zh 整包完整性 + 交叉引用闭环自检。"""
import os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'humanize-academic-zh')

def read(path):
    with open(os.path.join(ROOT, path), encoding='utf-8', errors='replace') as f:
        return f.read()

def lines_of(path):
    return read(path).splitlines()

results = {"pass": 0, "fail": 0, "warn": 0}

def check(label, cond, warn=False):
    if cond:
        results["pass"] += 1
        print(f"  PASS  {label}")
    elif warn:
        results["warn"] += 1
        print(f"  WARN  {label}")
    else:
        results["fail"] += 1
        print(f"  FAIL  {label}")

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
    check(f"{p} exists", os.path.exists(os.path.join(ROOT, p)))

print("\n=== 2. SKILL.md sections ===")
skill_lines = lines_of("SKILL.md")
headings = [(i + 1, l.rstrip()) for i, l in enumerate(skill_lines) if l.startswith('## §')]
check(f"section count = 15 (got {len(headings)})", len(headings) == 15)
budget = {1:30, 2:40, 3:80, 4:30, 5:35, 6:130, 7:30, 8:55, 9:42,
          10:30, 11:32, 12:40, 13:65, 14:30, 15:32}
for i in range(len(headings)):
    n1, t1 = headings[i]
    snum = int(t1.split()[2])
    n2 = headings[i + 1][0] if i + 1 < len(headings) else len(skill_lines) + 1
    actual = n2 - n1
    b = budget.get(snum, 999)
    status = "ok" if actual <= b else "OVER"
    print(f"    section {snum}: {actual} lines / budget {b} [{status}]")
check(f"SKILL.md total lines <= 630 (got {len(skill_lines)})", len(skill_lines) <= 630)

print("\n=== 3. 5 detectors consistency ===")
skill_text = read("SKILL.md")
sp_text = read("SYSTEM_PROMPT.md")
dm_text = read("references/detector-mapping.md")
detectors = ['知网 AMLC', '万方', '维普通达', 'Turnitin 中文版', 'GPTZero 中文']
for name in detectors:
    check(f"SKILL contains {name}", name in skill_text)
    check(f"SYSTEM_PROMPT contains {name}", name in sp_text)
    check(f"detector-mapping contains {name}", name in dm_text)

print("\n=== 4. 12 chapters consistency ===")
chapters = ['摘要', '引言', '文献综述', '假设', '数据', '模型',
            '基准结果', '机制', '异质性', '稳健性', '讨论', '结论']
asec = read("references/academic-sections.md")
s10 = skill_text.find('## § 10')
e10 = skill_text.find('## § 11')
sec10 = skill_text[s10:e10]
for ch in chapters:
    check(f"§10 has '{ch}'", ch in sec10)
    check(f"academic-sections has '{ch}'", ch in asec)

print("\n=== 5. references/*.md cross-ref closure ===")
ref_pattern = re.compile(r'references/([a-z0-9_-]+\.(?:md|py))')
referenced = set()
for doc in ["SKILL.md", "SYSTEM_PROMPT.md", "README.md"]:
    for m in ref_pattern.finditer(read(doc)):
        referenced.add(m.group(1))
print(f"  referenced: {sorted(referenced)}")
for f in sorted(referenced):
    check(f"references/{f} exists", os.path.exists(os.path.join(ROOT, "references", f)))
actual_refs = set(os.listdir(os.path.join(ROOT, "references")))
unused = actual_refs - referenced
if unused:
    for f in sorted(unused):
        check(f"references/{f} is ORPHAN (not referenced)", False, warn=True)
else:
    check("no orphan references file", True)

print("\n=== 6. trigger consistency (SKILL frontmatter vs README) ===")
m = re.search(r'triggers:\n((?:  - .+\n)+)', skill_text)
if m:
    skill_triggers = re.findall(r'  - (.+)', m.group(1))
    print(f"  SKILL triggers ({len(skill_triggers)}): {skill_triggers[:3]}...")
    readme = read("README.md")
    for t in ["降 AIGC 检测率", "中文论文降 AI 率"]:
        check(f"README has core trigger '{t}'", t in readme)
else:
    check("SKILL has triggers", False)

print("\n=== 7. README line counts vs actual ===")
readme = read("README.md")
file_line_pairs = [
    ("SKILL.md", "SKILL.md", 618),
    ("SYSTEM_PROMPT.md", "SYSTEM_PROMPT.md", 620),
    ("patterns.md", "references/patterns.md", 655),
    ("academic-sections.md", "references/academic-sections.md", 312),
    ("scoring.md", "references/scoring.md", 298),
    ("detector-mapping.md", "references/detector-mapping.md", 178),
    ("examples.md", "references/examples.md", 437),
]
for fname, path, expected_n in file_line_pairs:
    actual_n = len(lines_of(path))
    diff = abs(actual_n - expected_n)
    check(f"{fname} actual {actual_n} ~ expected {expected_n} (diff {diff}, tol <=10)", diff <= 10)
    rm = re.search(rf'{re.escape(fname)}[^\n]*?（\s*(\d+)\s*行', readme)
    if rm:
        readme_n = int(rm.group(1))
        rdiff = abs(readme_n - actual_n)
        check(f"README writes {fname} = {readme_n}, actual {actual_n} (diff {rdiff}, tol <=10)", rdiff <= 10)

print("\n=== 8. key number promises ===")
p_count = len(re.findall(r'^###?\s*P\d{2}\b', read("references/patterns.md"), re.M))
check(f"patterns.md has 22 P## entries (got {p_count})", p_count == 22, warn=(p_count != 22))
scoring = read("references/scoring.md")
dims = ["具体性", "节奏性", "谨慎性", "隐衔接", "研究者语气", "抗检测性"]
dims_found = sum(1 for d in dims if d in scoring)
check(f"scoring.md has all 6 dimensions (got {dims_found}/6)", dims_found == 6)

# CHANGELOG version sanity
cl = read("CHANGELOG.md")
check("CHANGELOG mentions v1.0", "1.0" in cl)

print("\n" + "=" * 60)
print(f"TOTAL: {results['pass']} PASS / {results['fail']} FAIL / {results['warn']} WARN")
print("=" * 60)
sys.exit(0 if results['fail'] == 0 else 1)
