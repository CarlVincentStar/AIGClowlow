# 论文降 AIGC 率智能体 —— 执行方案 & PRD

> 版本：v1.0 ｜ 日期：2026-06-06
> 文档用途：本文件用于交付给 **Claude、Codex、DeepSeek** 三个 AI 编程助手协作开发。
> 阅读对象：产品负责人（非技术背景）+ 三个 AI 开发 Agent。
> 使用方法：负责人先通读「第 1~3 章」理解产品；开发时，把对应章节 + 第 8 章的「Agent 任务指令」复制给对应的 Agent 执行。

---

## 0. 一句话说明

做一个**网页应用**：用户上传论文（Word/PDF/文本），系统逐段把内容送到**第三方"降 AIGC 专用 API"**做"人性化改写"，再把改写后的内容拼回原文格式，让用户下载。支持**中文（知网/维普/万方语境）和英文（Turnitin/GPTZero 语境）**。

---

## 1. 产品概述

### 1.1 产品定位
一款面向学生、研究者、写作者的**论文语言润色 / 降重 / 降 AI 痕迹**网页工具。核心价值是：把一篇文档"一键"批量送进降 AIGC 改写服务，省去用户逐段复制粘贴的繁琐操作，并保留原文的排版结构。

### 1.2 解决的痛点
- 现有降 AIGC 服务大多只能在网页里一段段贴文本，长论文操作极其繁琐。
- 改写后排版（标题、图表位置、引用、公式）容易丢失。
- 没有"改写前后对比"和"风险段落提示"，用户不知道改了什么、改得好不好。

### 1.3 目标用户
- 高校学生（毕业论文、课程论文）。
- 科研人员、期刊投稿作者（尤其英语非母语作者做语言润色）。
- 内容创作者、编辑。

### 1.4 核心场景
1. 用户上传一篇 `.docx / .pdf / .txt` 论文。
2. 选择语言（中/英）与改写强度（轻度润色 / 标准 / 强力）。
3. 系统自动分段 → 调用降 AIGC API → 拼回。
4. 用户在"对比视图"里查看每段的原文 vs 改写，可逐段接受/拒绝/手动微调。
5. 导出为保留排版的 `.docx`。

### 1.5 合规与定位边界（重要，必须在产品中体现）
本产品定位为**写作辅助与语言润色工具**，不是"保证通过检测"的工具。开发与文案需遵守：
- 在界面显著位置加入**学术诚信提示**："本工具用于语言润色与表达优化，不保证规避任何检测系统；请遵守所在机构的学术规范，对最终内容负责。"
- 不承诺、不宣传"100% 通过 / 保证不被检测"等字样。
- 不存储用户论文原文超过必要时长（默认处理后即删，见 7.4 隐私）。
- 改写引擎应支持"标注 AI 改写痕迹"的可选模式，便于诚信使用场景（如非母语润色）。

> 给所有 Agent 的硬性约束：实现时不得加入任何宣称"保证通过/规避检测"的文案或逻辑；所有对外措辞统一为"语言润色 / 表达优化 / 改写"。

---

## 2. 功能需求（PRD 主体）

下表为功能清单。优先级：P0=必须，P1=重要，P2=可后置。

| 编号 | 功能 | 说明 | 优先级 |
|------|------|------|--------|
| F-01 | 文档上传 | 支持 `.docx / .pdf / .txt`，单文件 ≤ 20MB | P0 |
| F-02 | 文档解析 | 提取正文文本，保留段落、标题层级；记录图片/表格/公式位置占位 | P0 |
| F-03 | 智能分段 | 按段落切分，过长段落再按句切分，控制每次请求字数 | P0 |
| F-04 | 改写引擎调用 | 逐段调用第三方降 AIGC API，支持并发与失败重试 | P0 |
| F-05 | 语言/强度选择 | 中文 / 英文；轻度 / 标准 / 强力三档 | P0 |
| F-06 | 文档重组 | 把改写结果按原顺序、原结构拼回 | P0 |
| F-07 | 对比视图 | 左原文右改写，逐段对照；支持接受/拒绝/手动编辑 | P1 |
| F-08 | 导出 | 导出保留排版的 `.docx`，可选 `.txt` | P0 |
| F-09 | 任务进度 | 长文档异步处理，显示进度条（已处理 X/Y 段） | P1 |
| F-10 | 保护区设置 | 用户可标记"不改写"的内容（如引用、专有名词、代码块） | P1 |
| F-11 | 历史记录 | 列出近期任务，可重新下载（保留期可配置） | P2 |
| F-12 | 检测复检（可选） | 若第三方提供检测接口，改写后回测并显示分数变化 | P2 |
| F-13 | 学术诚信提示 | 首次使用弹窗 + 结果页常驻提示 | P0 |
| F-14 | 用户账号（可选） | 登录、用量统计、计费（MVP 可先不做） | P2 |

### 2.1 关键用户流程（文字版）
```
上传文档
  → 选择语言 + 改写强度 + 保护区
  → 点击"开始改写"
  → 后端解析文档、分段
  → 逐段调用降 AIGC API（并发 + 重试 + 进度回传）
  → 拼回文档
  → 展示对比视图（逐段接受/拒绝/编辑）
  → 导出 .docx
  → 处理完成后按隐私策略删除原始文件
```

### 2.2 改写强度定义（交给 DeepSeek 细化）
- **轻度（润色）**：仅改善流畅度与用词，几乎不动句子结构，适合英文母语润色。
- **标准**：句式重组、同义替换、语序调整，保持原意。
- **强力**：更大幅度改写句子结构与表达方式，原意不变，适合 AI 痕迹明显的初稿。

> 三档的差异最终由"传给降 AIGC API 的参数 / prompt"决定，详见 4.4 与第 8 章 DeepSeek 任务。

---

## 3. 非功能需求

| 维度 | 要求 |
|------|------|
| 性能 | 1 万字文档端到端 ≤ 3 分钟（取决于第三方 API 速度，需并发处理） |
| 并发 | 单任务内分段并发上限可配置（默认 5），避免触发第三方限流 |
| 可靠性 | 单段失败不影响整体；失败段标红并支持重试 |
| 可维护 | 第三方 API 用"适配器"封装，换供应商只改一个文件 |
| 安全 | API Key 存后端环境变量，绝不出现在前端代码 |
| 隐私 | 默认处理完即删原文与中间结果；保留期可配置 |
| 可观测 | 后端记录每段请求的耗时、状态、错误，便于排查 |
| 国际化 | 界面文案中英文可切换（MVP 可只做中文） |

---

## 4. 技术架构

### 4.1 总体架构（前后端分离）
```
┌─────────────┐     HTTP/JSON      ┌──────────────────┐     HTTP      ┌────────────────────┐
│   前端 Web   │ ───────────────▶  │   后端 API 服务    │ ──────────▶  │ 第三方 降AIGC API    │
│ (浏览器)     │ ◀───────────────  │  (FastAPI)        │ ◀──────────  │ (改写 / 可选检测)    │
└─────────────┘                    └──────────────────┘              └────────────────────┘
                                          │
                                          ▼
                                   ┌──────────────┐
                                   │ 任务队列/存储  │ (文档解析、分段、进度、临时文件)
                                   └──────────────┘
```

### 4.2 推荐技术栈（Agent 必须遵守，便于协作）
为降低三个 Agent 协作的沟通成本，统一技术栈：

**前端**
- React + TypeScript + Vite
- UI：Tailwind CSS + 简单组件库（如 shadcn/ui，可选）
- 状态管理：React 内置 hooks（MVP 不引入 Redux）
- 对比视图 diff：`diff-match-patch` 或 `jsdiff`

**后端**
- Python 3.11 + FastAPI
- 文档解析：`python-docx`（Word）、`pdfplumber`/`PyMuPDF`（PDF）
- 文档生成：`python-docx`
- HTTP 客户端：`httpx`（支持 async 并发）
- 异步任务：MVP 用 FastAPI `BackgroundTasks` + 内存任务表即可；规模化再上 Celery + Redis
- 重试：`tenacity`

**运行 / 部署**
- 本地开发：`docker-compose`（前端、后端各一个容器）
- 配置：`.env` 文件管理 API Key 与参数
- 文档需说明非技术用户如何"双击启动 / 一键运行"（见第 8 章 Codex 任务 D-08）

> 若 DeepSeek 在改写算法上倾向用 Python 实现独立的改写微服务，也允许；但对外仍统一通过后端 FastAPI 暴露接口，前端只跟 FastAPI 打交道。

### 4.3 数据模型（核心对象）
后端内部统一用以下结构（JSON），三方接口都围绕它：

```jsonc
// Document：解析后的文档
{
  "doc_id": "uuid",
  "filename": "thesis.docx",
  "language": "zh",            // "zh" | "en"
  "segments": [               // 有序段落数组
    {
      "seg_id": 0,
      "type": "heading|paragraph|table_cell|caption",
      "level": 1,             // 标题层级，正文为 null
      "text": "原始文本",
      "protected": false,     // 是否保护区（不改写）
      "rewritten": null,      // 改写后文本，未处理为 null
      "status": "pending|done|failed|skipped",
      "error": null
    }
  ],
  "placeholders": [           // 图片/表格/公式占位，导出时还原
    { "after_seg_id": 3, "kind": "image|table|equation", "ref": "media/img1.png" }
  ]
}
```

### 4.4 与第三方"降 AIGC API"的对接（适配器层）
**关键设计：用一个"适配器接口"把第三方 API 包起来**，这样换供应商时只改适配器，不动其它代码。

后端定义统一适配器接口（伪代码）：
```python
class RewriteProvider:
    async def rewrite(self, text: str, language: str, strength: str,
                      options: dict) -> RewriteResult:
        """把一段文本送去改写，返回改写结果。"""
        ...

    async def detect(self, text: str, language: str) -> DetectResult | None:
        """（可选）检测 AIGC 概率，没有则返回 None。"""
        ...
```

`RewriteResult` 结构：
```jsonc
{
  "rewritten_text": "改写后的文本",
  "raw": { },          // 第三方原始返回，留存备查
  "tokens_used": 123,  // 若有
  "provider": "xxx"
}
```

**适配器需要从环境变量读取的配置（写进 `.env.example`）：**
```
REWRITE_PROVIDER=        # 供应商标识，如 "providerA"
REWRITE_API_BASE_URL=    # 第三方 API 地址
REWRITE_API_KEY=         # 密钥（后端专用，禁止下发前端）
REWRITE_TIMEOUT=60       # 单段超时秒数
REWRITE_CONCURRENCY=5    # 并发上限
REWRITE_MAX_CHARS=1500   # 单段最大字数，超出则再切分
```

> ⚠️ 由于第三方 API 的真实字段（请求参数名、返回结构、鉴权方式、限流规则）目前未知，**适配器必须把"映射逻辑"集中在一个文件**（如 `providers/provider_a.py`）。在第 8 章给 Codex 的任务中，已要求其预留 `TODO: 按供应商文档填写字段映射`，待你拿到 API 文档后再补。

### 4.5 后端对外接口（前端调用的契约）
前端只认这几个接口，三方按此对接：

```
POST /api/upload
  body: multipart 文件
  resp: { doc_id, filename, language_guess, segment_count }

POST /api/rewrite
  body: { doc_id, language, strength, protected_seg_ids: [..] }
  resp: { task_id }                    // 异步任务

GET  /api/tasks/{task_id}
  resp: { status, processed, total, segments_preview: [...] }  // 轮询进度

GET  /api/result/{doc_id}
  resp: Document 对象（含原文+改写，供对比视图）

POST /api/segments/{doc_id}/{seg_id}
  body: { rewritten: "用户手动编辑后的文本", accepted: true }

POST /api/export
  body: { doc_id, format: "docx" }
  resp: 文件下载（保留排版）
```

---

## 5. 系统工作流（端到端时序）
```
1. 前端 POST /api/upload 上传文件
2. 后端解析文档 → 生成 Document（segments + placeholders）→ 返回 doc_id
3. 前端选语言/强度/保护区 → POST /api/rewrite → 拿到 task_id
4. 后端后台任务：
     for 每个非保护段（并发≤N，带重试）:
        调用 RewriteProvider.rewrite()
        写回 segment.rewritten / status
5. 前端轮询 GET /api/tasks/{task_id} 显示进度
6. 完成后 GET /api/result/{doc_id} 渲染对比视图
7. 用户逐段接受/编辑 → POST /api/segments/...
8. POST /api/export → 后端用 python-docx 按 segments + placeholders 重建 docx → 下载
9. 按隐私策略清理临时文件
```

---

## 6. 验收标准（每条都要可测试）

**功能验收**
- [ ] 上传 `.docx`，能正确解析出全部段落与标题层级，段数与肉眼数一致（误差 0）。
- [ ] 上传含图片/表格的 `.docx`，导出后图片/表格位置不丢、不错位。
- [ ] 1 万字中文文档可端到端跑通并导出，全程无未捕获异常。
- [ ] 单段调用第三方 API 失败时，该段标红、其余段正常完成，可单独重试。
- [ ] 保护区内容在结果中与原文逐字一致（未被改写）。
- [ ] 对比视图能逐段显示原文与改写，diff 高亮正确。
- [ ] 导出 docx 能被 Word/WPS 正常打开，无格式损坏。
- [ ] 中文与英文文档分别用对应语言参数调用，未串用。
- [ ] 学术诚信提示在首次使用与结果页均出现。

**非功能验收**
- [ ] API Key 不出现在任何前端产物（构建后 grep 不到）。
- [ ] 换一个假的供应商配置，仅改 `providers/` 一个文件 + `.env` 即可切换。
- [ ] 处理完成后，临时原文文件按配置被删除（可在日志或文件系统验证）。

**测试方案**
- 后端：`pytest` 覆盖文档解析、分段、拼回、适配器（用 mock 第三方 API）。
- 前端：关键组件（上传、对比视图、导出）做基本交互测试。
- 端到端：用 2~3 篇样例论文（中/英、含图表）跑通全流程脚本。

---

## 7. 风险、约束与隐私

### 7.1 主要风险
| 风险 | 影响 | 缓解 |
|------|------|------|
| 第三方 API 字段未知 | 适配器无法一次写对 | 适配器隔离 + 预留 TODO，拿到文档后只改一处 |
| 第三方限流/超时 | 大文档失败 | 并发上限可配 + 指数退避重试 + 单段失败隔离 |
| PDF 解析格式丢失 | 排版还原难 | MVP 优先支持 docx；PDF 先做"纯文本提取+导出 docx" |
| 公式/参考文献被改坏 | 学术错误 | 默认把公式、参考文献、代码块设为保护区 |
| 改写质量不稳定 | 用户不满意 | 对比视图 + 逐段接受/编辑兜底 |

### 7.2 范围约束（MVP 不做）
- 不做用户账号/计费（F-14 后置）。
- 不做多人协作。
- PDF 仅做文本级处理，不保证 1:1 还原复杂排版。

### 7.3 合规约束（重申）
见 1.5。所有 Agent 不得实现或撰写"保证通过检测"类逻辑/文案。

### 7.4 隐私策略
- 原始文件与中间结果默认在任务完成后删除（保留期 `RETENTION_HOURS`，默认 0=立即删）。
- 不把用户文本用于任何训练或二次用途。
- 隐私说明需在界面可见。

---

## 8. 三 Agent 分工与执行计划

### 8.1 分工总览
| Agent | 角色 | 负责模块 |
|-------|------|----------|
| **Claude** | 架构师 + 前端 + 集成 + 文档 | 整体架构落地、前端全部、接口契约维护、对比视图、最终联调、给非技术用户的运行说明 |
| **Codex** | 后端工程 | FastAPI 服务、文档解析/分段/重组、第三方 API 适配器框架、异步任务、测试、Docker |
| **DeepSeek** | 改写算法 + 中文处理 | 改写强度策略、传给第三方 API 的参数/prompt 设计、中文学术语境优化、保护区识别规则、改写质量评估 |

> 协作纪律：**接口契约（4.5、4.4、4.3）是三方共同遵守的"合同"**，任何一方要改接口，必须先更新本文档相应章节并通知另外两方。

### 8.2 里程碑（建议顺序）
- **M1 地基（Codex 主导）**：项目骨架、数据模型、docx 解析与重组、`/upload` 接口、适配器框架（mock 实现）。
- **M2 改写打通（DeepSeek + Codex）**：适配器接入真实第三方 API，改写强度参数定稿，`/rewrite` + 异步任务跑通。
- **M3 前端（Claude）**：上传页、进度页、对比视图、导出，串起全部接口。
- **M4 联调与验收（Claude 主导，三方配合）**：端到端测试、按第 6 章逐条验收、运行说明文档。

### 8.3 给每个 Agent 的任务指令（可直接复制粘贴）

> 使用方法：把下面对应一段，连同"本文档第 1~7 章"一起发给该 Agent。

---

#### 【给 Codex 的任务】
```
你负责后端。技术栈：Python 3.11 + FastAPI。请严格遵守附带 PRD 的第 4.3 数据模型、
第 4.4 适配器设计、第 4.5 接口契约。任务：

D-01 搭建 FastAPI 项目骨架，目录清晰（routers / services / providers / models / tests）。
D-02 实现 Document 数据模型（见 4.3）。
D-03 文档解析：用 python-docx 解析 .docx，提取段落与标题层级，记录图片/表格占位（placeholders）。
       PDF 先用 PyMuPDF 做纯文本提取（MVP 不要求还原排版）。
D-04 智能分段：按段落切，超过 REWRITE_MAX_CHARS 的段落再按句切分。
D-05 适配器框架：定义 RewriteProvider 接口（rewrite/detect），先写一个 MockProvider
       （把文本原样返回并加标记，便于联调）。再建 providers/provider_a.py，
       字段映射处留 "TODO: 按供应商文档填写"，鉴权/请求/响应解析集中在此文件。
D-06 实现接口：/api/upload、/api/rewrite（异步，用 BackgroundTasks）、
       /api/tasks/{task_id}、/api/result/{doc_id}、/api/segments/...、/api/export。
       并发用 httpx.AsyncClient，并发上限读 REWRITE_CONCURRENCY，重试用 tenacity（指数退避）。
       单段失败要隔离，不影响其它段。
D-07 文档重组与导出：按 segments + placeholders 用 python-docx 重建 .docx，保证图表位置。
D-08 配置与运行：提供 .env.example（含 4.4 列出的全部变量）、docker-compose、
       以及给非技术用户的"如何启动"说明（一步步、能复制命令）。
D-09 测试：pytest 覆盖解析、分段、重组、适配器（mock 第三方）。

硬性约束：API Key 只从环境变量读，禁止下发前端；不得实现任何"保证通过检测"逻辑或文案。
交付：可运行的后端 + .env.example + 测试 + 启动说明。接口必须与 4.5 完全一致。
```

---

#### 【给 DeepSeek 的任务】
```
你负责"改写引擎"的策略与质量。任务：

R-01 改写强度策略：把 PRD 2.2 的"轻度/标准/强力"三档，转化为传给第三方降AIGC API 的
       具体参数或 prompt（中、英文各一套）。输出一份"参数/prompt 配置表"，供 Codex 在
       providers/provider_a.py 中调用（以配置/常量形式提供，便于调参）。
R-02 中文学术语境优化：针对知网/维普/万方语境，给出中文改写应注意的点
       （避免口语化、保持学术用词、不破坏专业术语），落成可用的 prompt 与规则。
R-03 英文优化：针对英语非母语润色场景（Turnitin/GPTZero 语境），给出英文改写策略与 prompt。
R-04 保护区识别规则：给出"哪些内容默认不改写"的判定规则（参考文献、公式、代码块、
       专有名词、直接引用），输出可被后端调用的判定函数或规则清单（Python 优先）。
R-05 质量评估：设计一个简单的改写质量自检（原意保持度/可读性），可用规则或一次额外
       的模型调用实现，输出"是否需要重试"的信号。
R-06 （如第三方提供检测接口）设计"改写→检测→必要时再改写"的循环策略与停止条件。

约束：所有策略以"语言润色/表达优化"为定位，不得撰写或承诺"保证规避检测"。
交付：参数/prompt 配置（中/英、三档）、保护区规则代码、质量自检逻辑、循环策略说明。
与 Codex 的衔接点：你的产出要能直接被 RewriteProvider.rewrite() 调用（见 PRD 4.4）。
```

---

#### 【给 Claude 的任务】
```
你负责前端 + 架构维护 + 最终联调。技术栈：React + TypeScript + Vite + Tailwind。
严格按 PRD 4.5 的接口契约调用后端。任务：

C-01 维护接口契约：作为三方"合同"的守护者，若 Codex/DeepSeek 需改接口，更新 PRD 对应章节。
C-02 上传页：拖拽/选择文件，选语言（中/英）、改写强度（三档）、保护区设置；调用 /api/upload。
C-03 处理页：调用 /api/rewrite，轮询 /api/tasks/{task_id}，显示进度条（已处理 X/Y 段）。
C-04 对比视图：左原文右改写，逐段对照，diff 高亮（用 jsdiff/diff-match-patch）；
       每段支持"接受/拒绝/手动编辑"，编辑后 POST /api/segments/...。
C-05 导出：调用 /api/export 下载 .docx。
C-06 学术诚信提示：首次使用弹窗 + 结果页常驻提示（文案见 PRD 1.5）。
C-07 最终联调：与 Codex 后端串通全流程，按 PRD 第 6 章逐条验收，记录结果。
C-08 给非技术用户的总说明：一份"如何使用本产品"的图文/步骤文档。

约束：API Key 绝不出现在前端；对外文案统一为"语言润色/表达优化"，不得出现"保证通过检测"。
交付：可运行前端 + 联调通过的验收清单 + 用户使用说明。
```

---

### 8.4 协作交接清单（避免互相卡住）
- Codex 先交付 **MockProvider + 接口契约可调用**，Claude 即可并行开发前端（不必等真实 API）。
- DeepSeek 的 **参数/prompt 配置** 一旦定稿，Codex 才能把 MockProvider 换成真实 provider_a。
- 真实第三方 API 文档到手后，**只需 Codex 改 `providers/provider_a.py` + `.env`**，其余不动。
- 任何接口变更 → 先改本 PRD（4.3/4.4/4.5）→ 再通知另外两方。

---

## 9. 你（产品负责人）需要准备/决定的事项
1. **选定第三方降 AIGC API 供应商**，拿到它的「API 文档、密钥、计费规则、限流说明」——这是 M2 的前置条件。
2. 决定 **保留期策略**（处理后是否保留文件、保留多久）。
3. 决定 MVP 是否需要 **PDF 排版还原**（建议先不做，只做文本级）。
4. 决定是否要 **英文界面**（建议 MVP 先中文）。
5. 后续若要上线对外，需补充 **服务条款、隐私政策、学术诚信声明** 的正式文案。

---

## 附录 A：目录结构建议（供三方对齐）
```
project/
├── backend/                 # Codex
│   ├── app/
│   │   ├── main.py
│   │   ├── routers/         # upload, rewrite, tasks, result, export
│   │   ├── services/        # parse, segment, rebuild, task_runner
│   │   ├── providers/       # base.py, mock.py, provider_a.py(适配器)
│   │   ├── models/          # Document, Segment, ...
│   │   └── config.py        # 读 .env
│   ├── tests/               # pytest
│   ├── .env.example
│   └── requirements.txt
├── frontend/                # Claude
│   ├── src/
│   │   ├── pages/           # Upload, Processing, Compare
│   │   ├── components/      # FileDropzone, DiffView, ProgressBar
│   │   └── api/             # 封装对后端 4.5 接口的调用
│   └── package.json
├── strategy/                # DeepSeek
│   ├── prompts_zh.md / prompts_en.md   # 三档参数/prompt
│   ├── protected_rules.py              # 保护区规则
│   └── quality_check.py                # 质量自检
├── docker-compose.yml
└── README.md                # 给非技术用户的启动与使用说明
```

## 附录 B：术语表
- **AIGC**：AI Generated Content，AI 生成内容。
- **降 AIGC 率**：降低文本被 AI 检测工具判定为"AI 生成"的比例。本产品定位为语言润色/表达优化。
- **适配器（Adapter）**：把第三方 API 的差异封装在一个文件里的设计，便于更换供应商。
- **段（Segment）**：文档被切分后的最小处理单元（通常是一个段落或一句话）。
- **保护区**：用户指定不被改写的内容（如参考文献、公式、代码）。
```
