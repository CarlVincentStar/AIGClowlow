# 论文语言润色 / 表达优化工具后端

这是 PRD 中 Codex 负责的 FastAPI 后端 MVP。它支持上传 `.docx / .pdf / .txt`，解析为段落模型，使用 MockProvider 批量改写，查看任务进度，编辑段落结果，并导出 `.docx / .txt`。

本工具定位为写作辅助与语言润色，不保证规避任何检测系统。请遵守所在机构的学术规范，并对最终内容负责。

## v1.8 真实模式验收（2026-08-09）

当前发布判断：**工作流可用于本机 Mock 演示和导出复核，但 v1.8 发布仍为 blocked；`effect-claim gate: blocked`**。
本轮前端以 `VITE_USE_MOCK=false` 连接真实 FastAPI，后端仍明确配置为 `mock`，因此验证的是 HTTP、存储、人工决策、导出与删除链路，不是第三方模型质量，也不是外部检测器效果。

- 后端：`434 passed, 5 warnings in 7.44s`；5 条均为 PyMuPDF/SWIG 依赖弃用警告。验收命令显式使用 `-c backend/pytest.ini`；若从仓库根目录遗漏该配置，pytest-asyncio 还会提示 loop-scope 未配置，不能把那种运行当作本轮记录。
- 前端：7 个测试文件、10 个测试通过；typecheck/build 通过；`npm audit --include=dev --audit-level=moderate` 为 0 漏洞。
- 提供的中文 DOCX 在 1280×720 完成上传、诊断、Mock 改写、92 接受/1 拒绝、DOCX/TXT/ZIP 导出和删除；390×844 完成上传、诊断、改写、结果布局、未决状态导出和删除，但没有重复逐段决策。导出结构保持，Mock 对表格单元格加入重复套话，内容质量不通过。
- 外部证据覆盖仅 `1/10` 授权样本、`0/3` 外部检测器、`0/5` 盲审，禁止声称降低任何外部检测率。
- 真实 provider、英文/PDF 改写质量、渐进披露与原生 radio 语义仍需下一轮收口。

完整结果、可复现命令与阻断项见 [v1.8 release readout](outputs/evaluation/v1.8-release-readout.md)；导出复核见 [real-mode export review](outputs/evaluation/v1.8-real-mode/export-review.md)。

## 一键启动

推荐用根目录脚本 `start.sh`，无需 Docker，自动完成：创建后端虚拟环境并装依赖、生成缺失的 `.env`、同时拉起后端 FastAPI（:8000）与前端 Vite（:5173），按一次 `Ctrl-C` 同时停止前后端。

```bash
cd /path/to/skills_distill
./start.sh              # 前端接真实后端（VITE_USE_MOCK=false）
./start.sh --mock       # 前端仅用内置 Mock（仍会启动后端备用）
./start.sh --no-front   # 只启动后端
./start.sh --help       # 查看用法
```

启动后：

- 前端页面：[http://127.0.0.1:5173](http://127.0.0.1:5173)
- 后端接口文档：[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

> 首次运行会自动建 `backend/.venv` 并安装依赖、`npm install`，耗时取决于网络；之后再次运行会跳过已就绪的步骤。
> 脚本优先使用 `python3.11`，找不到时回退到 `python3`。

### 备选：Docker 启动后端

无 `python3`/`node` 环境时，可只用 Docker 起后端：

```bash
cd /path/to/skills_distill
cp backend/.env.example backend/.env
docker compose up --build backend
# 接口文档：http://localhost:8000/docs
```

## 本地开发启动

```bash
cd /path/to/skills_distill
python3.11 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cd backend
.venv/bin/uvicorn app.main:app --reload
```

## 测试

```bash
cd /path/to/skills_distill/backend
.venv/bin/python -m pytest
```

### 修改代码后的端口验收

`./start.sh` 启动的后端默认不是 `--reload` 热更新模式。修改后端代码后，必须停止旧的 `:8000` / `:5173` 进程并重新启动，再做真实端口验收。验收前可检查 `http://localhost:8000/openapi.json` 是否包含当前版本新增字段，例如 `quality_report`。

```bash
cd /path/to/skills_distill
for pid in $(lsof -tiTCP:8000 -sTCP:LISTEN); do kill "$pid"; done
for pid in $(lsof -tiTCP:5173 -sTCP:LISTEN); do kill "$pid"; done
./start.sh
# 另开一个终端确认 schema 已更新：
curl -sS http://localhost:8000/openapi.json \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("quality_report" in str(d))'
# 期望输出 True
```

### 质量烟测

`backend/tools/rewrite_smoke.py` 上传一段示例学术文本、跑 standard 改写，并打印每段的原文 / 改写 / `quality_report`，用于快速肉眼复核真实改写质量。默认安全模式会在当前后端不是 `mock` 时临时切到 `mock`，完成烟测后恢复原 provider/base_url/model/quality_check 设置；不会读取或打印 API Key，也不会在未设置 `V0_5_RUN_REAL_PROVIDER=1` 时调用真实 provider。脚本使用 `trust_env=False` 发起请求，避免本机代理环境影响 localhost 烟测。

`backend/tools/rewrite_smoke.py` 会先请求运行中后端的 `/openapi.json`，确认 `Segment.quality_report` 已出现在真实 HTTP schema 中；如果当前端口仍是旧进程，脚本会在上传前失败，避免用旧服务覆盖 smoke fixture。此外，写入 `outputs/test-fixtures/v0.5-rewrite-smoke-latest.json` 前会校验每段结果都带有非空 `quality_report`，否则同样直接失败。

```bash
cd /path/to/skills_distill/backend
# mock（安全默认）
.venv/bin/python tools/rewrite_smoke.py
# 真实 provider（仅在你愿意消耗 API 调用时）
V0_5_RUN_REAL_PROVIDER=1 .venv/bin/python tools/rewrite_smoke.py
```

结果同时写入 `outputs/test-fixtures/v0.5-rewrite-smoke-latest.json`，便于追溯对比。

### 端到端 HTTP 主流程烟测

`backend/tools/http_smoke.py` 跑完整主流程：上传（含表格的 docx）→ 改写 → 轮询任务终态 →
结果 / summary / evaluation → 导出 txt/docx/复核包 zip → 删除，并打印逐步 PASS/FAIL 与一行
`SMOKE PASS`。它顺带校验 P2-4（txt 导出包含表格单元格）与 active task guard（重复改写返回 200 或 409，
绝不 5xx）。脚本不写任何仓库 fixture、不读取/打印 API Key；当前后端非 mock 时默认临时切到 mock 跑完再恢复
（设 `HTTP_SMOKE_RUN_REAL=1` 可跳过切换，自担真实调用成本）。

```bash
cd /path/to/skills_distill
./start.sh --no-front --no-open          # 一个终端启动后端
backend/.venv/bin/python backend/tools/http_smoke.py   # 另一个终端跑烟测
```

## 接口

- `GET /api/settings` / `POST /api/settings`：查看与保存本地运行时 API 设置（Key 不回显）
- `POST /api/settings/test`：测试当前/填写的 provider 连接（Mock 直接可用；provider_a 校验 Base URL/Key 并发起一次轻量请求）
- `POST /api/upload`：上传 `.docx / .pdf / .txt`
- `POST /api/rewrite`：开始异步改写任务（可选 `preset` 场景预设、`protected_terms` 术语保护）
- `GET /api/documents/{doc_id}/diagnostics`：运行前文档诊断（段落/保护区/章节/风险标签/建议强度）
- `GET /api/tasks/{task_id}`：查看任务进度
- `GET /api/result/{doc_id}`：查看原文与改写结果
- `GET /api/result/{doc_id}/summary`：文档级质量摘要（已接受/已拒绝/需复核/失败/平均变化率）
- `GET /api/result/{doc_id}/evaluation`：本地评估闭环（文档/段落/句子级 AI 痕迹风险与自然度信号、风险未下降段）
- `GET /api/history`：内存级最近任务（仅文件名/语言/段数/状态/时间，无原文、无密钥）
- `GET /api/usage`：内存级用量估算（文档数、任务数、provider/候选调用次数、字符与估算字数）
- `DELETE /api/documents/{doc_id}`：删除本次文档与关联任务
- `POST /api/segments/{doc_id}/{seg_id}`：保存用户手动编辑结果
- `POST /api/segments/{doc_id}/bulk`：批量接受 / 拒绝所选段落（保护段不被改动）
- `POST /api/segments/{doc_id}/retry-batch`：批量重试所选段落
- `POST /api/export`：导出 `.docx` 或 `.txt`
- `POST /api/export-package`：导出 `.zip` 复核包（docx + txt + quality_report.md + decisions.json）

## 前端启动

### 演示模式（内置 Mock，无需后端）

```bash
cd frontend
npm install
printf "VITE_USE_MOCK=true\n" > .env
npm run dev
```

Mock 模式用浏览器内置示例论文片段跑通「上传→改写→对比→导出」，便于独立演示。

### 接入真实后端

```bash
cd frontend
npm install
printf "VITE_USE_MOCK=false\nVITE_API_TARGET=http://127.0.0.1:8000\n" > .env
npm run dev      # 开发态经 vite 代理把 /api 转发到 FastAPI
# 生产构建：
npm run typecheck && npm run build
```

> 仓库内 `frontend/dist/` 可能为旧构建，交付后请在本机重跑 `npm run build` 刷新。

## 接入真实第三方 API（OpenAI 兼容）

默认 `REWRITE_PROVIDER=mock`，用于前端联调。`ProviderA` 已实现标准的 OpenAI 兼容
`/chat/completions` 调用，可直接对接 OpenAI、DeepSeek、Moonshot、vLLM、Ollama 的 OpenAI 兼容层等。

两种配置方式（任选其一，运行时设置优先）：

1. 上传页「API 设置」面板（推荐，免改文件）：切到「第三方 API」，填写 Base URL、API Key、
   模型名，点「测试连接」校验后「保存设置」。这些设置只存在于后端内存。
2. 写入 `backend/.env`：
   - `REWRITE_PROVIDER=provider_a`
   - `REWRITE_API_BASE_URL=https://api.deepseek.com/v1`（OpenAI 兼容根地址，无需带 `/chat/completions`）
   - `REWRITE_API_KEY=...`
   - `REWRITE_MODEL=deepseek-chat`（或 `gpt-4o-mini` 等）

请求会把策略 System Prompt 作为 `system` 消息、段落原文作为 `user` 消息发送，采样参数
（`temperature`/`top_p`）按强度映射注入。其它服务、接口和前端调用不需要改。

**API Key 不回显**：Key 只在后端内存/环境变量中持有，`GET/POST /api/settings` 只返回
`rewrite_api_key_configured` 布尔值；Key 仅出现在出站请求的 `Authorization` 头里，不进入
请求体、`raw` 回显、任务日志或前端产物。

> Mock 模式只是演示：它做的是确定性的示例替换（让对比视图有可见 diff），**不代表真实改写质量**，
> 也不调用任何外部服务。真实润色质量以接入第三方 API 后为准。

### 「策略已应用」证据

每次改写后，任务（`GET /api/tasks/{task_id}`）与文档结果（`GET /api/result/{doc_id}`）的 `meta.rewrite`
会记录本次使用的 `provider`、`strength`、`strategy_strength`、`prompt_profile` 与 `system_prompt_source`
（指向 `outputs/strategy/prompts_*.md` 的具体章节）。对比页会以低调灰字展示当前模式与所用策略 profile。

## 策略与质量门控

- 改写强度对外为 `light/standard/strong`，后端经 `app/services/strategy.py` 映射到策略命名
  `mild/standard/aggressive`，并据此选择采样参数与 prompt profile。
- 解析阶段调用 DeepSeek 保护区分类器（`outputs/strategy/protected_rules.py`）自动标记参考文献、
  公式、代码等保护段，保护段不改写、不切分。
- 可选质量门控：设 `REWRITE_QUALITY_CHECK=true` 后，每段改写完调用质量检查
  （`outputs/strategy/quality_check.py`）：命中红线 → 该段失败；可修复问题 → tenacity 重试；
  通过 → 保存。默认关闭，因其对短文/话题漂移判别较弱，建议接入真实供应商后按样本调阈值再开启。

### v0.4 每段质量报告

每个已处理段落会返回 `quality_report`，用于说明该段是否发生有效改写、变化率、质量分、尝试次数和需人工复核的问题。即使 `REWRITE_QUALITY_CHECK=false`，后端仍会执行轻量本地审计，拦截空结果、与原文完全一致、变化率过低和 legacy Mock 标记残留。开启 `REWRITE_QUALITY_CHECK=true` 后，会额外合并 `outputs/strategy/quality_check.py` 的检查结果。

当某段被判为需重写时，后端会把质量反馈作为 `quality_retry_hint` 传给 provider 自动重试（最多 3 次）；ProviderA 将其追加到 user message，API Key 仍只出现在 Authorization header。重试仍无效则该段标记失败。前端结果页对每段显示低调质量 badge，并对需复核段落保留单段重试入口。

该能力用于辅助写作者复核改写质量，不承诺任何检测系统结果。

## v1.3 工作台增强

在不改变「上传 → 改写 → 对比 → 导出」主流程的前提下，新增以下用户可见能力（计划见 `docs/superpowers/plans/2026-06-15-claude-v1.3-feature-expansion-plan.md`）：

- **运行前诊断**：上传解析后即可查看段落数、自动保护段、可改写段、章节识别、风险标签与建议强度，便于在改写前规划范围与强度。
- **场景预设**：科研论文、学位论文、文献综述/人文社科、通用学术报告。预设只调整改写语域提示，不承诺任何检测结果。
- **术语保护**：可填写专业术语 / 缩写 / 变量名（去重、最多 50 个、单条 ≤80 字）。这些术语作为只读控制信息随策略下发，并在本地质量审计中检查；若术语在原文出现但改写后丢失会触发重试。术语不会写入复核包之外的日志。
- **批量复核**：对比页支持按状态筛选（全部/需复核/失败/未处理/已接受/已拒绝），逐段勾选后批量接受、批量拒绝、批量重试；保护/skipped 段不可选、不被改动。
- **文档级质量摘要 + 复核包**：对比页展示文档级摘要；可导出 `.zip` 复核包，含最终 docx、txt、`quality_report.md` 与 `decisions.json`。复核包不包含 API Key、请求头或 provider raw payload。

API Key 仅在后端设置中使用，不写入前端、日志、导出包或 provider raw 展示。

## v1.7 评估闭环与风格控制

在 v1.6 稳定工作流之上，补齐主流 AI humanizer / 降 AIGC 产品常见的「评估闭环、风格控制、风险定向重试、轻量历史与用量」能力，并与现有 FastAPI + React 架构整合（计划见 `docs/superpowers/plans/2026-06-25-claude-v1.7-market-gap-feature-integration-plan.md`）。

- **本地评估闭环**：`GET /api/result/{doc_id}/evaluation` 返回文档级、段落级、句子级的 AI 痕迹风险与自然度信号，对比原文与改写后表达，并标出「风险未下降段」。对比页新增评估面板，展示整体风险变化、风险未下降段数、句子级风险原因。**本地评估是基于 `humanizer_signals` 的启发式写作辅助，不是第三方检测系统结果，不保证任何检测系统通过。**
- **表达风格控制**：上传页新增「表达风格」——风格 profile（自然学术 / 精炼学术 / 导师修改 / 期刊润色 / 自定义）+ 改写密度（克制 / 均衡 / 较强）+ 可选自定义风格样例。自定义样例会发送到本地后端用于蒸馏「句长 / 正式程度」指纹注入 System Prompt；**raw style_sample 不写入 run meta、历史、用量、导出复核包、任务日志或前端调试输出，也不会原文发送给第三方模型**。后端只记录 `style_sample_configured` 布尔值。
- **风险定向重试**：对比页评估面板提供「一键重试风险未下降段」，对评估判定为需重试且可改写的段落复用现有 `retry-batch`；保护段 / 失败段不会进入候选。
- **最近任务与用量**：`GET /api/history`、`GET /api/usage` 为内存级（无数据库、无账号、无计费）。历史仅含文件名、语言、段数、状态与时间戳；用量仅含文档数、任务数、provider/候选调用次数与字符/估算字数。**两者均不含原文、API Key、请求体或 Authorization 头。**

Mock 模式与真实后端共享同一套 TypeScript 契约：前端内置 Mock 同样返回确定性的评估 / 历史 / 用量，并按改写密度产生可见差异，便于无后端演示。

## v1.8 可信 MVP（当前发布线）

当前 `main` 的产品口径是 **v1.8 可信 MVP**，不是「已验证能降低检测率」的发布。细节与证据见 `outputs/evaluation/v1.8-release-readout.md` 与 `frontend/ACCEPTANCE.md`。

- Mock 只演示上传 / 改写 / 对比 / 导出流程，不展示伪造的「质量通过 92」「风险 0」。
- 数字、年份、引文、作者名、保护术语、否定词和比较方向是硬门禁，与 `REWRITE_QUALITY_CHECK` 是否开启无关。
- 本地启发式评估必须带 `evidence_level=local_heuristic`，只叫表达模式提示，不叫检测率。
- 外部效果宣传门保持 **blocked**：授权样本 1/10、外部检测器 0/3、盲审 0/5。在补齐合法证据并独立审阅前，README、界面和发布说明不得承诺任何检测结果。
- 本轮真实 HTTP 工作流可用；改写正文仍是 Mock，编校质量未验收。不要把 Mock 输出当真实润色效果。

v1.9 受控 Agent 运行时在 `codex/v19-agent-harness`。该分支已提供 `/api/agent/runs` REST/SSE 和前端任务驾驶舱；默认 `AGENT_RUNTIME_ENABLED=false`，未开启时仍走原来的上传 → 改写 → 对比路径。确定性/Mock 证据只证明编排可恢复，不证明改写质量，也不构成任何外部检测效果。烟测按 checkpoint 的 `allowed_resolutions` 决议（例如 `integrity_failure` 走 `end_run_for_manual_review`），不写死 `enter_manual_review`。

```bash
# 启用 agent 运行时后，可用确定性烟测（需另开后端；钉死 mock，避免误烧真实 provider）
REWRITE_PROVIDER=mock AGENT_RUNTIME_ENABLED=true AGENT_PLANNER=deterministic \
  backend/.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
backend/.venv/bin/python backend/tools/agent_runtime_smoke.py \
  --base-url http://127.0.0.1:8000 \
  --fixture outputs/test-fixtures/light_field_control_ai_generated_v1.docx \
  --output outputs/evaluation/v1.9-agent-runtime-smoke.json
```

## 数据保留与清理

`RETENTION_HOURS`（默认 `1`）控制内存中原文、源 DOCX 字节与任务的保留时长。超期的终态任务及其
文档会在多个时机被清理，不再只依赖下一次上传：`/api/upload`、`/api/history`、`/api/usage`，以及
后台周期清理循环（`CLEANUP_INTERVAL_SECONDS`，默认 300 秒）——因此即使服务器空闲，过期的敏感数据
也会被回收。设 `0` 表示终态后即符合删除条件（适合生产，导出须尽快完成）；演示默认 `1` 小时以保证
用户在对比/导出前数据仍在。进行中（queued/processing）的任务永远不会被清理。

用户也可以在结果页点击"删除本次数据"，或使用"导出并删除"。这会调用
`DELETE /api/documents/{doc_id}`，立即删除当前文档与所有关联任务记录，不必等待机会性清理。

## 已知限制

### 外部证据发布门

当前不能声称本工具降低任何外部检测率。Mock 仅演示流程，本地启发式仅辅助表达复核，均不能替代外部检测器。本轮实测覆盖为 1/10 个授权样本、0/3 个外部检测器、0/5 份盲审，故发布门为 **`blocked`**。真实样本与外部证据的严格填写合同、离线报告命令和缺失原因见 [outputs/evaluation/README.md](outputs/evaluation/README.md)；本轮可填写表与阻断报告见 [outputs/evaluation/v1.8-real-mode](outputs/evaluation/v1.8-real-mode)。该 CLI 只读取用户合法导出的 CSV，绝不自动登录或绕过检测器限制。

- `ProviderA` 按 OpenAI 兼容 `/chat/completions` 实现；非 OpenAI 风格（自定义鉴权/字段）的供应商仍需按其文档改 `provider_a.py`。
- PDF 仅做文本级解析，复杂版式（多栏、浮动图表）不保证还原。
- `docker compose` 是否可用取决于本机环境；无 Docker 时用「本地开发启动」。
- 依赖安全：`npm audit --include=dev --audit-level=moderate` 现为 **0 漏洞**。本轮实装 PostCSS 8.5.26、Vitest 4.1.10、间接依赖 NanoID 3.3.18，Vite 保持 8.1.0。此前 `vite@^5.4.11`(→5.4.21) / `esbuild@0.21.5`
  实测有 2 个 high：esbuild dev-server SSRF（GHSA-67mh-4wv8-2f99，经 vite 传递）与 vite 自身 `<=6.4.2` 的路径
  穿越等公告（仅 `vite@8` 可修）。已升级到 `vite@8.1.0` + `@vitejs/plugin-react@6.0.3`，并用 `overrides` 钉
  `esbuild@^0.28`（实装 0.28.1）；`npm run typecheck`/`npm run build`/vite dev server + `/api` 代理均回归通过。
  注意 `vite@8` 需 Node ≥ 20.19 / 22.12。**复测务必在 dev 模式**：若 shell 带 `NODE_ENV=production`，npm 会
  omit devDependencies，`npm audit` 会假阴性地报 0。额外防御纵深：`start.sh` 后端 uvicorn 绑定 `127.0.0.1`
  （不再 `0.0.0.0`），不对局域网暴露。
- 质量门控默认关闭（见上）。
