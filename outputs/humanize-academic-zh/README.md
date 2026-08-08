# humanize-academic-zh

> 中文学术论文降 AIGC 检测率的 Skill 蒸馏版 · 蒸馏自 11 份开源中英 humanizer
>
> Reduce AIGC detection rate for Chinese academic writing · distilled from 11 open-source humanizer skills/prompts

[中文](#中文) · [English](#english) · [致谢](#致谢与引用源)

---

## 中文

### 简介

`humanize-academic-zh` 是一个面向**中文学术实证论文**的降 AIGC 检测率工具，蒸馏自 11 份开源中英降 AI 痕迹的 skill 与 prompt。

**核心理念**：AIGC 检测器识别的不是"内容"，而是"写作模式"的统计规律。本工具通过针对中文 AI 文本的 22 类结构性模式做定点修复，让论文回归真实研究者的语言分布。

**与同类工具的差异**：
- 中文学术专用（区别于英文学术 humanizer 和中文通用 humanizer）
- 双交付形态（Agent Skill + 通用 System Prompt）
- 涵盖五大检测器适配（知网 / 万方 / 维普 / Turnitin / GPTZero）
- 以"句长突发性 + 句法真实重构"为核心降检测杠杆，并坚持绝不捏造数据/引用

### 安装与使用

**方式一 · Claude Code / Cursor / Codex / Gemini CLI 等支持 Agent Skills 的工具**：

```bash
# 全局安装
git clone <repo-url> ~/.claude/skills/humanize-academic-zh

# 或项目级安装
git clone <repo-url> .claude/skills/humanize-academic-zh
```

触发词：
- "降 AIGC 检测率" / "降低 AIGC 率"
- "中文论文降 AI 率" / "中文学术降 AI 味"
- "知网 / 万方 / 维普 / Turnitin / GPTZero 检测"
- "论文人工化处理" / "学术写作润色 AI 痕迹"

**方式二 · 任意 LLM（GPT / Claude / Gemini / DeepSeek / Kimi / 通义 / 文心 / GLM）**：

把 `SYSTEM_PROMPT.md` 整体粘贴到模型的 system prompt 字段，然后在 user message 中粘贴待改写的论文文本即可。可选地把 `references/` 下的附件也一并提供给模型，能获得更完整的规则集。

### 文件结构

```
humanize-academic-zh/
├── SKILL.md                          ← Agent Skill 入口（618 行）
├── SYSTEM_PROMPT.md                  ← 多 LLM 移植版（623 行，含 § 16 自检节）
├── README.md                         ← 本文件
├── CHANGELOG.md                      ← 版本历史
├── LICENSE                           ← MIT
└── references/
    ├── patterns.md                   ← 22 类模式完整版（655 行）
    ├── academic-sections.md          ← 12 章节差异化策略（312 行）
    ├── scoring.md                    ← 六维评分量表（302 行，可选）
    ├── detector-mapping.md           ← 5 检测器映射 + 知网专项（178 行）
    ├── examples.md                   ← 19 组改写前后案例（437 行）
    ├── tier-wordlist.md              ← 三 Tier 中文 AI 高频词表（185 行，默认关）
    ├── vip-redundancy.md             ← 维普"冗余化"专项（186 行，默认关）
    ├── statistical-signals.md        ← HC3 校准统计信号 + 突发性构造手法（103 行）
    └── metrics.py                    ← 抗检测量化自检脚本（段内/整体句长CV、跨段trigram 等）
```

### 量化自检 metrics.py

改写后跑一遍，客观核验"检测器真正看的东西"有没有被改动到（不联网、不调真实检测器）：

```bash
python3 references/metrics.py 改写后.md            # 单文件打分
python3 references/metrics.py --compare 原文.md 改写后.md   # 前后对比
```

关键阈值（知网场景需全部达标）：**段内句长 CV ≥ 0.55（最强信号，最优先）**、整体句长 CV ≥ 0.55、短句(<10字) ≥ 5%、短句(≤15字) ≥ 20%、长句(≥45字) ≥ 15%、中句(16-44字) ≤ 55%、段长 CV ≥ 0.45、跨段 trigram 重复 < 0.12、模板句式/千字 < 0.5。**词汇套话清零但这些统计指标不达标 = 仍会被知网高判**——这是"降AI率效果不明显"的最常见原因。信号详解见 `references/statistical-signals.md`。

### 核心能力

- **22 类中文学术 AI 模式** — 词汇 5 / 句法 4 / 篇章 5 / 语气 4 / 结构 2 / 风格 2，含 10 条硬约束
- **五步闭环工作流** — 定位扫描 → 诊断分类 → 差异化改写 → 四项自检 → 二次复查
- **四项定性自检** — 节奏 / 不捏造 / 硬约束 / 学术质感（详细六维量表见 `references/scoring.md`，可选）
- **抗检测核心杠杆** — 句长突发性 + 句法真实重构（最强降检测信号），辅以 10 条硬约束
- **绝不捏造原则** — 不替作者编造数字/文献/年份，缺失信息标【作者补】交还作者
- **12 章节差异化策略** — 覆盖摘要 / 引言 / 文综 / 假设 / 数据 / 模型 / 基准 / 机制 / 异质性 / 稳健性 / 讨论 / 结论
- **5 检测器映射** — 知网 / 万方 / 维普 / Turnitin / GPTZero
- **detect / rewrite 双模式** — detect 只标不改，rewrite 完整改写
- **4 档语域适配** — 期刊论文 / 学位论文 / 研究报告 / 学术博客

### 效果数据

> ⚠️ **声明**：以下数据**未经本 Skill 原生检测器测试**，是基于源资料的实验外推。v1.0 后将补做 3-5 篇小样本真实检测器验证。

| 加权总分（六维） | 知网/万方/维普预期 AIGC 率 |
|---|---|
| 65-75 | < 15% |
| 55-65 | 15%-25% |
| 45-55 | 25%-40% |
| < 45 | > 40% |

源资料的实验记录：
- `skills/humanizer-zh-academic-main`：50% → 11%（学术论文）
- `skills/49-voidborne-d-humanize-chinese`：工作汇报 96 → 13，学术 hero 100 → 35

### 适用范围

| 适用 ✅ | 不适用 ❌ |
|---|---|
| 研究者自写但被 AIGC 检测误判 | 完全 AI 生成、希望零改动通过检测 |
| AI 辅助起草 + 人工修改的混合稿 | 学术不端（代写 / 抄袭掩盖） |
| 中文期刊投稿、学位论文、研究报告、基金申请书 | 英文论文（应使用英文专用 humanizer） |
| 中文摘要、中英双语论文的中文部分 | 营销文案 / 新闻稿 / 小说 / 社交媒体 |

### 重要声明

**学术诚信优先于检测率。** 本工具是修复工具，不是洗白工具。任何改写都不应触及研究结论、数据真实性、引用准确性。如果一篇论文的 AIGC 检测率高得不合理，正确的反应是先看是不是某些段落确实写得太机械（本工具能帮上忙），或者考虑论文论证质量本身是否需要打磨（这超出本工具范围）。

---

## English

### Overview

`humanize-academic-zh` is a toolkit for reducing AIGC detection rates in Chinese academic papers, distilled from 11 open-source humanizer skills and prompts in both Chinese and English.

**Core insight**: AIGC detectors recognize statistical patterns in writing, not content. This tool targets 22 structural patterns specific to Chinese AI-generated academic text and provides a five-step closed-loop workflow with a six-dimension scoring rubric.

**What makes this different**:
- Specifically for Chinese academic papers (not English humanizers, not Chinese generic humanizers)
- Dual delivery: Agent Skill + portable System Prompt for any LLM
- Mappings for 5 detectors (CNKI, Wanfang, VIP, Turnitin Chinese, GPTZero Chinese)
- Includes novel "anti-detection" scoring dimension + noise budget (prevents over-homogenization which itself triggers detection)

### Installation

**Option A · Agent-Skills-compatible tools** (Claude Code, Cursor, Codex, Gemini CLI):

```bash
git clone <repo-url> ~/.claude/skills/humanize-academic-zh
```

**Option B · Any LLM** (GPT, Claude, Gemini, DeepSeek, Kimi, Qwen, ERNIE, GLM):

Paste `SYSTEM_PROMPT.md` as the system prompt. Paste the paper text as the user message. Optionally provide `references/*.md` as attachments for the full ruleset.

### Key Capabilities

- 22 patterns of Chinese academic AI writing across 6 layers
- Five-step workflow: locate → diagnose → rewrite → score → audit
- Six-dimension weighted scoring (max 75)
- 12 chapter-specific strategies for empirical papers
- 5 detector-specific priority mappings
- detect / rewrite dual mode
- 4 register profiles (journal / thesis / report / academic blog)

### Important Notice

**Academic integrity trumps detection rate.** This is a repair tool, not a laundering tool. Never use it to whitewash completely AI-generated papers or to assist any form of academic misconduct.

---

## 致谢与引用源

本工具蒸馏自以下开源中英降 AIGC skill 与 prompt，特此致谢。下表 12 条编号对应 PRD 附录 A 完整清单，其中 **#8 / #9 / #10 来自同一私有目录 `skills/humanize-cn/`**，按来源单位计为 1 项，合并后共 **11 项独立来源**：

| 编号 | 项目 | 语言 | 主要贡献 |
|---|---|---|---|
| 1 | [matsuikentaro1/humanizer_academic](https://github.com/matsuikentaro1/humanizer_academic) | EN | 25 类英文学术模式、em dash 严格处理、双层 hedge 细分 |
| 2 | [stephenturner/skill-deslop](https://github.com/stephenturner/skill-deslop) | EN | references/ 多文件组织 + 5 维评分命名 |
| 3 | [hardikpandya/stop-slop](https://github.com/hardikpandya/stop-slop) | EN | 8 核心规则 + 5 维评分 |
| 4 | [conorbronsdon/avoid-ai-writing](https://github.com/conorbronsdon/avoid-ai-writing) | EN | 三 Tier 词表、严重度 P0/P1/P2、上下文 profile、detect / rewrite 双模式 |
| 5 | [CoPaper.AI · Stanford REAP / ai-chinese-de-aigc](https://github.com/brycewang-stanford/Awesome-Agent-Skills-for-Empirical-Research) | CN | 中文 AI 五大结构性特征、17 类模式、五步闭环、分章节策略、检测器映射 |
| 6 | [voidborne/d-humanize-chinese](https://github.com/voidborne) | CN | HC3 数据集统计校准、scene-aware LR、165 替换 + CiLin |
| 7 | [blader/humanizer 中文翻译版（Humanizer-zh）](https://github.com/blader/humanizer) | CN | 24 类通用模式 + 5 维评分 |
| 8 | skills/humanize-cn/降AI率.md | CN（私有） | 五条改写策略（词汇降维、句法冗余化、逻辑松散化等） |
| 9 | skills/humanize-cn/维普降AI.md | CN（私有） | 维普专项冗余化策略 |
| 10 | skills/humanize-cn/降ai.md | CN（私有） | Humanizer Pro 高困惑度 + 高突发性 |
| 11 | [skills/humanizer-academic-zh-main](https://github.com/yuluoxianjun/humanizer-academic-zh) | CN | 25 类 AI 模式、独立 SYSTEM_PROMPT、术语稳定性 |
| 12 | [skills/humanizer-zh-academic-main](https://github.com/redbaronyyyyy-eng/humanizer-zh-academic) | CN | 16 模式 + 7 硬约束 + SOP + 6 维评分（含抗检测性）+ 噪声预算 + 文体标定 |

> 注：项目编号与 PRD 附录 A 一致。每条蒸馏后的模式 / 规则 / 评分维度都在 `references/patterns.md` 和 `references/scoring.md` 末尾标注了源溯。

### 与 Wikipedia "Signs of AI writing" 项目的关系

部分英文源（44 / 7）基于 Wikipedia 的 [Signs of AI writing](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing) 页面（CC-BY-SA 4.0），由 WikiProject AI Cleanup 维护。本工具的部分模式（特别是 P02 / P03 / P21 / P22）继承了该项目的观察成果。

---

## 许可证

[MIT](LICENSE) · 详见 `LICENSE` 文件中的完整许可证文本与致谢声明。

---

## 配套文档

- [设计需求文档（PRD）](../PRD-humanize-academic-zh-distilled.md)
- [设计稿大纲（M2）](../DESIGN-OUTLINE-v0.1.md)
- [CHANGELOG](CHANGELOG.md)

---

> **学术诚信优先于检测率。** 本工具的目标是让人工写作和 AI 辅助混合写作回归真实研究者的语言分布，不适用于完全 AI 生成的内容，更不适用于学术不端场景。
