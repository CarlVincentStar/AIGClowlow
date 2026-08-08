# 中文学术降 AIGC Skill 蒸馏版 — 设计稿大纲（M2）

> **配套文档**：`PRD-humanize-academic-zh-distilled.md`
> **当前阶段**：M2（架构对齐，不写正文）
> **输出物**：SKILL.md / SYSTEM_PROMPT.md / references/ 目录大纲 + 字数预算 + 加载策略 + 开放问题的推荐默认
> **下一步**：用户确认本大纲 → 进入 M3 写精简版正文

---

## 0. 命名与文件树

**包名（拟）**：`humanize-academic-zh`（去掉 distilled 后缀，便于触发；distilled 仅在 PRD 项目代号中保留）

**目录树**：

```
humanize-academic-zh/
├── SKILL.md                          ≤ 600 行（精简版骨架）
├── SYSTEM_PROMPT.md                  ≤ 600 行（多 LLM 可移植版）
├── README.md                         ≈ 200 行（安装、触发词、效果数据、引用源）
├── CHANGELOG.md                      ≈ 50 行
├── LICENSE                           MIT
└── references/
    ├── patterns.md                   22 类模式库完整版（≤ 800 行）
    ├── academic-sections.md          12 章节差异化策略表（≤ 400 行）
    ├── examples.md                   18 组改写前后案例（≤ 600 行）
    ├── scoring.md                    六维评分量表细则（≤ 300 行）
    ├── detector-mapping.md           5 个检测器敏感模式映射（≤ 200 行）
    ├── tier-wordlist.md              三 Tier 中文 AI 高频词表（≤ 250 行，可选启用）
    └── vip-redundancy.md             维普"冗余化"专项策略（≤ 200 行，默认关闭）
```

总字数预算：核心两文件 ≤ 1200 行，references/ 加起来 ≤ 2750 行，整包 ≈ 4150 行（与 `skills/humanizer-zh-academic-main` 全套 414+554+references 总量同量级，不臃肿）。

---

## 1. SKILL.md 章节大纲

### Frontmatter（YAML）

```yaml
---
name: humanize-academic-zh
version: 1.0.0
description: |
  面向中文学术论文的降 AIGC 检测率 Skill（蒸馏版）。基于 11 个开源中英降 AI 痕迹
  skill/prompt 的共识集，整合 22 类中文学术 AI 模式、五步闭环工作流、6 维加权评分、
  10 项硬约束 + 噪声预算、12 章节差异化策略、5 检测器映射、detect/rewrite 双模式、
  4 档语域适配。保留学术诚信优先原则。
triggers:
  - 降 AIGC 检测率
  - 降低 AIGC 率
  - 中文论文降 AI 率
  - 学术降 AI 味
  - 知网/万方/维普/Turnitin/GPTZero 检测
  - 论文人工化处理
  - 学术写作润色（AI 痕迹）
  - humanize academic chinese
allowed-tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - AskUserQuestion
---
```

字数预算：≈ 25 行。

### § 1 适用场景与边界声明（≤ 30 行）

短开场：学术诚信优先于检测率的红线声明（开头第一段）；适用 vs. 不适用四象限表；与 `skills/44-matsuikentaro1-humanizer_academic` 的协同关系（双语论文场景）。

### § 2 核心理念（≤ 40 行）

三个错误做法 + 一个正确路径（来自 48 + 12 蒸馏）：

- ❌ 同义词替换
- ❌ 句式倒装
- ❌ 全文交给另一个 AI
- ✅ 针对中文 AI 文本的五大结构性特征做定点破坏

五大结构性特征清单：四字套话密度 / 虚词与关联词冗余 / 主语回避与隐藏被动 / 句长方差低 / 结论绝对化。

### § 3 五步闭环工作流（SOP，≤ 80 行）

```
1. 定位扫描 → 2. 诊断分类 → 3. 差异化改写 → 4. 六维自评 → 5. 二次复查
```

每步给出：输入、动作、输出。Step 3 的"改写四原则"以编号列出（不展开例子，例子放 references/examples.md）。

### § 4 收到文本后的默认行为（≤ 25 行）

借自 `skills/humanizer-zh-academic-main`：除非用户明确说"直接改写"，否则先输出风险报告 → 等用户确认 → 再改写。文本 ≤ 300 字直接改。

### § 5 文体标定与语域档（≤ 35 行）

期刊论文 / 学位论文 / 研究报告 / 学术博客四档。表格形式列：第一人称容忍度、口语化容忍度、破折号密度、加粗容忍度。

### § 6 22 类模式骨架（≤ 130 行）

按五个层面分组：词汇层 5 类 + 句法层 4 类 + 篇章层 5 类 + 语气层 4 类 + 结构层 2 类 + 风格层 2 类（共 22）。每类一行触发词 + 一行修复策略 + 严重度标签。**完整识别规则和案例放 references/patterns.md，不在 SKILL.md 展开**。

每条结构：

```
### P0X · [模式名] [🔴/🟡/🟢]
触发词：……
修复策略：……
详见 references/patterns.md#P0X
```

### § 7 硬约束清单（≤ 30 行）

10 条硬约束以表格形式（命中即修复），来自 PRD 附录 E。

### § 8 噪声预算（≤ 20 行）

每千字保留 2-3 处轻微 AI 特征。首选保留 / 次选保留 / 不保留三档。

### § 9 六维评分卡（≤ 40 行）

简化版评分卡。完整评分标准放 references/scoring.md。

### § 10 分章节策略索引（≤ 30 行）

12 个章节简表：摘要 / 引言 / 文献综述 / 假设 / 数据 / 模型 / 基准 / 机制 / 异质性 / 稳健性 / 讨论 / 结论。每章一行核心红线，完整策略放 references/academic-sections.md。

### § 11 检测器适配（≤ 25 行）

5 个检测器（知网 / 万方 / 维普 / Turnitin / GPTZero）的敏感模式简表 + 用户显式指定时的权重调整规则。详细映射放 references/detector-mapping.md。维普启用 vip-redundancy.md 的额外说明放这里。

### § 12 detect / rewrite 双模式（≤ 30 行）

模式切换触发词、输出差异。

### § 13 输出格式（≤ 40 行）

rewrite 模式的四节固定结构（定位报告 / 改写正文 / 改动说明 / 二次复查）+ detect 模式的两节结构。

### § 14 执行流程（≤ 25 行）

把 § 3 SOP 转成可执行的 step-by-step 指令，作为 LLM 的 inner monologue 引导。

### § 15 禁止事项与重要声明（≤ 25 行）

收尾：再次强调学术诚信红线 + 不为"显得人类"造错别字 + 不使用生僻词 + 不篡改数据/引用 + 不无意义同义替换术语 + 不删除有语感支撑的助词。

**SKILL.md 总字数预算**：25 + 30 + 40 + 80 + 25 + 35 + 130 + 30 + 20 + 40 + 30 + 25 + 30 + 40 + 25 + 25 ≈ **600 行（含间距）**，刚好踩到 NFA2 的精简版上限。

---

## 2. SYSTEM_PROMPT.md 章节大纲

**核心差异**（与 SKILL.md 相比）：

| 项 | SKILL.md | SYSTEM_PROMPT.md |
|---|---|---|
| frontmatter | YAML（Agent Skills 1.0 规范） | 无（纯 Markdown） |
| 工具调用 | 引用 Read/Write/Edit/Grep | 无任何 tool 调用，所有扫描都用 LLM 自身能力 |
| references 引用 | 显式 "详见 references/patterns.md#P0X" | 改为"以下规则的详细案例请见附件 patterns.md" 或内联简版 |
| 模型专属语言 | 可使用（Claude Code 环境） | 禁用 Claude/GPT/Gemini 专属表述 |
| 触发方式 | trigger 关键词 | 用户粘贴 prompt 即生效 |

**章节顺序与 SKILL.md 完全平行**（§ 1-15 一一对应），只在以下章节做适配：

- 删除 § 5 中关于 "AskUserQuestion 工具"的描述，改为"在 [文体？] 占位符处询问用户"。
- § 6 模式骨架在 SYSTEM_PROMPT.md 里**内联触发词与一句修复策略**（不依赖 references/），因为多模型场景下 references/ 可能不被加载。
- § 11 中"维普冗余化开关"改为"如果用户输入 `[启用维普冗余化]` 则切换到附件 vip-redundancy.md 的策略"。
- 文末加一段 "**多 LLM 自检指令**"：列 5 条硬约束让模型在输出前自查，弥补不同模型行为差异。

**字数预算**：≈ 580 行（比 SKILL.md 略短，因为没有 frontmatter；但内联部分模式骨架反而多一些）。

---

## 3. references/ 文件清单

### 3.1 `patterns.md` — 22 类模式库完整版

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 800 |
| 加载触发 | 用户文本 > 1500 字时自动加载；< 1500 字按需 |
| 内容结构 | 22 类模式，每类 ≈ 30 行（识别规则正则/关键词 / 典型样本 / 修复策略表 / 多版本案例 / 严重度标签 / 来源溯） |
| 与 SKILL.md 关系 | SKILL.md § 6 只列骨架，patterns.md 是完整知识库 |

### 3.2 `academic-sections.md` — 12 章节差异化策略表

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 400 |
| 加载触发 | 用户给出章节标签或全文论文输入时自动加载 |
| 内容结构 | 12 章节 × 4 维度（AI 典型症状 / 改写红线 / 保留要素 / 骨架模板）+ 改写优先级排序表 |
| 来源 | 直接采用 `skills/48-copaper-ai-chinese-de-aigc/references/academic-sections.md` 的骨架 + 蒸馏后补充 |

### 3.3 `examples.md` — 18 组改写前后案例

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 600 |
| 加载触发 | 用户明确说"给我例子"或 LLM 自评时需要参考时 |
| 内容结构 | 12 章节各 1-2 组案例（共 18 组），每组：原文 / 改写后 / 命中模式编号 / 修复点逐条说明 |
| 来源 | 直接采用 `48-copaper` 的 12 组 + 从 `skills/humanizer-zh-academic-main` 增补 6 组 |

### 3.4 `scoring.md` — 六维评分量表细则

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 300 |
| 加载触发 | Step 4 自评阶段自动加载 |
| 内容结构 | 6 维度每维 × 4 档评分标准（1-3/4-6/7-8/9-10）+ 计算方法 + 评级表 + 快速自测模板 |
| 来源 | 融合 48:scoring.md 的 5 维 + skills/humanizer-zh-academic-main 的抗检测性维度 |

### 3.5 `detector-mapping.md` — 检测器敏感模式映射

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 200 |
| 加载触发 | 用户显式指定目标检测器时加载 |
| 内容结构 | 5 个检测器 × 22 类模式的敏感度矩阵（高/中/低）+ 各检测器的修复优先级排序 + 已知规避失效模式 |
| 来源 | 48 表 + voidborne 49 的 HC3 统计校准结果 |

### 3.6 `tier-wordlist.md` — 三 Tier 中文 AI 高频词表（可选）

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 250 |
| 加载触发 | 用户明确说"按词表替换"或 LLM 处理短文本（< 500 字）时 |
| 内容结构 | Tier 1（always replace，≈ 40 词）/ Tier 2（cluster flag，≈ 30 词）/ Tier 3（density flag，≈ 20 词），每词附替换建议 |
| 来源 | 47 三 Tier 词表中文化 + 11/12 的中文 AI 高频词 + 49 的 165 替换模式精选 |
| **风险标注** | 大表本身会诱导机械替换，PRD 6.3 差异 2 已警告。本文件**默认关闭加载**，仅在用户明确要求时启用 |

### 3.7 `vip-redundancy.md` — 维普"冗余化"专项策略（默认关闭）

| 字段 | 取值 |
|---|---|
| 行数预算 | ≤ 200 |
| 加载触发 | 用户显式输入"启用维普冗余化"或 detector=维普 且首轮检测未通过时 |
| 内容结构 | 5 条冗余化规则（动词短语扩展 / 加结构助词 / 括号整合 / 把字句 / 条件口语化）+ 禁用项（不过度口语化、不第一人称、不超字数）+ 与默认策略的切换边界 |
| 来源 | `skills/humanize-cn/维普降AI.md` + `skills/humanize-cn/降AI率.md` 蒸馏 |
| **重要** | 文件开头显式声明"这套策略与默认学术克制策略冲突，仅维普单一场景下首轮不达标后启用" |

---

## 4. 模块依赖与加载策略

```
SKILL.md / SYSTEM_PROMPT.md（默认加载）
    ├─→ patterns.md（用户文本 > 1500 字 / 检测到 ≥ 3 类高风险模式时）
    ├─→ academic-sections.md（带章节标签或全文论文输入时）
    ├─→ examples.md（用户要例子 / LLM 自评时）
    ├─→ scoring.md（Step 4 自评阶段）
    ├─→ detector-mapping.md（用户指定 detector 时）
    ├─→ tier-wordlist.md（默认不加载，用户明确要求时）
    └─→ vip-redundancy.md（默认不加载，detector=维普 且首轮不达标时）
```

加载策略原则：**短文本走精简版（仅 SKILL.md），长文本/复杂场景按需扩展**。这是为了控制每次推理的 context 占用，对应 NFA2 的可裁剪性要求。

---

## 5. 章节内部交叉引用矩阵

避免 SKILL.md 内部章节互相绕，下表是预期的引用关系（→ 表示"引用"）：

| 章节 | 引用关系 |
|---|---|
| § 3 SOP | → § 6 模式骨架 / § 7 硬约束 / § 9 评分卡 |
| § 6 模式骨架 | → references/patterns.md（外引）/ § 7 硬约束（部分模式同时是硬约束） |
| § 7 硬约束 | → § 6 P15/P16/P17（标注硬约束对应的模式编号） |
| § 9 评分卡 | → references/scoring.md（外引详细标准） |
| § 10 分章节策略 | → references/academic-sections.md（外引完整表） |
| § 11 检测器适配 | → § 6 模式骨架 / references/detector-mapping.md / references/vip-redundancy.md |
| § 13 输出格式 | → § 7 硬约束 / § 9 评分卡（输出第四节"二次复查"依赖这两个） |

**禁止反向引用**（如 § 6 引用 § 11），避免循环依赖。

---

## 6. 关键设计决策（针对 PRD 附录 G 五个开放问题的推荐默认）

下表把 5 个开放问题各给一个**推荐默认决策**，并标注是否影响 M2 大纲。用户若接受默认就勾选 ✅，否则给替代方案。

| # | 开放问题 | 推荐默认 | 理由 | 影响 M2 大纲？ |
|---|---|---|---|---|
| Q1 | 是否提供 Tier 词表？ | **提供，但默认关闭加载**（references/tier-wordlist.md，可选启用） | 词表能加速短文本处理，但默认全文加载会诱导机械替换。中间道路：留资源、不默认加载、用户明确要求时启用 | ✅ 已纳入大纲 § 3.6 |
| Q2 | 学科扩展是否纳入 v1.0？ | **不纳入 v1.0**，仅出经管/通用版；v1.1 扩展医学、工科 | v1.0 先验证骨架可用性，学科扩展是案例库的增量工作，更适合作为版本演进 | 否（不影响 v1.0 大纲） |
| Q3 | 与英文 skill 协同方式？ | **串行使用**（README 写明：双语论文先用本 skill 处理中文部分，再用 44-matsui 处理英文部分） | 母 skill 封装会增加跨语言上下文负担，串行模式更清晰；这是 11 个源中也是主流做法 | 否（在 README 写一段说明即可） |
| Q4 | v1.0 前是否补做真实检测器验证？ | **是，做小样本（3-5 篇）真实检测**，结果写入 README "效果" 章节 | 没有自测数据的 skill 难以让用户信任；3-5 篇是低成本可验证规模 | 否（在 M6 阶段执行，不影响 M2 大纲） |
| Q5 | 生成型请求边界？ | **拒绝并降级**：先回复"本 skill 不生成内容，仅改写已有文本"+ 给出建议（先让用户用 ChatGPT/Claude 写初稿）+ 提供"初稿写完后请粘贴回来"的引导 | 既保守又友好，不开学术不端的口子，但给用户一个明确的下一步 | ✅ 在 § 1 边界声明中加一段处理逻辑 |

---

## 7. 大纲风险与待澄清问题

**风险 R1 · SKILL.md 600 行真的够吗？**
22 类模式 × 6 行/类 = 132 行已占 § 6 全部预算。如果有模式触发词超过 5 个，骨架会撑爆。**缓解**：每条模式骨架严格控制在 6 行内（标题 1 + 触发词 1 + 修复策略 2 + 严重度 1 + 外引 1）。如果发现写不下，把 § 6 拆成"高严重度 10 类（详）+ 中低严重度 12 类（极简）"。

**风险 R2 · SYSTEM_PROMPT 内联模式骨架会不会和 SKILL.md 重复？**
是的，会有约 130 行的内容重复。**缓解**：把这部分提取成共享的 markdown fragment，两个文件各自 include（如果工具支持）；不支持就接受重复，version bump 时同步更新。

**风险 R3 · 维普冗余化与默认策略切换会不会让 LLM 混乱？**
明确边界：维普冗余化只能在"detector=维普 + 首轮 < 通过线"时启用，且必须用户显式开启。文件开头第一段警告"本策略与默认互斥"。

**待澄清 Q6**：references/ 中是否要加一份 `glossary.md` 收录所有模式编号、术语、缩写？还是放在 patterns.md 末尾？**推荐默认**：放 patterns.md 末尾，不单独建文件。

**待澄清 Q7**：是否在 v1.0 输出 `examples.md` 时同时配 PDF/HTML 排版版？**推荐默认**：v1.0 只出 markdown；HTML/PDF 留给 v1.x。

---

## 8. 大纲与 PRD 对应表

确保大纲没有遗漏 PRD 中的任何功能模块：

| PRD 功能模块 | 大纲落点 |
|---|---|
| F1 模式库 | SKILL § 6 骨架 + references/patterns.md |
| F2 五步工作流 | SKILL § 3 SOP |
| F3 硬约束 + 噪声预算 | SKILL § 7 + § 8 |
| F4 六维评分卡 | SKILL § 9 + references/scoring.md |
| F5 分章节策略 | SKILL § 10 + references/academic-sections.md |
| F6 检测器映射 | SKILL § 11 + references/detector-mapping.md |
| F7 detect/rewrite 双模式 | SKILL § 12 |
| F8 语域档 | SKILL § 5 |
| F9 维普冗余化开关 | SKILL § 11 + references/vip-redundancy.md |
| F10 输出格式标准化 | SKILL § 13 |

10/10 已对应，无遗漏。

---

## 9. 下一步（M3 写正文）的执行顺序

确认本大纲后，M3 阶段的写作顺序建议：

第一批（核心）：SKILL.md § 1-3 + § 6 + § 7（边界 + 理念 + SOP + 模式骨架 + 硬约束）——这五节是 skill 的最小可用集。

第二批（评估）：SKILL.md § 8-9 + references/scoring.md（噪声预算 + 评分卡）。

第三批（适配）：SKILL.md § 5 + § 10 + § 11 + references/academic-sections.md + references/detector-mapping.md（文体标定 + 分章节 + 检测器适配）。

第四批（输出）：SKILL.md § 4 + § 12 + § 13 + § 14（默认行为 + 双模式 + 输出格式 + 执行流程）。

第五批（收尾）：SKILL.md § 15 + README.md + CHANGELOG.md + LICENSE。

第六批（移植版）：SYSTEM_PROMPT.md（从 SKILL.md 改写）。

第七批（可选附件）：references/patterns.md（完整模式库）、examples.md（18 案例）、tier-wordlist.md、vip-redundancy.md。

每批写完小步验证，避免一次性写完发现架构问题返工。

---

## 10. 等待用户确认的清单

请确认以下每一项（接受默认请回复 "全部接受" 或勾出否决项）：

- [ ] 包名 `humanize-academic-zh`（去掉 distilled 后缀）
- [ ] SKILL.md 字数预算 600 行 + SYSTEM_PROMPT.md 580 行 + references/ 各文件预算
- [ ] 大纲 § 1-15 章节顺序和内容定位
- [ ] references/ 7 个文件清单（含 tier-wordlist.md 和 vip-redundancy.md 默认关闭加载）
- [ ] 第 6 节针对 PRD 附录 G 的 5 个推荐默认决策（Q1-Q5）
- [ ] 第 7 节的待澄清问题 Q6/Q7 推荐默认（glossary 合并到 patterns 末尾；v1.0 只出 markdown）
- [ ] 第 9 节的七批写作顺序

---

**大纲结束。**

> 学术诚信优先于检测率。
