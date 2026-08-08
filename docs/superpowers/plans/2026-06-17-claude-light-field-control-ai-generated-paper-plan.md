# Light Field Control AI-Generated Paper Writing Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a Chinese, AI-generated academic paper draft of more than 8,000 Chinese characters on the research direction of light field control (`光场调控`) for downstream testing and review.

**Architecture:** This is a content-production task, not an app feature. Create a reproducible paper fixture in `outputs/test-fixtures/`, keep references verifiable, avoid fabricated experiments, and include a small metadata/report file so the draft can be reused as a stable test input for the AIGC reduction agent.

**Tech Stack:** Markdown, optional Pandoc/docx export if available, Python 3 standard library for word/character-count verification.

---

## 0. Hard Boundaries

This paper must be treated as an **AI-generated draft/test fixture**, not as a ready-to-submit academic manuscript.

Required constraints:

- Write in Chinese.
- Main text must contain at least **8,000 Chinese characters**, excluding the reference list.
- Research direction: **光场调控**.
- Paper type: **review + theoretical analysis + application outlook**.
- Do not invent experimental datasets, simulation results, measured values, institutions, funding, author affiliations, or unavailable instruments.
- Do not invent references, DOIs, journal names, volume numbers, page numbers, or publication years.
- If a reference cannot be verified from reliable memory or local/web search, do not include it in the formal reference list.
- Do not run the existing humanizer/降 AIGC 智能体 on this paper. The user asked for a **pure AI-generated** paper, so the paper should remain an original AI-generated draft.
- Do not claim that the draft is human-written.
- Do not add wording such as "保证通过检测", "规避检测", "无法识别为 AI" or similar claims.

Recommended positioning sentence for metadata, not the paper body:

```text
本文档为 AI 生成的中文学术论文测试稿，用于后续语言优化与智能体测试，不应未经人工核验直接用于投稿、课程提交或学位论文提交。
```

---

## 1. Deliverables

Create these files:

- `outputs/test-fixtures/light_field_control_ai_generated_v1.md`
  - The complete paper draft in Markdown.
- `outputs/test-fixtures/light_field_control_ai_generated_v1_report.json`
  - Character count, section list, reference count, generation notes, and verification status.
- Optional only if the local environment already supports it:
  - `outputs/test-fixtures/light_field_control_ai_generated_v1.docx`

Do not modify backend/frontend source code for this task.

---

## 2. Paper Specification

### 2.1 Title

Use this exact title unless there is a strong reason to improve it:

```markdown
# 光场调控的物理机制、关键技术及其在先进光学系统中的应用研究
```

### 2.2 Required Structure

The Markdown paper must follow this section order:

```markdown
# 光场调控的物理机制、关键技术及其在先进光学系统中的应用研究

## 摘要

## 关键词

## 1 引言

## 2 光场调控的物理基础

### 2.1 光场的多维自由度
### 2.2 波前、相位与衍射传播
### 2.3 偏振、轨道角动量与结构光
### 2.4 时空耦合与多尺度调控

## 3 光场调控的关键技术路径

### 3.1 空间光调制器与动态波前整形
### 3.2 衍射光学元件与计算全息
### 3.3 超表面与平面光学器件
### 3.4 自适应光学与反馈优化
### 3.5 时空光场调控与频域工程

## 4 光场调控系统的评价指标与设计逻辑

### 4.1 调控精度、效率与带宽
### 4.2 鲁棒性、可制造性与系统集成
### 4.3 计算设计与物理约束之间的平衡

## 5 光场调控的典型应用

### 5.1 高分辨率成像与显微系统
### 5.2 光通信与模式复用
### 5.3 光镊、微纳操控与生物光子学
### 5.4 量子光学与信息处理
### 5.5 激光加工、显示与新型传感

## 6 现有挑战与发展趋势

### 6.1 宽带、高效率与多自由度协同的矛盾
### 6.2 从单器件优化到系统级协同设计
### 6.3 数据驱动设计与可解释物理模型
### 6.4 面向实际应用的可靠性与标准化

## 7 结论

## 参考文献
```

### 2.3 Target Length by Section

Use this target distribution so the final body comfortably exceeds 8,000 Chinese characters:

| Section | Target Chinese characters |
| --- | ---: |
| 摘要 | 500-700 |
| 1 引言 | 900-1,200 |
| 2 光场调控的物理基础 | 1,600-2,000 |
| 3 光场调控的关键技术路径 | 2,000-2,500 |
| 4 评价指标与设计逻辑 | 1,000-1,300 |
| 5 典型应用 | 1,700-2,200 |
| 6 挑战与发展趋势 | 1,200-1,600 |
| 7 结论 | 500-800 |

Expected total before references: **9,000-12,000 Chinese characters**.

### 2.4 Style Requirements

Write in a formal Chinese academic style:

- Use coherent paragraphs instead of bullet-heavy prose.
- Use precise but readable technical language.
- Keep claims moderate: use "可能", "有助于", "在一定条件下", "可被视为" when discussing trends or outlook.
- Do not use exaggerated novelty claims such as "首次", "彻底解决", "革命性突破" unless citing a verified source.
- The paper should read like a clean AI-generated academic review draft, not like a humanized essay.
- Preserve formulas in Markdown/LaTeX syntax.

### 2.5 Formula Requirements

Include at least 6 numbered or clearly introduced formulas. Explain every formula in nearby text.

At minimum include:

```latex
E(\mathbf{r},t)=A(\mathbf{r},t)\exp[i\phi(\mathbf{r},t)]
```

```latex
\nabla^2 E + k^2 E = 0
```

```latex
U(x,y,z)=\mathcal{F}^{-1}\{ \mathcal{F}[U(x,y,0)]H(f_x,f_y,z) \}
```

```latex
\mathbf{E}_{out}=J(x,y)\mathbf{E}_{in}
```

```latex
E(r,\varphi,z)\propto A(r,z)\exp(i\ell\varphi)
```

```latex
\eta=\frac{P_{\mathrm{target}}}{P_{\mathrm{incident}}}
```

Optional additional formulas:

```latex
\Delta \Phi(x,y)=\frac{2\pi}{\lambda}(n_{\mathrm{eff}}-n_0)h(x,y)
```

```latex
\mathcal{L}=\alpha\mathcal{L}_{field}+\beta\mathcal{L}_{efficiency}+\gamma\mathcal{L}_{fabrication}
```

### 2.6 Tables and Figure Captions

Include exactly 2 Markdown tables:

1. A comparison table of light field control technologies:
   - 空间光调制器
   - 衍射光学元件
   - 超表面
   - 自适应光学
   - 时空调制器/频域调控

2. A table of application scenarios and core performance requirements:
   - 显微成像
   - 光通信
   - 光镊操控
   - 量子光学
   - 激光加工
   - 显示与传感

Include 3 figure captions as text only. Do not generate images.

Use this format:

```markdown
**图 1 光场多自由度调控示意图。** 该图可展示振幅、相位、偏振、空间模式与时间频谱之间的耦合关系。
```

---

## 3. Reference Strategy

### 3.1 Reference Rules

Use 12-20 references.

Acceptable sources:

- Classic optics books if remembered reliably.
- Peer-reviewed papers with verifiable title, author, journal, and year.
- Review articles in optics/photonics journals.

Do not include:

- Made-up Chinese journal articles.
- Made-up conference papers.
- References with uncertain title/year/journal.
- DOI strings unless verified.

If internet access is available, verify references before finalizing. If internet access is not available, use only references that are very well-known and omit DOI fields.

### 3.2 Safe Seed References

Claude may use the following real, widely known sources as a starting point, but should still verify formatting before finalizing:

```text
[1] Born M, Wolf E. Principles of Optics. Cambridge University Press.
[2] Goodman J W. Introduction to Fourier Optics. Roberts and Company Publishers.
[3] Gabor D. A new microscopic principle. Nature, 161(4098), 777-778, 1948. DOI: 10.1038/161777a0.
[4] Allen L, Beijersbergen M W, Spreeuw R J C, Woerdman J P. Orbital angular momentum of light and the transformation of Laguerre-Gaussian laser modes. Physical Review A, 45(11), 8185-8189, 1992. DOI: 10.1103/PhysRevA.45.8185.
[5] Yao A M, Padgett M J. Orbital angular momentum: origins, behavior and applications. Advances in Optics and Photonics, 3(2), 161-204, 2011. DOI: 10.1364/AOP.3.000161.
[6] Rubinsztein-Dunlop H, Forbes A, Berry M V, et al. Roadmap on structured light. Journal of Optics, 19(1), 013001, 2017. DOI: 10.1088/2040-8978/19/1/013001.
[7] Forbes A, de Oliveira M, Dennis M R. Structured light. Nature Photonics, 15, 253-262, 2021. DOI: 10.1038/s41566-021-00780-4.
[8] Yu N, Genevet P, Kats M A, et al. Light propagation with phase discontinuities: generalized laws of reflection and refraction. Science, 2011.
[9] Kildishev A V, Boltasseva A, Shalaev V M. Planar photonics with metasurfaces. Science, 339(6125), 1232009, 2013. DOI: 10.1126/science.1232009.
[10] Chen H T, Taylor A J, Yu N. A review of metasurfaces: physics and applications. Reports on Progress in Physics, 2016.
[11] Genevet P, Capasso F, Aieta F, Khorasaninejad M, Devlin R. Recent advances in planar optics: from plasmonic to dielectric metasurfaces. Optica, 4(1), 139-152, 2017. DOI: 10.1364/OPTICA.4.000139.
[12] Khorasaninejad M, Chen W T, Devlin R C, Oh J, Zhu A Y, Capasso F. Metalenses at visible wavelengths: diffraction-limited focusing and subwavelength resolution imaging. Science, 2016. DOI: 10.1126/science.aaf6644.
```

When writing the paper, cite sources in the body using `[1]`, `[2]` style.

---

## 4. Execution Tasks

### Task 1: Prepare Output Folder

**Files:**

- Create: `outputs/test-fixtures/light_field_control_ai_generated_v1.md`
- Create: `outputs/test-fixtures/light_field_control_ai_generated_v1_report.json`

- [ ] **Step 1: Confirm working directory**

Run:

```bash
pwd
```

Expected:

```text
/Users/qianfufu/Desktop/skills_distill
```

- [ ] **Step 2: Ensure output folder exists**

Run:

```bash
mkdir -p outputs/test-fixtures
```

Expected: command exits with status `0`.

### Task 2: Draft the Full Markdown Paper

**Files:**

- Modify: `outputs/test-fixtures/light_field_control_ai_generated_v1.md`

- [ ] **Step 1: Write the full paper**

Create `outputs/test-fixtures/light_field_control_ai_generated_v1.md` with:

- Exact title from section 2.1.
- Full structure from section 2.2.
- 8,000+ Chinese characters before references.
- 6+ formulas from section 2.5.
- Exactly 2 Markdown tables from section 2.6.
- 3 figure captions.
- 12-20 references.

Use this front matter at the top:

```markdown
---
document_type: ai_generated_academic_paper_fixture
language: zh-CN
topic: 光场调控
version: v1
generated_for: AIGC reduction agent testing
integrity_note: 本文档为 AI 生成的中文学术论文测试稿，用于后续语言优化与智能体测试，不应未经人工核验直接用于投稿、课程提交或学位论文提交。
---
```

Then write the paper body.

- [ ] **Step 2: Avoid unsupported claims**

Before saving the final draft, scan the paper and remove or revise any sentence that claims:

```text
本文实验发现
实验结果表明
本研究制备了
本文测量了
样品由某某实验室提供
获得某某基金资助
首次实现
彻底解决
保证
```

Allowed replacements:

```text
已有研究表明
从理论上看
在典型系统中
相关文献显示
这一方向仍需要进一步实验验证
```

### Task 3: Verify Length, Structure, Tables, and Formulas

**Files:**

- Read: `outputs/test-fixtures/light_field_control_ai_generated_v1.md`

- [ ] **Step 1: Run verification script**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import json
import re

path = Path("outputs/test-fixtures/light_field_control_ai_generated_v1.md")
text = path.read_text(encoding="utf-8")

before_refs = re.split(r"^## 参考文献\s*$", text, flags=re.M)[0]
chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", before_refs))
sections = re.findall(r"^##+ .+$", text, flags=re.M)
tables = len(re.findall(r"^\| .+ \|$", text, flags=re.M))
formula_markers = len(re.findall(r"\$\$|\\\[|\\begin\{equation\}|E\(|\\nabla|\\mathcal|\\eta=", text))
figures = len(re.findall(r"\*\*图\s*\d+", text))
references = len(re.findall(r"^\[\d+\]", text, flags=re.M))

required_sections = [
    "## 摘要",
    "## 关键词",
    "## 1 引言",
    "## 2 光场调控的物理基础",
    "## 3 光场调控的关键技术路径",
    "## 4 光场调控系统的评价指标与设计逻辑",
    "## 5 光场调控的典型应用",
    "## 6 现有挑战与发展趋势",
    "## 7 结论",
    "## 参考文献",
]
missing = [s for s in required_sections if s not in text]

print(json.dumps({
    "chinese_chars_before_references": chinese_chars,
    "section_count": len(sections),
    "markdown_table_line_count": tables,
    "formula_marker_count": formula_markers,
    "figure_caption_count": figures,
    "reference_count": references,
    "missing_sections": missing,
}, ensure_ascii=False, indent=2))

assert chinese_chars >= 8000, f"正文中文字符不足 8000：{chinese_chars}"
assert not missing, f"缺少章节：{missing}"
assert figures == 3, f"图注数量必须为 3，当前为 {figures}"
assert 12 <= references <= 20, f"参考文献数量应为 12-20，当前为 {references}"
assert formula_markers >= 6, f"公式数量/标记不足，当前为 {formula_markers}"
PY
```

Expected: JSON is printed and all assertions pass.

Note: `markdown_table_line_count` counts table lines, not table objects. Manually confirm there are exactly 2 Markdown tables.

- [ ] **Step 2: Fix any failed assertion**

If the script fails:

- If `chinese_chars_before_references < 8000`, expand sections 2, 3, 5, and 6 with substantive technical discussion.
- If `missing_sections` is not empty, add the exact missing headings.
- If `figure_caption_count` is not 3, adjust figure captions to exactly 3.
- If `reference_count` is outside 12-20, add or remove verified references.
- If `formula_marker_count < 6`, add missing formulas and explain each one.

Re-run the script until it passes.

### Task 4: Create Verification Report

**Files:**

- Create: `outputs/test-fixtures/light_field_control_ai_generated_v1_report.json`

- [ ] **Step 1: Generate report JSON**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import json
import re

paper_path = Path("outputs/test-fixtures/light_field_control_ai_generated_v1.md")
report_path = Path("outputs/test-fixtures/light_field_control_ai_generated_v1_report.json")
text = paper_path.read_text(encoding="utf-8")
before_refs = re.split(r"^## 参考文献\s*$", text, flags=re.M)[0]

report = {
    "file": str(paper_path),
    "document_type": "ai_generated_academic_paper_fixture",
    "language": "zh-CN",
    "topic": "光场调控",
    "version": "v1",
    "chinese_chars_before_references": len(re.findall(r"[\u4e00-\u9fff]", before_refs)),
    "headings": re.findall(r"^##+ .+$", text, flags=re.M),
    "figure_caption_count": len(re.findall(r"\*\*图\s*\d+", text)),
    "reference_count": len(re.findall(r"^\[\d+\]", text, flags=re.M)),
    "integrity_note": "AI-generated draft/test fixture; not for direct academic submission without human verification.",
    "humanizer_applied": False,
    "verification_status": "passed"
}

report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2))
PY
```

Expected:

- `verification_status` is `"passed"`.
- `humanizer_applied` is `false`.
- `chinese_chars_before_references` is at least `8000`.

### Task 5: Optional DOCX Export

**Files:**

- Optional create: `outputs/test-fixtures/light_field_control_ai_generated_v1.docx`

- [ ] **Step 1: Check whether Pandoc exists**

Run:

```bash
command -v pandoc
```

Expected:

- If a path is printed, continue to Step 2.
- If no path is printed, skip DOCX export and mention this in the final response.

- [ ] **Step 2: Export Markdown to DOCX**

Run:

```bash
pandoc outputs/test-fixtures/light_field_control_ai_generated_v1.md -o outputs/test-fixtures/light_field_control_ai_generated_v1.docx
```

Expected:

- Command exits with status `0`.
- `outputs/test-fixtures/light_field_control_ai_generated_v1.docx` exists.

### Task 6: Final Self-Review

**Files:**

- Read: `outputs/test-fixtures/light_field_control_ai_generated_v1.md`
- Read: `outputs/test-fixtures/light_field_control_ai_generated_v1_report.json`

- [ ] **Step 1: Review the paper against the hard boundaries**

Confirm all are true:

- The paper is in Chinese.
- The paper is about light field control.
- Main text contains at least 8,000 Chinese characters before references.
- The paper does not claim real experiments were performed by the author.
- The paper does not include fabricated funding, institution, author, or dataset claims.
- The paper does not contain "保证通过检测" or similar wording.
- The paper has 12-20 references.
- The report JSON says `"humanizer_applied": false`.

- [ ] **Step 2: Final response to user**

Report only:

- Created files.
- Chinese character count before references.
- Whether DOCX was exported or skipped.
- Any references that remain uncertain and need human verification.

Do not paste the full 8,000+ character paper into chat unless the user explicitly asks for it.

---

## 5. Suggested Claude Prompt

Copy and send this to Claude:

```text
请按照 `/Users/qianfufu/Desktop/skills_distill/docs/superpowers/plans/2026-06-17-claude-light-field-control-ai-generated-paper-plan.md` 执行。

目标：生成一篇中文、纯 AI 生成的“光场调控”方向学术论文测试稿，正文不少于 8000 个中文字符，输出到 `outputs/test-fixtures/light_field_control_ai_generated_v1.md`，并生成 `outputs/test-fixtures/light_field_control_ai_generated_v1_report.json`。如果本机有 pandoc，再额外导出 docx。

重要边界：这是 AI 生成测试稿，不要运行任何降 AIGC/humanizer 工具；不要编造实验数据、作者单位、基金项目或不存在的参考文献；不要写任何“保证通过检测/规避检测”的表述。完成后按文档里的 Python 脚本验收，并把字数、输出文件、docx 是否导出告诉我。
```
