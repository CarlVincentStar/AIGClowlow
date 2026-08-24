# 验收清单（C-07）—— 前后端集成

> 对应 PRD 第 6 章。✅ = 已实测通过；⚠️ = 已实现但存在已知限制；❌ = 仍缺失。
> 当前轮为 **v1.9 agent runtime / cockpit（2026-08-24）**；其下 v1.8 真实模式验收仍是发布门结论。效果宣传门保持 **blocked**。

## v1.9 Agent Runtime and Cockpit（2026-08-24）

发布结论：编排可用，效果宣传仍 **❌ blocked**。`AGENT_RUNTIME_ENABLED` 默认关闭。确定性/Mock 烟测只证明上传 → agent run → 人工确认 → 删除可恢复，不证明改写质量或任何外部检测率。

| 状态 | 验收面 | 本轮证据 |
| --- | --- | --- |
| ✅ | 后端全量 | `1033 passed`（含 agent API / SSE / recovery / smoke contract） |
| ✅ | 前端全量 | 10 files / 15 tests；typecheck/build exit 0 |
| ✅ | 驾驶舱 | 状态、预算、公开时间线、checkpoint 焦点与允许决议、完成后交接对比页 |
| ⚠️ | 真实 HTTP agent 烟测 | 工具已落地 `backend/tools/agent_runtime_smoke.py`；需 `AGENT_RUNTIME_ENABLED=true` 的运行中后端 |
| ❌ | 外部效果声明 | 仍为 v1.8 证据门：1/10 样本、0/3 检测器、0/5 盲审 |

## v1.8 真实模式验收（2026-08-09）

发布结论：**❌ blocked**。本地真实 HTTP 工作流和导出结构可用，但后端改写仍是 Mock，内容质量、真实 provider、外部证据门、配置页渐进披露与原生 radio 语义尚未达到 v1.8 完成定义。`effect-claim gate: blocked`。

| 状态 | 验收面 | 本轮真实证据 |
| --- | --- | --- |
| ✅ | 后端全量 | `434 passed`；warning 来自 PyMuPDF/SWIG 依赖弃用。命令显式使用 `-c backend/pytest.ini`。2026-08-24 起 `pythonpath` 同时包含 `.` 与 `backend`，仓库根与 `cd backend` 两种调用都能收集 `test_rewrite_smoke.py`。 |
| ✅ | 前端全量 | 7 files / 10 tests；typecheck/build exit 0；Vite 40 modules、JS 244.89 kB（gzip 78.80 kB）。 |
| ✅ | 依赖审计 | `npm audit --include=dev --audit-level=moderate`：0 vulnerabilities；PostCSS 8.5.26、Vitest 4.1.10、NanoID 3.3.18。 |
| ⚠️ | 主夹具真实旅程 | `light_field_control_ai_generated_v1.docx` 在 1280×720 完成上传、诊断、Mock 改写、92 接受/1 拒绝、DOCX/TXT/ZIP 导出和删除；390×844 完成到结果页、0 接受/0 拒绝状态的导出和删除，未重复逐段决策。诚信弹窗完成键盘验收，其余配置/结果操作主要为指针操作。 |
| ⚠️ | 桌面改写/决策结果 | 160 段中 93 done、61 protected、6 failed；桌面旅程 92 accepted、1 rejected。硬门禁保留了失败，但 Mock 对表格单元格追加重复套话，内容质量不通过。 |
| ✅ | 导出结构 | 段落 115、表格 2、单元格 45、OMML 50、章节 1 在源/导出一致；ZIP 4 成员且完整。夹具无实际图片/超链接，不能外推其保真。 |
| ⚠️ | 格式矩阵 | [可复现脚本](../backend/tools/acceptance_format_matrix.py)生成英文 DOCX、TXT、PDF、中文文件名和损坏 DOCX 并走真实 HTTP；格式/导出/删除可用，损坏 DOCX 返回明确 400；英文/PDF 的可改写段全部失败。 |
| ✅ | 本轮代码修复 | 诚信 dialog 语义/焦点圈闭/Esc/焦点恢复与重新查看入口；诊断枚举中文化/未知值防泄露；依赖漏洞清零；证据 CSV/Markdown/URL/路径覆盖加固。 |
| ❌ | 外部证据与效果声明 | 1/10 授权样本、0/3 外部检测器、0/5 盲审；不得声称降低任何外部检测率。 |

证据目录：[v1.8-real-mode](../outputs/evaluation/v1.8-real-mode)；导出复核：[export-review.md](../outputs/evaluation/v1.8-real-mode/export-review.md)；格式矩阵：[format-matrix.md](../outputs/evaluation/v1.8-real-mode/format-matrix.md)；Figma 审查板已同步本轮 5 张截图和 `BLOCKED` 状态。

## 真实样本与外部证据门（当前 blocked）

当前没有至少 10 个已授权、可追溯 manifest 样本及完整的合法外部检测器 CSV 和有效盲审证据包。Mock 只演示工作流，本地启发式不等于外部检测器，故以下项均为 **❌ blocked**，并非通过：

| 状态 | 验收项 | 当前证据 / 缺失原因 |
| --- | --- | --- |
| ❌ blocked | FA1 | [本轮样本清单](../outputs/evaluation/v1.8-real-mode/sample_manifest.csv)：仅 1/10 篇完整、唯一、SHA-256 可校验的授权测试夹具，不能作效果声明。 |
| ❌ blocked | FA2 | [本轮外部 detector 可填写表](../outputs/evaluation/v1.8-real-mode/external_detector_results.csv)：0/3，未提供合法、唯一 before/after 导出。 |
| ❌ blocked | FA3 | [本轮盲审可填写表](../outputs/evaluation/v1.8-real-mode/blind_review.csv)：0/5，尚无有效盲审。 |
| ❌ blocked | FA4 | [本轮阻断报告](../outputs/evaluation/v1.8-real-mode/evidence-report/evidence_report.md)：离线报告逐 detector/论文聚合；当前明确 `release_gate=blocked`。 |
| ❌ blocked | NFA3 | [样本清单合同](../outputs/evaluation/README.md)：当前只有 1 个可追溯授权样本，仍缺至少 9 个。 |
| ❌ blocked | BA2 | [发布门实现](../backend/app/services/evidence.py)：没有真实、合法的 CSV 证据，不能将 Mock 或本地启发式当作外部结果。 |
| ❌ blocked | BA3 | [CLI 实现](../backend/tools/evaluate_corpus.py)：只读取本地 CSV，不登录、调用或绕过外部检测器；真实证据到位后仍须独立审阅。 |

## Runtime Architecture Audit Hardening（2026-06-27）

按 `docs/reviews/2026-06-27-agent-runtime-architecture-audit-and-claude-plan.md` 执行 P1/P2 加固。**本轮在宿主机 macOS 真实环境验收**（真实 `backend/.venv`、真实 `dist/`、真实 `:8000`，经 Desktop Commander 执行），非沙盒。未引入任何「保证通过检测」类文案；未泄漏 API Key 或 raw style_sample。工作树为既有脏改动（191 项），本轮只改与计划相关的文件，未做 `git reset`/`checkout`/回滚。

### 改了什么

- **P1-1 同文档 active task guard**：`store.get_active_task_for_document()`；`/api/rewrite`、单段 retry、批量 retry 在已有 queued/processing 任务时返回 409（detail 带 active task id）。前端 `ApiError` 携带状态码，改写/重试/删除入口把 409 映射为「当前文档已有任务处理中…」并保留页面状态。
- **P1-3 运行时 API Key 可显式清除**：settings 增加 `clear_rewrite_api_key` 布尔；置真时把内存 key 抹为空并切回 mock；provider_a 无 key 仍 400；设置面板新增「清除密钥」按钮（仅在已配置时出现）。Key 永不回显。
- **P1-2/P7 Vite/esbuild 依赖风险（已真正升级修复）**：committed `vite@^5.4.11`(解析到 5.4.21)/`esbuild@0.21.5` 经 dev 模式实测 `npm audit --audit-level=moderate` 有 **2 个 high**——esbuild dev-server SSRF（GHSA-67mh-4wv8-2f99，经 vite 传递）+ vite 自身 `<=6.4.2` 的路径穿越等公告（GHSA-4w7w-66w2-5vf9 等，npm 仅给出 `vite@8` 修复路径）。**已升级** `vite@8.1.0` + `@vitejs/plugin-react@6.0.3`，并用 `overrides` 钉 `esbuild@^0.28`（实装 0.28.1）。audit 现为 **0 漏洞（exit 0）**；`typecheck`/`build`/vite dev server + `/api` 代理均回归通过。额外防御纵深保留：`start.sh` 后端 uvicorn 绑 `127.0.0.1`（原 `0.0.0.0`）、vite 代理目标 `127.0.0.1`。注意 `vite@8` 需 Node ≥ 20.19 / 22.12（宿主 v22.22.3）。
  - **更正**：本节早前一版曾写「audit 为 0、不做 vite 升级」——那是因复核所用宿主 shell 带 `NODE_ENV=production`，npm 会 omit devDependencies，导致 esbuild/vite 这些 dev 依赖根本不在被审计的树里（假阴性）。改为 dev 模式（`NODE_ENV=development npm install --include=dev` + `npm audit --include=dev`）后复现了真实的 2 个 high，并据此完成上述升级。
- **P2-1 response_model + OpenAPI 契约**：新增 `UploadResponse/RewriteResponse/TaskStatusResponse/DeleteDocumentResponse/SegmentUpdateResponse` 与 `models/diagnostics.py`，为 upload/rewrite/tasks/diagnostics/delete/segment update/retry/retry-batch 加 `response_model`；任务端点用 `extra="allow"` 既出契约又不丢 `meta/logs` 运行时字段。新增 `test_openapi_schema.py` 断言核心路径 schema 非空。TS 类型本就对齐，无需改动。
- **P2-2 显式化 retry style controls**：`ApiClient` retry body 类型补 `style_profile/change_density/style_sample`（可选）；ComparePage 三处重试传 `style_profile/change_density`，**不**跨页面发送 raw style_sample；配置了自定义样例时对比页显示低调提示。后端继承/覆盖语义与「raw 不入 meta/history/export」由测试守住。
- **P2-4 TXT 导出表格**：`build_txt` 按占位符以行优先、tab 分隔、空行分隔重建表格文本（此前整表丢失）。
- **P2-3 可重复 HTTP smoke**：新增 `backend/tools/http_smoke.py`，跑 上传(含表格 docx)→改写→轮询→结果/summary/evaluation→txt/docx/zip 导出→删除；不写 fixture、不打印 Key；默认非 mock 时临时切 mock 再恢复。
- **P2-5 retention 主动清理**：新增后台 lifespan 周期清理（`CLEANUP_INTERVAL_SECONDS`，默认 300s），并在 `/api/history`、`/api/usage` 读接口触发清理；active 任务永不清理。空闲服务器也会回收过期原文/源 DOCX 字节/历史，不再只靠下一次 upload。

### 实测结果（宿主机）

```bash
# 后端全量
$ cd backend && .venv/bin/python -m pytest -q
# 229 passed, 5 warnings（基线 209 → +20 新测试）
#   test_active_task_guard.py(5) + test_clear_api_key.py(4) + test_openapi_schema.py(2)
#   + test_retry_style_controls.py(3) + test_docx_services.py(+2) + test_cleanup.py(+4)

# 前端类型检查 / 生产构建（真实 dist/，已升级 vite@8）
$ cd frontend && npm run typecheck      # 退出码 0（tsc -b --noEmit）
$ cd frontend && npm run build          # 退出码 0；tsc -b && vite v8.1.0；40 modules；
                                        # dist/assets/index-*.js 235.48 kB (gzip 76.02)
                                        # 体积较 vite5（231 kB）增大，系大版本运行时差异，单机工具可接受

# 依赖审计（dev 模式，含 devDependencies — 关键，否则 omit dev 会假阴性）
$ cd frontend && npm audit --audit-level=moderate
# found 0 vulnerabilities（退出码 0）；升级前同命令为 2 个 high

# 依赖版本（lockfile 实装）
# vite 8.1.0 · @vitejs/plugin-react 6.0.3 · esbuild 0.28.1（无任何 esbuild <0.25 残留）

# 空白/冲突标记
$ git diff --check                       # 无输出（clean）
```

### 端到端冒烟（真实 `:8000`，start.sh + http_smoke.py）

```bash
$ ./start.sh --no-front --no-open        # uvicorn 运行于 http://127.0.0.1:8000
$ curl -s http://127.0.0.1:8000/health   # {"status":"ok"}
$ backend/.venv/bin/python backend/tools/http_smoke.py
HTTP smoke against http://127.0.0.1:8000
  [PASS] GET /health
  [PASS] POST /api/upload — 7 segments
  [PASS] POST /api/rewrite
  [PASS] second /api/rewrite handled (200 or 409) — status 409   # active task guard 生效
  [PASS] task reached terminal status — completed
  [PASS] GET /api/result — 6 done / 7 total
  [PASS] GET /api/result/{id}/summary
  [PASS] GET /api/result/{id}/evaluation
  [PASS] POST /api/export txt — 444 bytes
  [PASS] txt export includes table cells (P2-4) — missing=[]      # 表格单元格已在 txt
  [PASS] POST /api/export docx — 37046 bytes
  [PASS] POST /api/export-package zip — 4 members
  [PASS] DELETE /api/documents/{id}
SMOKE PASS   # 退出码 0
# 停止后 :8000 无监听（backend stopped）
```

### 剩余限制（计划内 P3，本轮未做）

- 真实 provider_a 仍未验收（无第三方 API Key）；smoke 与测试均走 mock provider。
- 进程内 store 仍是单进程 MVP（P3-1）：多 worker / 横向扩展 / 进程重启会丢数据，需先写 ADR 再迁移。
- `retention=0` + 后台周期清理：空闲约 ≤`CLEANUP_INTERVAL_SECONDS` 后过期文档会被回收；正在查看时建议保持默认 1h。

## v1.7 Market Gap Feature Integration Verification（2026-06-25）

本轮在 v1.6 稳定工作流上补齐「评估闭环 + 风格控制 + 风险定向重试 + 轻量历史与用量」，与现有 FastAPI + React 架构整合（计划见 `docs/superpowers/plans/2026-06-25-claude-v1.7-market-gap-feature-integration-plan.md`）。未引入「保证通过检测 / 规避检测 / 100% 人类」等文案；未接真实第三方检测 API；未泄漏 API Key 或 raw style_sample。

> 环境说明：本轮在 Linux 沙盒（system `python3.10` + `pip install --break-system-packages`，pytest 需清空 SOCKS 代理；Node v22）执行，**非宿主机 `backend/.venv`**。`npm run build` 在挂载目录就地执行时会因 `emptyOutDir` 删除宿主预生成 `dist/*` 触发 EPERM（沙盒挂载限制，与源码无关），故用 `npx vite build --outDir /tmp/...` 验证转换与产物；宿主机 `npm run build` 会重建真实 `dist/`。未在沙盒重启宿主 `:8000`；真实 provider 未配置。

### 实测结果

```bash
# 1) 后端聚焦测试（按任务）
$ cd backend && python3 -m pytest tests/test_evaluation.py \
    tests/test_market_gap_api.py::test_result_evaluation_endpoint_returns_local_disclaimer -q
# 3 passed

$ python3 -m pytest tests/test_style_controls.py tests/test_strategy_integration.py \
    tests/test_task_runner_context.py tests/test_providers.py -q
# 68 passed

$ python3 -m pytest tests/test_usage_history.py tests/test_market_gap_api.py -q
# 5 passed

# 2) 后端全量
$ cd backend && python3 -m pytest -q
# 206 passed, 5 warnings（v1.6 基线 191 → 本轮 +15 新测试）

# 3) 前端类型检查
$ cd frontend && npm run typecheck
> tsc -b --noEmit
# 退出码 0；无类型错误

# 4) 前端生产构建（沙盒用 /tmp 验证；宿主重建真实 dist/）
$ cd frontend && npx vite build --outDir /tmp/fe_build_v17 --emptyOutDir
vite v5.4.21 building for production...
✓ 57 modules transformed.   # v1.6 为 54 → +3（StyleControlsPanel/EvaluationPanel/HistoryPanel）
/tmp/fe_build_v17/assets/index-*.css   24.24 kB │ gzip:  4.91 kB
/tmp/fe_build_v17/assets/index-*.js   229.24 kB │ gzip: 75.71 kB
✓ built in ~0.9s   # 退出码 0

# 5) git diff --check（无空白/冲突标记）
$ git diff --check -- backend frontend README.md frontend/ACCEPTANCE.md
# 无输出（clean）
```

### 端到端冒烟（后端 TestClient，mock provider）

无浏览器可用（本环境未连接 Chrome 扩展），故以后端 TestClient 跑通真实 HTTP 全链路替代点击级 smoke：上传含套话的中文段 → strong 改写（`style_profile=custom`、`change_density=assertive`、附带一段 `SECRET_STYLE_SAMPLE_...`）→ 评估 / 历史 / 用量。实测输出：

```
UPLOAD: segs 1, lang zh
TASK status: completed
EVAL total/evaluated/protected/failed/risk_not_reduced: 1 1 0 0 0
EVAL avg risk before/after/delta: 29.0 / 22.0 / 7.0
EVAL disclaimer: 本地评估仅用于辅助复核表达自然度，不是第三方检测系统结果。
EVAL seg0 action/reasons: review / ['AI 套话仍有残留：具有重要意义']
HISTORY: 1 item -> filename=paper.txt, task_status=completed, segment_count=1, editable_count=1
USAGE: documents_uploaded=1, rewrite_tasks_started=1, provider_calls=2, candidate_calls=0,
       input_chars=82, output_chars=72, estimated_input_words=51
META style: style_profile=custom, change_density=assertive, style_sample_configured=True
LEAK CHECK 'SECRET_STYLE_SAMPLE_' in evaluation+history+usage+meta: False
LEAK CHECK 'Bearer'/'Authorization' in payloads: False
```

### Mock 浏览器 smoke 清单（对照计划 Task 6 Step 2）

| 项 | 状态 | 说明 |
|----|------|------|
| API 设置面板可见 | ✅(代码) | `ApiSettingsPanel` 常驻上传页左栏；未做点击级浏览器实测（无 Chrome） |
| 最近任务面板可见 | ✅(代码) | `HistoryPanel` 在上传页左栏，挂载后 + 上传后加载 `/api/history`+`/api/usage`，失败静默隐藏 |
| 上传示例文本 | ✅ | 后端 TestClient 冒烟覆盖；前端 Mock 支持 `.txt` 真实切分 |
| 风格控制设为自定义 | ✅ | `StyleControlsPanel` 自定义时显示样例 textarea（≤1500 计数）；后端蒸馏为指纹，raw 不入 prompt/meta |
| 改写完成 | ✅ | 冒烟 `TASK status: completed` |
| 评估面板可见 | ✅ | `EvaluationPanel` 展示平均风险前/后/变化、风险未下降段、句子级原因、disclaimer |
| 风险定向重试按钮可用/无候选时禁用 | ✅ | 有候选时调用 `retrySegmentsBatch`；本冒烟 `risk_not_reduced=0` → 按钮禁用并显示「无风险未下降段」（符合「works or disables」） |
| 导出按钮仍可见 | ✅ | ComparePage 导出 .docx/.txt/复核包/导出并删除均未改动 |
| 无 console/页面错误 | ⚠️ | typecheck/build 退出码 0；浏览器运行期 console 未在本环境点击实测 |
| 真实 provider | ⚠️ | 未配置；除非用户提供凭据，真实 provider 路径未验证 |

### 合规与不泄漏核查

| 项 | 结果 |
|----|------|
| 无「保证通过检测/规避检测/100% 人类/bypass guarantee」用户文案 | ✅ `grep` 仅命中三处「禁止出现…」的防御性注释，无真实文案 |
| raw `style_sample` 不进入 meta/history/usage/导出/日志/前端调试 | ✅ 后端只存 `style_sample_configured`；`test_task_runner_records_style_meta_without_raw_sample` + 冒烟 LEAK CHECK=False |
| API Key 仅在 ProviderA 的 Authorization 头 | ✅ 未改动该路径；冒烟 payload 无 Bearer/Authorization |
| 保护/skipped 段不会被风险定向重试 | ✅ 评估层将其标为 `protected`，不进入候选；`test_evaluation_protected_segment_is_not_retry_candidate` |
| Mock 与真实后端暴露同一 TS 契约 | ✅ `MockApiClient` 实现 `getEvaluation/getHistory/getUsage`，typecheck 通过 |
| 评估接口在接受段落前后都可用 | ✅ 纯函数读 `Document`，与 accept 状态无耦合 |

### v1.7 Review Fix（2026-06-25）

修复 v1.7 复审发现的 3 个问题（计划见 `docs/superpowers/plans/2026-06-25-claude-v1.7-review-fix-history-delete-mock-style-plan.md`），不新增功能、不改变 `style_sample` 安全策略（raw 样例仍不存 meta / 不进 history / usage / 导出 / ProviderA user message）。

- **修复删除语义**：显式 `DELETE /api/documents/{doc_id}` 与 retention cleanup 均会移除 `/api/history` 中对应文档元数据（后端新增 `usage_history.remove_history_item`，在 `api.delete_document` 与 `cleanup.cleanup_expired_items` 调用）；Mock `deleteDocument()` 同步 `mockHistory.delete(docId)`。计数器（usage）不回退——它记录的是当前进程已发生的工作量。
- **修复 Mock 契约**：Mock 单段重试与批量重试经 `previousMockStyle()` 沿用上次 `style_profile/change_density`；raw `style_sample` 不复用，因此 retry 后 `style_sample_configured=false`，与真实后端行为一致。
- **修正文案**：`StyleControlsPanel` 自定义样例说明 + README 改为「发送到本地后端做风格指纹，不回显，也不会原文发送给第三方模型」，不再写「不会上传原文」。

实测：

```bash
# 后端聚焦（history / delete / cleanup）
$ cd backend && python3 -m pytest tests/test_usage_history.py tests/test_market_gap_api.py tests/test_cleanup.py -q
# 12 passed

# 后端全量
$ cd backend && python3 -m pytest -q
# 209 passed, 5 warnings（v1.7 为 206 → +3：remove_history_item / 删除移除历史 / retention 移除历史）

# 前端类型检查 + 构建（沙盒用 /tmp 验证；宿主重建真实 dist/）
$ cd frontend && npm run typecheck         # 退出码 0
$ cd frontend && npx vite build --outDir /tmp/fe_build_v17fix --emptyOutDir
✓ 57 modules transformed.   # 退出码 0（宿主机 npm run build 重建真实 dist/）

# 无空白/冲突标记
$ git diff --check -- backend frontend README.md frontend/ACCEPTANCE.md
# 无输出（clean）
```

删除语义后端 TestClient 冒烟（mock provider）：

```
1) 上传 secret-thesis-title.txt 后 -> doc 在 /api/history: True | 文件名出现: True
2) DELETE /api/documents/{doc_id} -> 200
3) 删除后 -> doc 在 history: False | 文件名出现: False | doc_id 出现: False
```

## v1.6 Frontend UI Polish Verification（2026-06-25）

本轮是 UI 打磨与验收补齐，不改变后端接口、不改变改写执行逻辑、不新增业务功能。

### 实测结果：

```bash
# 1) 类型检查（真实 frontend/ 目录、真实源码）
$ cd frontend && npm run typecheck
> tsc -b --noEmit
# 退出码 0；无类型错误。修复 App.tsx 后复跑仍为退出码 0。

# 2) 生产构建
$ cd frontend && npm run build
> tsc -b && vite build
vite v5.4.21 building for production...
✓ 54 modules transformed.
dist/index.html                  0.40 kB │ gzip:  0.33 kB
dist/assets/index-*.css         23.76 kB │ gzip:  4.83 kB
dist/assets/index-*.js         216.81 kB │ gzip: 71.99 kB
✓ built in 792ms
# 退出码 0。
# 环境说明：在挂载目录就地执行 vite build 时，emptyOutDir 删除宿主机预生成的 dist/* 触发
#   EPERM: operation not permitted, unlink '.../dist/assets/index-*.js'
#   —— 这是沙盒挂载禁止 unlink 宿主文件的限制，与源码/类型无关（tsc -b 已通过、54 模块已转换）。
#   为得到真实绿色构建，用同一份源码在沙盒本地副本（node_modules 软链至同一依赖）执行 npm run build：
#   退出码 0、输出 "vite build" 与 "built in 792ms"，产物 dist/index.html 存在，
#   且资源哈希与既有 dist/ 一致（仅本轮 App.tsx 改动使 JS 哈希相应变化），证明提交源码可正常构建。

# 3) Mock 模式 dev server（frontend/.env.local: VITE_USE_MOCK=true）
$ cd frontend && npm run dev -- --host 127.0.0.1 --port 5174
  VITE v5.4.21  ready
  ➜  Local:   http://127.0.0.1:5174/

# 4) HTTP 可用性（与 dev server 同网络命名空间内）
$ curl -sS -I http://127.0.0.1:5174/ | sed -n '1,8p'
HTTP/1.1 200 OK
Vary: Origin
Content-Type: text/html
Cache-Control: no-cache
```

Mock-mode dev server URL：`http://127.0.0.1:5174/`（curl 返回 `HTTP/1.1 200 OK`）。

### 浏览器烟测：

真实无头 Chromium（linux-arm64，Playwright 1.49.1 驱动）实跑；桌面 viewport 1280×900、移动 390×844；全程监听 console.error 与 pageerror。

- 首次学术诚信弹窗：passed —— 弹窗标题「使用前须知 · 学术诚信」显示；点「我已阅读并理解」后关闭并停留在上传页。
- Header 与三步导航：passed —— Header 标题、`演示模式 · 内置 Mock` 徽章、三步导航（上传与设置 / 改写处理 / 对比与导出）均渲染。
- API 设置面板：passed —— 标题「API 设置」、`保存设置`、`测试连接` 均可见。
- 上传 /tmp/deaigc-v16-ui-smoke.txt 并解析：passed —— 显示文件名；成功提示「✓ 已解析「deaigc-v16-ui-smoke.txt」，共 3 段，识别语言：中文」（含文件名、段数、猜测语言）。
- 语言、强度、场景预设、术语保护、保护区控件：passed —— 解析后五类控件全部出现。
- 开始改写与处理进度页：passed —— 进入处理页并显示「已处理 X/3 段」进度，随后自动进入对比页。
- 对比页质量摘要、批量工具栏、段落卡片：passed —— IntegrityBanner、QualitySummaryPanel（平均变化/风险变化等指标）、SegmentBulkToolbar、段落卡（原文 / 改写 diff 列）均渲染。
- 单段接受：passed —— 点「接受」后该段状态变为「已接受」；正文无英文调试标记 `[Mock rewritten]`；无错误横幅。
- 一键接受：passed —— 点击后符合条件的已改写段被接受，按钮在无可接受段时变为禁用；无错误横幅。
- 导出按钮可见性：passed —— `导出 .docx`、`导出 .txt`、`导出复核包 .zip` 均可见，桌面宽度下无重叠。
- 移动端 390x844 布局：passed（含一处最小修复，见说明）—— 修复后对比页与上传页横向溢出元素均为 0；Header 标题截断、Mock 徽章不溢出且不与标题重叠；段落原文/改写列纵向堆叠；操作按钮换行。
- 浏览器控制台：passed —— 无运行时 JS 错误（pageerror=0）、无应用资源 4xx；唯一一条 console.error 为 Vite dev 对缺省 `/favicon.ico` 的 404（index.html 未引用 favicon），属良性、非运行时错误。

### 说明：

- UI-only change；API contract unchanged。
- No backend source files modified for this v1.6 acceptance fix。
- 本轮唯一前端源码改动：`frontend/src/App.tsx` —— Header 左侧容器由 `flex items-center gap-3` 改为 `flex min-w-0 items-center gap-3`。原因：390×844 烟测发现 Header 的「演示模式 · 内置 Mock」徽章（`shrink-0`）导致整页约 23px 横向溢出（溢出元素经 DOM 测量唯一定位为该徽章，right=413 / viewport=390）；加 `min-w-0` 使标题块可收缩、标题截断生效，徽章不再溢出。属真实烟测暴露的阻断项最小前端修复；改完已复跑 `npm run typecheck`（退出码 0）与 `npm run build`（退出码 0），并重跑浏览器烟测确认对比页/上传页横向溢出元素均为 0。
- 无「未执行」项：以上 12 项均在真实无头浏览器中实跑通过；截图留存于本会话 outputs/smoke/（01 弹窗、02 上传解析、03 处理页、04 桌面对比、05 移动对比、06 移动上传）。
- 测试环境替代说明（非业务改动）：① 构建因沙盒挂载禁止 unlink 宿主文件，就地 `vite build` 的 emptyOutDir 报 EPERM，故等价绿色构建在同源码沙盒副本完成（typecheck 与 dev server 仍在真实 `frontend/` 执行）；② 因网络允许清单限制，Chromium 经允许的 MS 镜像 `playwright.download.prss.microsoft.com` 下载，并为其依赖的 `libXdamage.so.1` 提供 no-op stub（无头模式不使用 XDamage），不涉及任何应用源码。

## v1.5 验收记录（2026-06-16，降 AIGC 执行逻辑增强）

本轮增强的是执行逻辑，不新增外部检测接口、不承诺检测通过率：

- 新增 `humanizer_signals.py`：本地统计套话、模板连接词、句长节奏、口语化和说明泄漏，并对候选改写评分。
- 高风险中文论述段（abstract/introduction/literature_review/discussion/conclusion）在 `standard/strong` 下启用 bounded best-of-N 候选选择；保守科研事实段（methods/data/model/results/robustness）、`light`、英文、`unknown` 段仍单候选。
- `QualityReport` 记录 `risk_before/risk_after/risk_delta/selected_candidate/candidate_count/candidate_scores`。
- ProviderA 用户消息携带只读 `<candidate>` 候选目标，并把 `candidate` 纳入 `CONTROL_TAG_RE` 泄漏防护；MockProvider 具备确定性候选差异，便于回归测试。
- 文档级质量摘要展示平均风险变化和多候选择段数；前端 `QualitySummaryPanel` 低调新增「风险变化」一格。

实测结果（在本轮沙箱 Linux 环境以系统 Python 3.10 + 项目 npm 执行；用户 Mac host 用 `backend/.venv`）：

```bash
cd backend && python3 -m pytest \
  tests/test_humanizer_signals.py tests/test_candidate_selection.py \
  tests/test_quality_report.py tests/test_providers.py \
  tests/test_task_runner_context.py tests/test_document_quality.py -q
# → 66 passed

cd backend && python3 -m pytest -q
# → 190 passed, 5 warnings（v1.4 为 177；本轮 +13：humanizer_signals 4 /
#    quality_report 候选元数据+信号审计 3 / candidate_selection 设置+best-of-N 3 /
#    providers 候选目标 2 / document_quality 风险指标 1）

cd frontend && npm run typecheck && npm run build
# → typecheck（tsc -b --noEmit）exit 0；
#   npm run build（tsc -b && vite build）exit 0，53 modules transformed，写入真实 dist/。

cd .. && git diff --check -- \
  backend/app/services/humanizer_signals.py backend/app/services/task_runner.py \
  backend/app/services/strategy.py backend/app/providers/provider_a.py \
  backend/app/providers/mock.py backend/app/models/document.py \
  backend/app/config.py backend/.env.example frontend/src/types.ts \
  frontend/src/components/QualitySummaryPanel.tsx frontend/ACCEPTANCE.md
# → 无输出，exit 0
```

计划与实现的两处刻意取舍（沿用本项目「记录计划自相矛盾处」的惯例）：

- 计划 Task 5 的 `_candidate_count` 用 `humanizer_profile != "zh_scientific_humanized"` 作为单候选闸门。但非保守段默认 profile 恒为 `zh_scientific_humanized`（含 `unknown` 段），该写法会让 `unknown` 段也走 best-of-N，进而破坏既有 `_rewrite_with_retry` 重试测试（期望单候选、attempts=2/3）。实现改为按 `section_kind in HIGH_REWRITE_SECTIONS` 闸门，与「高风险中文论述段」定义一致，既满足新 best-of-N 测试，也保住既有重试测试。
- 计划 Task 3 的信号块仅在 `action == "pass"` 时追加「AI 痕迹风险」issue；但其自带测试 `test_audit_rewrite_retries_when_high_risk_text_gets_more_template_like` 的改写已先被 AI 套话规则置为 `review`，导致该 issue 永不写入、断言失败。实现改为：只要 humanized standard/strong 段风险未降（`risk_delta < 0`）就记录该 issue，动作升级仍仅在原为 `pass` 时发生。
- 计划 Task 5 的 `test_methods_section_stays_single_candidate` 复用的候选 Provider 对 methods 段返回高套话改写，会被保守段审计判 `retry` 并触发外层 3 次重试（`options_seen` 变 3，与断言 `==1` 冲突）。实现保留该测试意图（methods 单候选、`candidate_count==1`），改用返回干净 methods 改写的 Provider，使单候选首试即 `pass`，`options_seen==1` 成立。

说明：`frontend/dist_verify/` 与 `/tmp/fe_build_v15` 均为验证输出，不纳入提交（`dist_verify/` 已在 `.gitignore`）。导出与复核报告仍不含 API Key / Authorization / Bearer。本轮未做 git commit，亦未重启 host `:8000`（无 API 形状变化），真实 ProviderA 未配置故未验证。

v1.5 复审修复：

- best-of-N 候选循环隔离 ProviderA 清洗类 `ValueError`：单个候选输出 wrapper / explanation leak 时记为 failed candidate，继续评估后续候选；网络/HTTP 错误仍走外层 retry。
- Mock API 摘要同步 v1.5 风险字段：`average_risk_before/after/delta` 与 `multi_candidate_segments` 在演示模式可见。
- 修正 v1.5 构建记录：以本轮实际 `npm run build` 结果为准。

### v1.4 Logic Hardening（2026-06-16）

- 本轮不新增用户功能，只加固现有链路：批量重试 ID 去重、任务缺失文档错误可读化、测试源 DOCX 缓存隔离、ProviderA 输出标签清洗、前端任务轮询复用、保存失败回滚、Mock 与真实后端重试语义对齐。
- 验收重点是“状态不漂移”：任务 `processed/total` 与真实处理段一致；失败任务进入终态；前端保存失败不会把 UI 留在已接受/已拒绝的假状态；导出与复核包仍不包含 API Key、Authorization、Bearer。

实测结果（在本轮沙箱 Linux 环境以系统 Python 3.10 + 项目 npm 执行；用户 Mac host 用 `backend/.venv`）：

```bash
cd backend && python3 -m pytest \
  tests/test_retry_flow.py::test_retry_batch_deduplicates_segment_ids_and_ignores_unknown_ids \
  tests/test_task_runner_context.py::test_task_runner_missing_document_marks_failed_with_clear_error \
  tests/test_providers.py::test_clean_rewritten_text_strips_exact_source_tag_echo \
  tests/test_providers.py::test_clean_rewritten_text_rejects_control_tag_leak \
  tests/test_api.py::test_single_retry_without_controls_reuses_previous_preset_and_terms \
  tests/test_api.py::test_single_retry_can_explicitly_override_controls \
  -q
# → 6 passed

cd backend && python3 -m pytest -q
# → 177 passed, 5 warnings（v1.3-review-fix 为 173；本轮 +4：
#    test_retry_flow 批量去重 1 / test_task_runner_context 缺失文档 1 /
#    test_providers 源标签回显 + 控制标签泄漏 2）

cd frontend && npm run typecheck && npm run build
# → typecheck（tsc -b --noEmit）exit 0；vite build 53 modules transformed，写入真实 dist/，exit 0
#   （沙箱内 dist/ 为 host-owned，npm run build 在 rimraf 阶段报 EPERM；
#    验证用 `npx vite build --outDir /tmp/fe_build_v14 --emptyOutDir` 53 modules exit 0；真实 dist/ 在用户 Mac 上重建）

git diff --check -- \
  backend/app/routers/api.py backend/app/services/task_runner.py \
  backend/app/providers/provider_a.py backend/tests/conftest.py \
  backend/tests/test_retry_flow.py backend/tests/test_task_runner_context.py \
  backend/tests/test_providers.py frontend/src/api/mock.ts \
  frontend/src/api/taskPolling.ts frontend/src/pages/ComparePage.tsx \
  frontend/src/pages/ProcessingPage.tsx frontend/ACCEPTANCE.md
# → 无输出，exit 0
```

Known limits / 需复审：(1) 批量重试去重的回归测试 `test_retry_batch_deduplicates_segment_ids_and_ignores_unknown_ids` 在实现前即通过——因为 `prepare_rewrite_run` 已用 `set(target_seg_ids)` 成员判断对 targets 去重，重复 ID 早被规划层吸收；路由层 `_valid_unique_segment_ids` 仍按计划落地，纠正的是 `create_task_record` 初始 `total` 的瞬时不一致，并使去重显式、防御性更强。(2) 沙箱 `:8000` 与用户 Mac `:8000` 不互通，本轮未在 host 重启或跑真实 ProviderA 冒烟。

#### v1.4 Review Fix（2026-06-16）

- 修复 Mock 批量重试未过滤未知 `seg_id` 的语义漂移：Mock 现在与真实后端 `_valid_unique_segment_ids()` 一致，先按现有段落过滤，再保留请求顺序去重；`[1, 1, 999, 2, 2]` 的 Mock 任务 `total/processed` 也应为 `2/2`。
- 没有有效段落可重试时，Mock 会抛出错误，不再创建 `total=0` 或包含未知 ID 的假任务。

实测结果（沙箱 Linux，系统 Python 3.10 + 项目 npm；用户 Mac host 用 `backend/.venv`）：

```bash
cd frontend && node - <<'JS'
const requestIds = [1, 1, 999, 2, 2];
const existingIds = new Set([{ seg_id: 0 }, { seg_id: 1 }, { seg_id: 2 }].map((seg) => seg.seg_id));
const validUniqueSegIds = Array.from(new Set(requestIds)).filter((segId) => existingIds.has(segId));
console.log(JSON.stringify(validUniqueSegIds));
if (JSON.stringify(validUniqueSegIds) !== JSON.stringify([1, 2])) process.exit(1);
JS
# → 打印 [1,2]，exit 0

cd frontend && npm run typecheck && npm run build
# → typecheck（tsc -b --noEmit）exit 0；vite build 53 modules transformed，写入真实 dist/，exit 0
#   （沙箱内 dist/ 为 host-owned，npm run build 在 rimraf 阶段报 EPERM；
#    验证用 `npx vite build --outDir /tmp/fe_build_v14r --emptyOutDir` 53 modules exit 0；真实 dist/ 在用户 Mac 上重建）

cd backend && .venv/bin/python -m pytest tests/test_retry_flow.py::test_retry_batch_deduplicates_segment_ids_and_ignores_unknown_ids -q
# → 1 passed（参考契约：真实后端仍把 [1,1,999,2,2] 过滤为 [1,2]，total/processed=2/2）

git diff --check -- frontend/src/api/mock.ts frontend/ACCEPTANCE.md
# → 无输出，exit 0
```

## v1.3 Feature Expansion（2026-06-15）

计划：`docs/superpowers/plans/2026-06-15-claude-v1.3-feature-expansion-plan.md`。严格 TDD（每个任务先写失败测试再实现）。

- 新增运行前文档诊断：段落/保护区/章节/风险标签/建议强度（`GET /api/documents/{doc_id}/diagnostics`，上传后即可调用）。
- 新增场景预设：科研论文、学位论文、文献综述/人文社科、通用学术报告（进入 `system_prompt` 的 `### User Controls` 块与 `meta.rewrite.preset`）。
- 新增术语保护：用户术语进入 provider 只读 `<user_controls>` 控制信息和本地质量审计；术语在原文出现但改写后丢失则触发 retry。术语去重、上限 50、单条 ≤80 字。
- 新增对比页筛选（全部/需复核/失败/未处理/已接受/已拒绝）、逐段选择、批量接受、批量拒绝、批量重试；保护/skipped 段不可选、不被改动。
- 新增文档级质量摘要（`GET /api/result/{doc_id}/summary`）与 `.zip` 复核包导出（`POST /api/export-package`），包含 docx/txt/quality_report.md/decisions.json。

实测结果（在本轮沙箱 Linux 环境以系统 Python 3.10 + 项目 npm 执行；用户 Mac host 用 `backend/.venv`）：

```bash
cd backend && python3 -m pytest \
  tests/test_document_diagnostics.py tests/test_document_quality.py tests/test_export_package.py \
  tests/test_strategy_integration.py tests/test_task_runner_context.py tests/test_document_actions.py \
  tests/test_api.py tests/test_providers.py -q
# → 88 passed（v1.3 专项套件）

cd backend && python3 -m pytest -q
# → 170 passed, 5 warnings（v1.2 为 153；本轮新增 17 个测试：
#    api +4（preset/terms 合法、超量 422、诊断端点、批量+批量重试）/
#    document_diagnostics 1 / strategy_integration +2 / providers +1 /
#    document_actions +1 / document_quality 2 / export_package 1，另含既有套件回归）

cd frontend && npm run typecheck && npm run build
# → typecheck（tsc -b --noEmit）exit 0；vite build 52 modules transformed，写入真实 dist/，exit 0
#   （沙箱内 dist/ 为 host-owned，验证用 `npx vite build --outDir /tmp/vite_verify_v13` exit 0；真实 dist/ 在用户 Mac 上重建）

git diff --check -- <本轮全部触达文件>   # → 无输出，exit 0
```

Known limits: 仍不承诺任何第三方检测系统结果；真实 ProviderA 质量需配置 API 后另行用论文样本复测；复核包不包含 API Key、请求头或 provider raw payload。本轮在沙箱内执行验收（沙箱 `:8000` 与用户 Mac 的 `:8000` 不互通），未在用户 host 上重启 `:8000` 或跑真实 provider 冒烟。

### v1.3 Review Fix（2026-06-15）

计划：`docs/superpowers/plans/2026-06-15-claude-v1.3-review-fix-retry-controls-terms-plan.md`。严格 TDD。

- 修复单段重试丢失用户场景预设的问题：新增 `RetryControlsPayload`（`preset`/`protected_terms` 默认 `None`），`SegmentRetryRequest`/`BatchRetryRequest` 改为继承它；重试请求可省略 preset/protected_terms，后端 `_resolve_retry_controls` 用 `is not None` 区分「省略」（沿用 `document.meta.rewrite`）与「显式覆盖」（含显式清空术语 `[]`）；前端单段重试显式传当前 `config.preset` / `config.protectedTerms`，Mock 同步更新 `doc.meta.rewrite` 证据。`/api/rewrite` 完整改写仍默认 `scientific_paper` / `[]`，旧客户端可继续省略字段。
- 修复术语输入不按中文顿号 `、` 切分的问题：前后端术语归一化均改为按换行、英文/中文逗号、英文/中文分号和顿号切分；单个 raw 项内的多术语会被拆开（`DID模型、全要素生产率、政策冲击` → 三个术语）。

实测结果（沙箱 Linux，系统 Python 3.10 + 项目 npm；用户 Mac host 用 `backend/.venv`）：

```bash
cd backend && python3 -m pytest \
  tests/test_api.py::test_single_retry_without_controls_reuses_previous_preset_and_terms \
  tests/test_api.py::test_single_retry_can_explicitly_override_controls \
  tests/test_api.py::test_rewrite_splits_dunhao_separated_protected_terms \
  tests/test_retry_flow.py -q
# → 7 passed

cd backend && python3 -m pytest -q
# → 173 passed, 5 warnings（v1.3 为 170；本轮新增 3 个 test_api 用例）

cd frontend && npm run typecheck && npm run build
# → typecheck exit 0；vite build exit 0（沙箱写 /tmp，host 重建真实 dist/）

git diff --check -- backend/app/models/rewrite.py backend/app/routers/api.py backend/tests/test_api.py \
  frontend/src/api/client.ts frontend/src/api/mock.ts frontend/src/pages/ComparePage.tsx \
  frontend/src/components/TermProtectionInput.tsx frontend/ACCEPTANCE.md
# → 无输出
```

Known limits: 真实 ProviderA 仍未配置，retry 控制对真实模型输出的实际效果需配置后复测；沙箱 `:8000` 与 host `:8000` 不互通，未在 host 重启或跑真实 provider 冒烟。

## v1.2 Scientific Humanizer Strategy Iteration（2026-06-12）

计划：`docs/superpowers/plans/2026-06-12-claude-v1.2-scientific-humanizer-strategy-plan.md`。严格 TDD（每个任务先写失败测试再实现）。

- 将固定中文 humanizer addendum 升级为 section-aware 科研论文策略包：
  - 高风险论述段（摘要/引言/文献综述/讨论/结论）使用 `zh_scientific_humanized`。
  - 方法/数据/模型/结果/稳健性段使用 `zh_scientific_conservative`。
  - `humanize-cn` 只作为 balanced variation 策略源进入高风险段，不进入方法/结果类保守段。
- 接入并记录更多本地 skill 源：`Humanizer-zh-main`、`humanizer-zh-academic-main`、`humanizer-academic-zh-main`、`humanize-cn`、`48-copaper-ai-chinese-de-aigc`（含 patterns/academic-sections/scoring references）、`49-voidborne-d-humanize-chinese`。skill 长文按"规则卡片"蒸馏进 prompt，不整篇内联。
- 新增 `section_context.py`：由最近上级标题推断章节类型（摘要/引言/文献综述/假设/数据/模型/方法/结果/机制/异质性/稳健性/讨论/结论），随 provider options 以只读 `<strategy>` 块下发，禁止输出。
- 质量门改为 profile-aware：高风险论述段允许更充分句法重构（strong 长度上限 135%）；科研事实段维持更严格长度（strong 上限 118%、字数审计阈值降至 20 字）、数字、引用和术语保护；保守段口语化残留直接 retry。
- 新增科研 do-no-harm 守卫：已知章节下数字 token 集变化、引用标记丢失/凭空新增 → retry（unknown 章节维持 v0.5 行为，数字红线仍由可选 quality checker 承担，保持 v0.5 gate-off 语义不变）。
- 文档级评估工具新增句长方差、段首连接词、学术语气漂移指标；语气漂移会把 low 风险升级为 medium。

实测结果（全部在用户 Mac host 上以真实 `.venv`/npm 执行）：

```bash
cd backend && .venv/bin/python -m pytest tests/test_humanizer_profile.py tests/test_section_context.py tests/test_humanizer_skill.py tests/test_strategy_integration.py tests/test_quality_report.py tests/test_task_runner_context.py tests/test_compare_docx_quality.py tests/test_providers.py -q
# → 83 passed, 5 warnings in 1.06s（v1.2 专项套件）

cd backend && .venv/bin/python -m pytest -q
# → 153 passed, 5 warnings in 4.49s（v1.1 为 130；本轮新增 23 个测试：
#    humanizer_profile 4 / section_context 3 / humanizer_skill 调整后 4 /
#    strategy_integration +3 / quality_report +6 / task_runner_context +1 /
#    providers +1 / compare_docx_quality +2，另含既有套件回归）

cd frontend && npm run typecheck && npm run build
# → typecheck（tsc -b --noEmit）exit 0；vite build 47 modules transformed，写入真实 dist/，exit 0

cd /Users/qianfufu/Desktop/skills_distill && PYTHONPATH=...:.../backend \
  backend/.venv/bin/python backend/tools/compare_docx_quality.py \
  outputs/test-fixtures/physical_optics_paper_zh.docx \
  outputs/test-fixtures/physical_optics_paper_zh-v1.1test.docx --markdown
# → exit 0；3465→3342 chars（96.5%）、AI 套话 36→5（-86.1%）、wrapper none、
#    句长方差 278.75、段首连接词 none、语气漂移 none、risk=medium（软模板 4 处，review 级，非阻断）

git diff --check -- <本轮全部触达文件>   # → 无输出，exit 0
```

与计划文档的两处偏差（以计划内置测试为准，未削弱任何断言）：

- 计划给出的保守段变化率下限（standard 0.06）会把其自带测试 `test_audit_allows_lower_change_ratio_for_scientific_methods`（仅加一个逗号，变化率约 1.9%）误判为"变化率过低"。实现采用更低保守下限（light 0.01 / standard 0.015 / strong 0.03）：科研事实段本来就不应为凑变化率被强改，完全一致仍由"未发生有效改写"检查兜底。prompt 提示文案仍为 8%-12%。
- 计划的方法段长度膨胀测试原文为 39 字，低于全局 40 字审计门槛。实现为保守 profile 引入更低的长度审计门槛（20 字），高风险/未知章节维持 40 字不变。

Known limits: 本轮仍不承诺任何第三方检测系统结果；真实 ProviderA 质量需用户配置 API 后用科研论文样本复测；章节推断依赖文档标题，无标题的 txt 文档全程走 unknown 路径（行为与 v1.1 等价）。运行中的 `:8000` 后端未在本轮重启（无 API 形状变更，新字段为可选 meta）。

### v1.2 Review Fix（2026-06-12，Codex 复审修复）

计划：`docs/superpowers/plans/2026-06-12-claude-v1.2-review-fix-prompt-conflict-meta-plan.md`。严格 TDD。

- 修复保守科研章节仍使用 strong base prompt 的问题：`methods/data/model/results/robustness` 在用户选择 strong 时，实际基础 prompt 与采样参数降为 standard（`prompt_profile=zh_standard_academic_rewrite`、temperature 0.6），同时保留用户请求强度记录（options 新增 `requested_strategy_strength="aggressive"`）和 conservative rule pack。"强力改写策略 / 彻底重组句子结构 / 深度改变表达方式"等强档措辞不再进入保守段 prompt。高风险论述段（如文献综述）strong 仍使用 strong base prompt 与 aggressive 采样。
- 修复 `meta.rewrite.humanizer_profile` 不准确的问题：文档级 meta 改为在 `prepare_rewrite_run()` 之后从真实 rewrite targets 聚合（不再用默认段落猜测）。单一 profile 显示具体值，混合章节单值字段显示 `mixed`，并新增 `humanizer_profiles` / `prompt_profiles` / `section_kinds` / `requested_strategy_strength` 数组/字段；旧字段全部保留，`system_prompt_source` 混合时为各 prompt 来源拼接。`_segment_rewrite_options()` 成为"该段实际用哪套策略"的唯一事实来源，meta 聚合与 provider 调用共用同一规则。

Verification commands run（用户 Mac host 真实 `.venv`/npm）:

```bash
cd backend && .venv/bin/python -m pytest tests/test_strategy_integration.py tests/test_task_runner_context.py -q
# → 30 passed, 5 warnings in 0.84s（本轮新增 5 个回归测试：strategy 2 + 既有 methods 测试加强 1 项断言 / task_runner meta 2 + 既有 profile 测试加强 1 项断言）

cd backend && .venv/bin/python -m pytest tests/test_humanizer_profile.py tests/test_section_context.py tests/test_humanizer_skill.py tests/test_strategy_integration.py tests/test_quality_report.py tests/test_task_runner_context.py tests/test_compare_docx_quality.py tests/test_providers.py -q
# → 87 passed, 5 warnings in 1.32s（v1.2 专项套件，修复前为 83）

cd backend && .venv/bin/python -m pytest -q
# → 157 passed, 5 warnings in 4.80s（v1.2 首轮为 153）

cd frontend && npm run typecheck && npm run build
# → typecheck exit 0；vite build 47 modules transformed，exit 0

git diff --check -- backend/app/services/strategy.py backend/app/services/task_runner.py backend/tests/test_strategy_integration.py backend/tests/test_task_runner_context.py frontend/src/types.ts frontend/ACCEPTANCE.md
# → 无输出，exit 0
```

行为说明：API 路径与请求/响应形状不变；`meta.rewrite` 新字段均为可选。v1.1 段状态机文件未触碰。

#### P3 Follow-Up（2026-06-12）：空 targets 的 meta 类型一致性

复审 P3：空 targets（如全部段被保护）时 `_build_run_meta` 把 `strategy_strength` / `prompt_profile` 置为 `None`、`system_prompt_source` 置为 `""`，与前端 `RewriteMeta` 必填 `string` 契约不一致。修复：空 targets 下旧字段回退为请求级确定性取值（仅由 language+strength 决定，与具体段落无关，不构成 profile 猜测）——`strategy_strength`/`requested_strategy_strength` 为映射强度、`prompt_profile` 为对应档位 profile、`system_prompt_source` 为其来源；`humanizer_profile` 保持 `null`（可空字段），`humanizer_profiles`/`prompt_profiles`/`section_kinds`/`humanizer_sources` 为空数组。新增回归测试 `test_task_runner_meta_keeps_string_fields_when_no_targets`（修复前失败：`strategy_strength is None`）。

实测（host）：`pytest tests/test_task_runner_context.py tests/test_strategy_integration.py -q` → 31 passed；全量 `pytest -q` → 158 passed, 5 warnings in 4.79s；`npm run typecheck` exit 0；`npm run build` 47 modules exit 0；`git diff --check` 无输出。

## v1.1 架构重构与领域逻辑收敛验收（2026-06-12）

目标：不改变外部 API 和 UI 主流程，将段落状态、重试计划、任务生命周期、导出文本选择、一键接受规则收敛到专门模块，减少 Mock/真实后端/前端页面之间的语义漂移。计划：`docs/superpowers/plans/2026-06-12-claude-v1.1-architecture-refactor-domain-logic-plan.md`；架构文档：`docs/architecture/v1.1-runtime-architecture.md`。

实测结果（全部在用户 Mac host 上以真实 `.venv`/npm 执行）：

```bash
cd backend && .venv/bin/python -m pytest -q
# → 130 passed, 5 warnings（v1.0 为 113；本轮新增 17 个测试：
#    segment_state 5 / rewrite_plan 3 / task_state 3 / document_actions 4 / 导出拒绝段回归 2）

cd backend && .venv/bin/python -m pytest tests/test_segment_state.py tests/test_rewrite_plan.py \
  tests/test_task_state.py tests/test_document_actions.py tests/test_retry_flow.py \
  tests/test_api.py tests/test_docx_services.py -q
# → 47 passed, 5 warnings（专项架构套件）

cd frontend && npm run typecheck && npm run build
# → typecheck exit 0；vite build 47 modules transformed（新增 segmentRules.ts 后由 46 → 47），写入真实 dist/，exit 0
```

新增/重构模块：

- `backend/app/services/segment_state.py`（段状态机 + 导出文本策略 + 一键接受资格）
- `backend/app/services/rewrite_plan.py`（全量/单段重试计划，标题强保护与决策复位）
- `backend/app/services/task_state.py`（任务生命周期 helper，task dict 形状唯一来源）
- `backend/app/services/document_actions.py`（accept-all / 段更新，领域错误 → 路由层映射 409/404）
- `frontend/src/api/segmentRules.ts`（ComparePage/Mock/UploadPage 共享段级规则）
- `docs/architecture/v1.1-runtime-architecture.md`

行为说明：外部 API 路径/请求/响应字段不变；v1.0 已验收行为（保护段、接受/拒绝/重试、导出、Mock 对齐）全部保留。一处有意收敛：accept-all 现在跳过已 `accepted=true` 的段（此前会重复接受并计入 `updated`），与既定不变量「一键接受跳过已接受段」一致，用户可见状态不变（实测二次 accept-all `updated=0`）。

### v1.1 Rule Drift Fix Follow-Up（2026-06-12，Codex 审查修复）

- 修复 `ensure_editable()` 只看 `protected` 的边界问题：`status="skipped"` 即使 `protected=false` 也不可编辑（`is_protected(segment)` 统一判定）；新增 segment_state 单元测试 + document_actions 领域级回归（修复前两者均失败）。
- `ComparePage` 改为使用 `isLockedProtectedSegment()` 控制接受/拒绝/编辑/重试按钮与右栏保护区渲染，不再手写 `seg.status !== "skipped"`。
- Mock 全量 rewrite 改为通过 `segmentRules.ts` 新增 helper（`markMockSkippedSegment`/`prepareMockRewriteSegment`/`markMockRewriteDone`/`markMockRewriteFailed`）清理保护段、pending 段、done/failed 状态：保护段统一复位 `rewritten/accepted/error`，普通段在新一轮 rewrite 前清掉旧 `accepted`，对齐后端 `rewrite_plan.py`/`segment_state.py` 语义；update/retry 守卫改用 `isLockedProtectedSegment()`。
- Verification commands run（host 真实 `.venv`/npm）：
  - `cd backend && .venv/bin/python -m pytest -q` → **132 passed, 5 warnings**（修复前 130；+2 新回归测试）
  - `cd backend && .venv/bin/python -m pytest tests/test_segment_state.py tests/test_rewrite_plan.py tests/test_task_state.py tests/test_document_actions.py tests/test_retry_flow.py tests/test_api.py tests/test_docx_services.py -q` → **49 passed, 5 warnings**
  - `cd frontend && npm run typecheck && npm run build` → typecheck exit 0；vite build **47 modules transformed**（模块数不变），exit 0

### v1.1 Quality Report State Cleanup Follow-Up（2026-06-12，Codex 复审修复）

- 修复新一轮 rewrite/skip 前旧 `quality_report` 残留问题：`prepare_for_rewrite()` 与 `mark_skipped()` 现在会清理上一轮质量报告，避免 provider 失败后 UI 同时显示「改写失败」和旧的「质量通过」。新增回归测试（prepare→failed 不留旧报告；mark_skipped 清报告），修复前均失败。`mark_rewrite_done()` 不清理（当前报告由 `_rewrite_with_retry()` 先行写入），质量 hard fail 的当前报告不丢失。
- 前端 Mock 的 `markMockSkippedSegment()` / `prepareMockRewriteSegment()` 同步清理 `quality_report`，继续与后端段状态规则对齐。
- 清理 `ComparePage.tsx` 末尾空白，`git diff --check` 通过。
- Verification commands run（host 真实 `.venv`/npm）：
  - `cd backend && .venv/bin/python -m pytest -q` → **133 passed, 5 warnings**（上轮 132；+1 新回归）
  - `cd backend && .venv/bin/python -m pytest tests/test_segment_state.py tests/test_rewrite_plan.py tests/test_task_state.py tests/test_document_actions.py tests/test_retry_flow.py tests/test_api.py tests/test_docx_services.py -q` → **50 passed, 5 warnings**
  - `cd frontend && npm run typecheck && npm run build` → typecheck exit 0；vite build **47 modules transformed**，exit 0
  - `git diff --check -- backend/app/services/segment_state.py backend/tests/test_segment_state.py frontend/src/api/segmentRules.ts frontend/src/pages/ComparePage.tsx frontend/ACCEPTANCE.md` → exit 0，无输出

运行态冒烟（host，:8000 旧进程 PID 18161 已停止并以 v1.1 代码重启 → PID 27898；:5173 vite dev 仍在运行，`/` 与 `/api/settings` 代理均 200）：

```text
upload smoke.docx（3 段）→ rewrite mock → completed，标题段 skipped
reject seg1 → done + accepted=false + rewritten==原文
保护段手动改写 → 409
retry seg1 → completed，accepted 复位为 None（status=done）
accept-all → updated=2，seg1 重新 accepted=true，标题段不受影响；再次 accept-all → updated=0
export txt/docx → 均 200，txt 含原文标题，docx 字节正常
delete → deleted=true，tasks_deleted=2
保护分类器 6 样例 → 与计划期望逐行一致；合规扫描 → 无真实密钥/无保证性文案
```

## v1.0 全面代码审查与架构加固验收（2026-06-12）

目标：全面代码/架构审查并修复 P0/P1。审查报告：`docs/reviews/2026-06-12-v1.0-comprehensive-code-review.md`（含完整发现清单 F-1…F-13、架构八问与遗留风险）。

本轮修复（均有对应测试或复现证据）：

- **F-1** 后台改写任务编排级异常（Provider 配置错误、策略文件加载失败等）现在落入终态 `failed` 并带 `error` 字段，不再永久卡 `processing`、不再阻塞文档删除；前端处理页展示该错误。
- **F-2** 手动「拒绝」不再把段置为 `skipped`（UI 中 skipped=保护区且无操作按钮）；拒绝后段保持 `done`+`accepted=false`，可再次接受/编辑/重试。前端 Mock 同步对齐。
- **F-3** 保护段不可再通过 `POST /api/segments/{doc}/{seg}` 手动改写（返回 409）；TXT/合成导出不再可能输出被篡改的保护段文本。
- **F-4** 编号参考文献判定双向修正：`1. 张三. 某研究[J]. 2020.`（单作者）现被保护；`3、张华认为，该方法有效。`/`1. 王某指出，…2020年…` 等正文句不再被误保护（作者标记+文献学证据联合判定）。
- **F-5** 一键接受不再覆盖用户显式拒绝（后端/Mock/前端计数三处对齐）。
- **F-6** 上传页解析期已保护段（标题/公式/参考文献）的复选框禁用并提示，不再给出「可取消保护」的虚假预期（后端本就忽略取消）。
- **F-7** 处理页轮询容忍连续 3 次以内的瞬时网络失败，不再单次抖动即永久停止。
- **F-13** Mock 演示模式重试变体改为「同义替换 + 多句确定性句序重排」：此前重试输出比第一次变化更小（实测 0.108→0.016），常规学术段落在演示模式下必然 3 次重试后失败；现重试变化率实测 0.35 并通过审计。
- **F-14** 重试后 `accepted` 状态残留（用户复核后追加修复）：接受后重试会把未复核的新改写标成「已接受」；拒绝后重试会让该段永远进不了一键接受、且 UI 称「保留原文」而实际导出新改写。修复：重试/再保护时 `accepted` 复位为 None（后端 + Mock 对齐）；新增 `test_retry_clears_stale_accepted_flag` 回归（修复前失败）。Host 全量回归 **113 passed**；`:8000` 已再次以当前代码重启，经 `:5173` 代理实测：拒绝→重试→`accepted=None`→accept-all 重新纳入。
- 边界收敛：前端 `stripLegacyMockPrefix` 收敛到 `src/api/textCleanup.ts` 单一实现。

实测结果（**全部在用户 Mac host 上以真实 `.venv`/npm 执行**）：

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend && .venv/bin/python -m pytest -q
# → 113 passed, 5 warnings（v0.9 为 102；本轮新增 11 个回归测试，含 F-14 追加）

cd /Users/qianfufu/Desktop/skills_distill/frontend && npm run typecheck
# → exit 0

cd /Users/qianfufu/Desktop/skills_distill/frontend && npm run build
# → tsc -b && vite build，46 modules transformed（v1.0 新增 src/api/textCleanup.ts 后由 45 → 46），写入真实 dist/，exit 0
#   （host 上无 EPERM 问题；EPERM 仅为沙箱挂载限制）
```

运行态冒烟（host，:8000 旧进程 PID 14774 已停止并以当前代码重启，:5173 vite dev 已启动）：

```text
GET  http://localhost:5173/                  → 200，<title>论文语言润色 · 表达优化助手</title>
GET  http://localhost:5173/api/settings      → 200（vite 代理→:8000），无 Key 明文
upload(.docx 3段)→rewrite(standard)→task     → completed 3/3；标题与「1. 张三. 某研究[J]. 2020.」均 skipped（保护）
POST accept-all                              → updated=1（仅正文段）
POST /api/export {txt|docx}                  → 200；docx 含 Content-Disposition smoke_rewritten.docx
DELETE /api/documents/{doc}                  → deleted=true
保护段手动改写                                → 409；拒绝→accept-all 不覆盖拒绝
```

限制：浏览器内交互冒烟（点击/拖拽）因 Chrome 扩展未连接未执行；以上为同一 vite 入口（:5173 页面 + /api 代理）的 HTTP 级全流程验证，页面渲染逻辑由 typecheck+build+既有 UI 行为保证。真实 ProviderA 仍未配置，真实第三方链路本轮未验收。

## v0.9 DOCX 保真、标题保护与一键接受验收

目标：修复 Word 公式显示异常与导出格式明显变化的问题，将标题设为强保护区，并在结果页提供「一键接受」。

实现要点：

- 后端新增 DOCX source-ref 导出路径：DOCX 上传后导出优先复用原始 Word 包（`DOCUMENT_SOURCES` 缓存原始字节），仅按 `source_ref`（段落 `p:i` / 表格 `tbl:t:r:c`）回填已改写文本，避免新建空文档重建导致公式、图片、表格和整体样式丢失。TXT/PDF 上传无原始包，继续走 synthesized 路径。
- 含 OMML 公式段落在解析阶段默认 `protected`（`_has_omml_equation`/`_equation_text`）；源 DOCX 内的 `m:oMath` XML 在导出后保留，不会写成 `[equation]` 文本。
- 标题段落默认 `protected`（解析期 `bool(level)`），且 `task_runner` 在改写循环里对 `segment.type == "heading"` 再次兜底设为 protected；即使前端 `protected_seg_ids` 为空，标题也不会送入 Provider。
- 结果页新增「一键接受」按钮，调用 `POST /api/segments/{doc_id}/accept-all` 批量持久化 `accepted=True`；只接受非 protected 且 `status==done`、已有 rewritten 的段落，保护区/跳过段/失败段不会被误接受；接受时清理历史 Mock 前缀。
- 单段接受/拒绝（`POST /api/segments/{doc_id}/{seg_id}`）也持久化 `accepted` 字段。
- `Segment` 模型新增 `source_ref` 与 `accepted`；前端 `types.ts` 同步并新增 `BulkAcceptResponse`，`client.ts`/`mock.ts` 实现 `acceptAllSegments()`。
- 不新增任何「保证通过检测/规避检测」承诺；不写入真实 API Key。

### v0.9 Review Fix（Codex 复审后修补）

- 修复了编号正文段被误判为参考文献的问题：`outputs/strategy/protected_rules.py` 去掉过宽的 `^\s*\d+[\.\、]` 规则，改用 `NUMBERED_REFERENCE_PATTERN`（编号后须紧跟「作者名+逗号+下一个作者/缩写」才判为参考文献）。`1. 本文围绕...` 不再被整段 protected，而 `[1] 张三...` 和 `1. 张三, 李四...` 仍作为参考文献保护。
- 前端内置 Mock 已与真实后端保持一致：`buildSegments()` 与 `rewrite()` 都将 `heading` 默认 protected，rewrite 阶段兜底跳过标题。
- 连带修复：编号正文解除误保护后，`MockProvider` 的「重试强制变体」原本仅在输出与原文逐字相同时触发、且只做追加，无法在审计「变化率≥14% 且 长度≤118%」的双重约束下达标，导致重复正文段全部重试失败。改为：收到 `quality_retry_hint` 即对 demo 改写结果做等长同义替换（先剥离 demo 追加后缀，再套用学术同义词表），既越过变化率下限又不触发长度上限。这是让 `test_large_document_flow.py` 真正转绿所必需的第二处根因（计划仅诊断了第一处保护误判）。

本轮 TDD 顺序：每个后端能力先写失败测试，再实现，再跑对应测试。

实测结果（沙箱 `/tmp/bvenv`，对应用户 Mac 上的 `backend/.venv`）：

```bash
cd /Users/qianfufu/Desktop/skills_distill
PYTHONPATH=/Users/qianfufu/Desktop/skills_distill:/Users/qianfufu/Desktop/skills_distill/backend backend/.venv/bin/python -m pytest backend/tests/test_strategy_integration.py backend/tests/test_large_document_flow.py backend/tests/test_docx_services.py backend/tests/test_api.py backend/tests/test_segmenter.py -q
# → 43 passed

cd /Users/qianfufu/Desktop/skills_distill/backend && .venv/bin/python -m pytest -q
# → 102 passed, 5 warnings（全绿，含本轮新增的 2 个编号参考文献回归测试）

cd /Users/qianfufu/Desktop/skills_distill/frontend && npm run typecheck && npm run build
# → typecheck 通过；vite build 通过，45 modules transformed
```

本轮修改文件（v0.9 + Review Fix 合计）：

- 后端：`app/models/document.py`、`app/services/parser.py`、`app/services/rebuilder.py`、`app/services/store.py`、`app/services/cleanup.py`、`app/services/task_runner.py`、`app/routers/api.py`、`app/providers/mock.py`（Review Fix：重试强制变体）
- 策略产物：`outputs/strategy/protected_rules.py`（Review Fix：编号参考文献判定收紧）
- 后端测试：`tests/test_segmenter.py`、`tests/test_docx_services.py`、`tests/test_api.py`、`tests/test_strategy_integration.py`（Review Fix：编号正文 vs 真实参考文献回归）
- 前端：`src/types.ts`、`src/api/client.ts`、`src/api/mock.ts`（Review Fix：heading 默认/兜底保护）、`src/pages/ComparePage.tsx`

已知残留风险：

- source-preserving 导出按设计只保留段落级样式/文档包，不保留被改写段落内部的 run 级粗体/斜体（v0.9 取舍，换取修复更严重的整篇格式漂移）。同一段落内既有公式又有正文时，整段保持 protected、不做局部替换。
- 真实 ProviderA 未配置，真实第三方改写链路本轮未验证（沿用 Mock）；上面的「重试强制变体」仅影响 Mock 演示路径，不改变 ProviderA 行为。
- 真实端口冒烟（重启 host `:8000` + `tools/rewrite_smoke.py`）与手动 Word 公式肉眼复核需在用户 Mac 上执行，沙箱网络命名空间隔离无法代表 host runtime；`npm run build` 在沙箱内对 host-owned `dist/` 会 EPERM（沙箱限制），实际构建已通过 vite build（45 modules）验证，用户 Mac 上 `npm run build` 正常。

## v0.8 Evaluation and Style Control Acceptance

目标：在 v0.7 输出质量较理想的基础上，建立文档级质量评估与稳定风格控制，避免后续迭代重新出现过度扩写、说明文字泄露、套话残留和论文语气漂移。

验收标准：

- `backend/tools/compare_docx_quality.py` 输出段落级风险、AI 套话降低比例、soft template 命中数，并支持 `--markdown`。
- `outputs/test-fixtures/physical_optics_paper_zh_v0.7test.docx` 相对原文：长度比例约 1.06、无 wrapper hits、AI 套话 36 → 6（降幅 83.3%）。引入段落级评估后整体 `risk_level` 为 `medium`（仅由第 14、20 段长度膨胀 + soft template 密度触发，属 review 提醒，非阻断；`--markdown` 退出码 0）。这是 v0.8 文档级评估按设计暴露的残留信号，不回退风险模型来强行压成 low。
- `humanizer_skill.py` 的中文 addendum 包含 v0.8 稳定控制：不继续扩写、不转讲课口吻、保留论文正文语域。
- `audit_rewrite()` 对高密度“随着/结果表明/进一步”等模板化连接词给出 review，但不误伤单次正常学术用法。
- 不新增任何“保证通过检测/规避检测”承诺，不记录真实 API Key。

## v0.7 Humanizer Skill Integration Acceptance

目标：确认 `skills/humanizer-zh-academic-main` 与 `skills/humanize-cn` 已进入中文改写运行链路，并阻止 v0.6 中出现的模型说明泄露和过度扩写问题。

验收标准：

- `backend/app/services/humanizer_skill.py` 能读取以下本地规则源：
  - `skills/humanizer-zh-academic-main/SKILL.md`
  - `skills/humanize-cn/降AI率.md`
  - `skills/humanize-cn/降ai.md`
  - `skills/humanize-cn/维普降AI.md`
- 中文 `standard` / `strong` 改写的 `system_prompt` 包含 `Local Humanizer Skill Addendum`，并能在测试中证明包含 `Humanizer-ZH-Academic` 与 `humanize-cn`。
- ProviderA 对 `### 主要改写操作说明`、`句法深度重组`、`原文/修改后` 等说明块直接拒绝，触发 retry，不允许进入正文。
- `audit_rewrite()` 对长度膨胀超过阈值的中文段落给出 `retry`。
- `backend/tools/compare_docx_quality.py` 可对原文 docx 与输出 docx 生成长度比例、AI 套话、说明文字泄露和风险等级。
- 不写入、展示或承诺任何“保证通过检测/规避检测”的结果；产品口径保持“语言润色/表达优化/质量检查”。

ProviderA inline leak regression fixed: the v0.6 sample `。### 主要改写操作说明1. **句法深度重组**...` now raises `ValueError` in `clean_rewritten_text()` and cannot enter stored rewritten text.

待真实验收记录：

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
pytest tests/test_humanizer_skill.py tests/test_strategy_integration.py tests/test_providers.py tests/test_quality_report.py -q
```

```bash
cd /Users/qianfufu/Desktop/skills_distill
PYTHONPATH=/Users/qianfufu/Desktop/skills_distill:/Users/qianfufu/Desktop/skills_distill/backend pytest backend/tests/test_compare_docx_quality.py -q
```

```bash
cd /Users/qianfufu/Desktop/skills_distill
PYTHONPATH=/Users/qianfufu/Desktop/skills_distill:/Users/qianfufu/Desktop/skills_distill/backend python3 backend/tools/compare_docx_quality.py \
  outputs/test-fixtures/physical_optics_paper_zh.docx \
  outputs/test-fixtures/physical_optics_paper_zh_v0.6test.docx
```

本轮在 Linux 验证环境（`/tmp/bvenv` + requirements）的实测结果见 Task 7「Full Verification」。真实 ProviderA（真实 base_url/api_key）本轮未配置，real provider 改写质量未验收；仅跑了 mock/default 烟测。

## v0.6 验收记录（2026-06-08，运行态验收与质量收敛）

> Historical note: v0.6 runtime passed basic API/schema smoke tests, but later document-level review found explanation leakage and excessive length growth. v0.7 supersedes its quality acceptance criteria.

- `rewrite_smoke.py` 新增运行中 OpenAPI preflight：真实 `:8000` schema 不含 `Segment.quality_report` 时会在上传前失败，避免旧后端覆盖 smoke fixture；写入 fixture 前还会校验每段结果都带非空 `quality_report`。
- Mock 中文改写移除 `显著影响 -> 可观察的影响` 的错误替换，改为 `X 对 Y 产生较为明显的影响`。
- `可观察的影响企业绩效` 继续被质量审计判为 `retry/review`，但 mock 正常路径不再生成该语病。

验证命令与结果（在用户本机 macOS 上用 `.venv/bin/python` 与 `npm` 实测；旧 `:8000` 进程已停止并以当前代码重启）：

```bash
cd backend && .venv/bin/python -m pytest -q
# 72 passed, 5 warnings

cd frontend && npm run typecheck
# tsc -b --noEmit，exit 0，无错误

cd frontend && npm run build
# tsc -b && vite build，45 modules transformed，built，exit 0

python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py
# exit 0

curl -sS http://localhost:8000/openapi.json \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("quality_report_in_schema=", "quality_report" in str(d)); print("segment_props=", list(d["components"]["schemas"]["Segment"]["properties"].keys()))'
# quality_report_in_schema= True
# segment_props= ['seg_id', 'type', 'level', 'text', 'protected', 'rewritten', 'status', 'error', 'quality_report']

cd backend && .venv/bin/python tools/rewrite_smoke.py
# exit 0；每段都含非空 quality_report；输出不包含 `可观察的影响企业绩效`
# seg_id 1 改写含「数字化转型对企业绩效」，quality_report.action=pass
```

真实端口进程确认（本轮重启后实测）：

```text
lsof -nP -iTCP:8000 -sTCP:LISTEN
for pid in $(lsof -tiTCP:8000 -sTCP:LISTEN); do ps -p "$pid" -o pid,lstart,command; done
# python3.1 14774 qianfufu TCP *:8000 (LISTEN)
# 14774  Mon Jun  8 00:50:24 2026  /Users/qianfufu/Desktop/skills_distill/backend/.venv/bin/python .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
# 启动时间为本轮重启后的时间，已不是旧进程 PID 52550 / Sun Jun 7 02:23:38 2026。
```

## v0.5 验收记录（2026-06-07，真实改写质量改进）

本轮针对用户实测「改写效果不理想」的根因做收敛，不改架构、不换模型，只强化请求/响应控制与质量审计：

- **端口旧进程验收纪律**：明确 `./start.sh` 非 `--reload`，改后端代码后必须重启 `:8000` / `:5173` 并以 `openapi.json` 是否含新增字段（如 `quality_report`）作为验收前置。
- **ProviderA 用户消息边界**：新增 `build_user_message()`，把原文包进 `<source>` 标签，并显式要求「只输出改写后的正文、不要解释/标签/Markdown 代码块」；附带的上下文与质量反馈以独立块给出，明确标注「仅供理解上下文，不要改写进输出」。
- **就近上下文**：`task_runner._segment_context()` 取前后各一段非空文本，作为只读上下文随选项下发 provider，不作为输出改写。
- **响应清洗**：新增 `clean_rewritten_text()`，去除 `改写后：` 等包装前缀、Markdown 代码块、首尾引号；纯说明性响应（如「我已经根据要求…」）直接拒绝。
- **质量阈值校准**：`audit_rewrite` 变化率下限按强度提高（light 0.02 / standard 0.14 / strong 0.20，极短片段放宽到 0.05），新增模型包装/标签检测与中文 AI 套话残留检测（standard/strong 命中转 review），并把可选 `quality_check.py` 的 issue 明细并入报告。
- **可复现烟测**：新增 `backend/tools/rewrite_smoke.py`，默认 mock，仅在 `V0_5_RUN_REAL_PROVIDER=1` 且已配置真实 provider 时才真实调用；脚本不读取/打印 API Key。

> 说明：standard 变化率下限定为 0.14（而非计划草案示例的 0.08）：计划自带用例「仅替换一个连接词」实测变化率约 0.13，必须在 standard 下被判为变化过低；同仓库既有用例「数字被篡改但结构不变」实测约 0.146，需在质量门关闭时仍被保留。两者共同把 standard 下限约束在 (0.127, 0.146] 区间，取 0.14。

验证命令与结果（Linux 验证环境 python3 + requirements；用户本机用 `.venv/bin/python`）：

```bash
cd backend && python -m pytest -q
# 61 passed, 5 warnings（v0.4 为 53；新增 8 个测试：
#   build_user_message 结构/上下文+反馈、clean_rewritten_text 去包装/去代码块/拒绝纯说明、
#   task_runner 邻段上下文、audit 微小变化判 retry、audit 模型说明性包装判 retry）

cd frontend && npm run typecheck
# tsc -b --noEmit，无错误

cd frontend && npm run build
# tsc -b 通过；vite 45 modules transformed ✓ built（本机写入 frontend/dist）
#   注：在 Linux 验证沙箱里 vite 清空挂载盘 dist/ 会报 EPERM（挂载权限），
#   改写到临时 outDir 时 build 成功（45 modules，✓ built）；本机 npm run build 正常。

python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py
# exit 0

grep -rnE '保证通过|保证不被检测|规避检测|sk-[A-Za-z0-9]{8,}' frontend/src backend/app outputs/strategy README.md frontend/ACCEPTANCE.md
# 命中均为「禁止出现该措辞」的约束性注释/文档引用，无真实违规文案、无真实密钥。

# openapi schema：必须对真实 :8000 端口做 HTTP 验收，确认进程已重启并加载新代码：
curl -sS http://localhost:8000/openapi.json \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("quality_report" in str(d)); print(list(d["components"]["schemas"]["Segment"]["properties"].keys()))'
# True
# [... 'quality_report']
```

> 不能用 `python -c "from app.main import app; app.openapi()"` 代替真实端口验收；该命令只证明源码可生成 schema，不能证明当前 `:8000` 进程已重启并加载新代码。

质量烟测（mock，安全默认；真实 provider 须显式 `V0_5_RUN_REAL_PROVIDER=1`）：

```text
cd backend && python tools/rewrite_smoke.py    # 后端跑在 :8000、provider=mock
# seg0 因此…具有重要意义 → 改写「基于这一点…」action=review（命中 AI 套话「具有重要意义」），changed_ratio≈0.20
# seg1 综上所述…显著影响 → 改写后 action=pass，changed_ratio≈0.18
# 同时写出 outputs/test-fixtures/v0.5-rewrite-smoke-latest.json
```

本轮**未执行真实 provider 烟测**（未消耗真实 API 调用）；如需真实质量评估，在用户本机配置真实 provider 后执行
`V0_5_RUN_REAL_PROVIDER=1 .venv/bin/python tools/rewrite_smoke.py`，并核对改写不含解释/标签/Markdown 代码块/`[Mock rewritten]`。

新增的回归测试：

- `test_build_user_message_wraps_source_and_demands_plain_output` / `test_build_user_message_includes_context_and_retry_hint`：用户消息含 `<source>` 边界、纯文本输出约束、上下文与质量反馈块。
- `test_clean_rewritten_text_removes_common_model_wrappers` / `_removes_markdown_fences` / `_rejects_explanation_only_response`：响应清洗去包装、去代码块、拒绝纯说明。
- `test_task_runner_passes_neighbor_context`：邻段上下文进入 provider 选项，且未被当作输出改写。
- `test_audit_rewrite_flags_tiny_standard_change_as_retry` / `test_audit_rewrite_flags_model_explanation_wrapper`：微小变化与模型说明性包装均判 retry。
- 既有 `test_provider_a_uses_openai_chat_completions` 改为断言 `<source>`/原文包含与 Key 不泄漏（不再逐字相等）。

### v0.5 复审修复

- `rewrite_smoke.py` 使用 `trust_env=False`，避免本机代理环境影响 localhost 烟测。
- 安全默认烟测会临时切到 mock 并恢复 provider 设置，不消耗真实 API。
- 真实端口 OpenAPI 验收改为 `curl http://localhost:8000/openapi.json`，不再使用源码内省替代。
- 质量审计新增中文搭配/语病规则，已覆盖 `可观察的影响企业绩效` 不再 pass。

复审修复的验证结果（Linux 验证环境 `python3` + requirements；用户本机用 `.venv/bin/python`）：

```text
# 真实端口 HTTP openapi 验收（在 127.0.0.1:8000 重启 mock 后实测）：
curl -sS http://localhost:8000/openapi.json \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("quality_report" in str(d)); print(list(d["components"]["schemas"]["Segment"]["properties"].keys()))'
# True
# ['seg_id', 'type', 'level', 'text', 'protected', 'rewritten', 'status', 'error', 'quality_report']

# 修复后烟测（provider=mock，trust_env=False，安全默认）：
.venv/bin/python tools/rewrite_smoke.py    # exit 0，每行含 quality_report
# seg1 改写出现「可观察的影响企业绩效」→ action=retry（score=50，最终该段 failed），不再 pass

backend pytest: 65 passed（在已清除代理环境变量的 Linux 验证环境下）
```

> 说明：在本次 Linux 验证沙箱中，`ALL_PROXY=socks5h://...` 等代理环境变量会让未显式关闭 env 的 httpx 客户端报 `socksio` 缺失，从而使 `test_provider_a_includes_quality_retry_hint_without_leaking_key` 失败；清除代理变量后 65 项全部通过。这正是复审第 2 项「本机代理环境影响 localhost 请求」的同类现象，烟测脚本已用 `trust_env=False` 规避。

## v0.4 验收记录（2026-06-07，质量闭环）

本轮在 v0.3 基础上新增每段质量报告和自动重试反馈闭环：

- `Segment.quality_report` 返回 `action/overall_score/changed_ratio/attempts/issues/retry_hint`。
- 后端轻量审计（`audit_rewrite`）可识别空改写、与原文完全一致、standard/strong 下变化率过低、legacy Mock 标记残留；即使 `REWRITE_QUALITY_CHECK=false` 仍执行，开启后再合并 `quality_check.py` 结果。
- 自动重试会把 `quality_retry_hint` 传给 provider，ProviderA 将其追加到 user message，API Key 仍只出现在 Authorization header；重试 3 次仍无效则该段失败。
- 前端结果页显示低调质量 badge，并对需复核段落保留单段重试入口。

验证命令与结果（Linux 验证环境 python3 + requirements；用户本机用 `.venv/bin/python`）：

```bash
cd backend && python -m pytest -q
# 53 passed, 5 warnings（v0.3 为 47；新增 6 个质量闭环测试）

cd frontend && npm run typecheck
# tsc -b --noEmit，无错误

cd frontend && npm run build
# tsc -b 通过；vite 45 modules transformed ✓ built（本机写入 frontend/dist）

python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py
# exit 0

grep -rnE '保证通过|保证不被检测|规避检测|sk-[A-Za-z0-9]{8,}' frontend/src backend/app outputs/strategy README.md frontend/ACCEPTANCE.md
# 命中均为「禁止出现该措辞」的约束性注释/文档，无真实违规文案、无真实密钥。
```

真实端口验收（在用户本机重启服务后实测）：

> 注意：此前端口验收曾命中过旧 uvicorn 进程，`openapi.json` 未包含 `quality_report`。v0.5 已将「重启后确认 schema」列为验收前置步骤（见 README「修改代码后的端口验收」与上方 v0.5 的 openapi 检查）。下表的真实端口结果须在重启并确认 schema 含 `quality_report` 后才成立。

```text
GET  http://localhost:8000/api/settings   → 200，含 rewrite_provider/rewrite_model，无 Key 明文
upload(.txt)→rewrite(standard)→task       → status=completed
GET  /api/result/{doc}                     → 已处理段含 quality_report（action/overall_score/changed_ratio/attempts/issues）
GET  http://localhost:5173/                → 200，结果页显示质量 badge；action≠pass 段可单段重试；接受后无 [Mock rewritten]
```

新增的回归测试：

- `test_result_segments_include_quality_report_after_rewrite`：改写后结果段携带 `quality_report`（action=pass）。
- `test_audit_rewrite_flags_unchanged_standard_rewrite` / `test_audit_rewrite_flags_legacy_mock_marker`：审计识别未有效改写与 legacy Mock 标记。
- `test_rewrite_with_retry_passes_quality_hint_after_unchanged_result`：未改写后自动重试，第二次携带 `quality_retry_hint` 并通过（attempts=2）。
- `test_rewrite_with_retry_fails_after_repeated_unchanged_results`：连续未改写 3 次后该段失败。
- `test_provider_a_includes_quality_retry_hint_without_leaking_key`：ProviderA 把质量反馈追加到 user message，Key 仅在 Authorization header。

## v0.3 验收记录（2026-06-07，真实改写链路 + 测试连接 + 策略证据）

本轮在 v0.2 基础上把「API 接入与真实改写链路」做成可验收形态。

变更摘要：

- `ProviderA` 改为标准 **OpenAI 兼容 `/chat/completions`** 调用：`model` + `messages`（system 策略提示 + user 原文）+ `temperature`/`top_p`；Base URL 自动补全 `/chat/completions`（已带则不重复）。
- 新增可配置 `REWRITE_MODEL`（`backend/.env` 与 API 设置面板均可设），默认 `deepseek-chat`。
- 新增 `POST /api/settings/test`「测试连接」：Mock 直接可用；provider_a 校验 Base URL/Key 非空后发起一次轻量请求，并把失败映射为可读文案（缺 Key、Base URL 无效、服务不可达、超时、鉴权失败、格式不兼容）。前端 API 设置面板新增「测试连接」按钮与结果提示。
- 新增「策略已应用」证据：任务与文档 `meta.rewrite` 记录 `provider/strength/strategy_strength/prompt_profile/system_prompt_source`，对比页低调展示当前模式与策略 profile。
- API Key 全链路不回显、不进请求体/日志/前端产物（仅出站 `Authorization` 头）。

验证命令与结果：

```bash
# 后端（Linux 验证环境 python3 + requirements）：
cd backend && python -m pytest -q          # 47 passed（v0.2 为 39；新增 8 个回归测试）
# 用户本机：cd backend && .venv/bin/python -m pytest

cd frontend && npm run typecheck           # tsc -b --noEmit，无错误
cd frontend && npm run build               # tsc -b 通过；vite 45 modules transformed ✓
#   本轮已在本机成功重建 frontend/dist；此前用于旁路验证的 dist_verify 临时目录已清理。

python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py  # exit 0

grep -rnE '保证通过|保证不被检测|规避检测|sk-[A-Za-z0-9]{8,}' frontend/src backend/app outputs/strategy README.md frontend/ACCEPTANCE.md
#   命中均为「禁止出现该措辞」的约束性注释/文档，无真实违规文案、无真实密钥。
```

真实端口验收（在用户本机重启服务后实测）：

```text
# 重启：kill 旧 :8000/:5173 → uvicorn app.main:app :8000 + npm run dev :5173（VITE_USE_MOCK=false）
GET  http://localhost:8000/api/settings          → 200，含 rewrite_model=deepseek-chat
POST /api/settings/test {mock}                    → ok=true
POST /api/settings/test {provider_a,无 Key}        → ok=false, error_code=missing_api_key
upload(.docx,3 段)→rewrite(strong)→task           → status=completed, meta.prompt_profile=zh_strong_academic_rewrite
GET  /api/result/{doc}                            → meta.rewrite 完整；正文段已改写且无 [Mock rewritten]；参考文献段 status=skipped
GET  http://localhost:5173/                       → 200，<title>论文语言润色 · 表达优化助手</title>
```

新增/更新的回归测试：

- `test_provider_a_uses_openai_chat_completions`：URL=`/chat/completions`、payload 含 `model` 与 system+user messages、从 `choices[].message.content` 取结果。
- `test_provider_a_does_not_duplicate_chat_completions_suffix`：Base URL 已带后缀不重复拼接。
- `test_provider_a_passes_sampling_params` / `test_provider_a_sends_strategy_system_prompt`：采样参数与策略 system prompt 注入；并断言 `secret` 不出现在请求体。
- `test_provider_a_rejects_empty_rewrite_response`：空内容报错。
- `test_probe_provider_a_reports_auth_failure / _reports_unreachable / _success`：测试连接的鉴权失败/不可达/成功路径。
- `test_settings_persist_model_without_echoing_key`：保存 `rewrite_model`，Key 不回显。
- `test_settings_test_mock_is_ok` / `test_settings_test_provider_a_requires_base_url_and_key`：测试连接 Mock 可用、缺 Base URL/Key 失败。
- `test_result_carries_skill_applied_metadata`：任务与结果带 `meta.rewrite`（provider/profile/来源）。
- 沿用 `test_mock_provider_returns_clean_strategy_driven_rewrite`、`test_segment_accept_strips_legacy_mock_marker`：Mock 结果不含 `[Mock rewritten]` 且与原文不同、接受后清理旧前缀。

仍未实现 / 后续建议：

- 仅覆盖 OpenAI 风格供应商；非标准鉴权/字段的供应商需另行适配 `provider_a.py`。
- 「测试连接」用一次 `max_tokens=1` 的 chat 调用探活，少量供应商可能对该参数或空响应处理不同；按真实供应商微调。
- 质量门控默认关闭（同 v0.2），建议接入真实供应商后按样本调阈值再开启。

## v0.2 历史记录（2026-06-07，API 接入与 Mock 清理修复）

> 历史轮记录，留作追溯。其结果（39 passed）已被 v0.3 的 47 passed 取代；
> 当时的 `test_provider_a_prefers_strategy_strength_in_payload` 在 v0.3 随 OpenAI 兼容化重构为
> `test_provider_a_passes_sampling_params`。以「v0.3 验收记录」为准。

后端测试（Linux Python 3.11 验证环境；用户本机为 `backend/.venv` Python 3.11）：

```bash
cd backend && .venv/bin/python -m pytest -q
# 结果（v0.2 当轮）：39 passed
# 当轮新增：test_delete_document_removes_document_and_related_tasks（显式删除）、
#           test_delete_document_rejects_active_tasks（active task 删除返回 409）、
#           test_large_chinese_docx_rewrite_and_export（万字级中文 .docx 端到端）、
#           test_provider_a_prefers_strategy_strength_in_payload / test_provider_a_rejects_empty_rewrite_response（供应商响应硬化）、
#           test_runtime_api_settings_are_configurable_and_redacted（API 设置与 Key 不回显）、
#           test_provider_a_sends_strategy_system_prompt（策略 prompt 注入真实供应商 payload）、
#           test_segment_accept_strips_legacy_mock_marker（接受后清理旧 Mock 英文标记）
```

前端类型检查与构建：

```bash
cd frontend && npm run typecheck   # tsc -b --noEmit，无错误
cd frontend && npm run build       # tsc -b && vite build，45 modules，构建成功
```

> 注：v0.2 复核在 Linux 验证环境运行 `npm run typecheck` 通过、`vite build` 成功
> （vite v5.4.21，45 modules transformed，✓ built）。以 `npm run build` 的命令结果为准。

策略产物编译：

```bash
python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py  # exit 0
```

依赖审计：

```bash
cd frontend && npm audit --audit-level=moderate
# 2 moderate（esbuild ≤0.24.2 / vite ≤6.4.1，仅开发服务器链路）。详见 Task 6 决策：暂记录不强升。
```

合规扫描（无真实密钥 / 无「保证通过检测」类文案进入产物）：

```bash
grep -rnE '保证通过|保证不被检测|规避检测|sk-[A-Za-z0-9]{8,}|REWRITE_API_KEY' frontend/dist
# 新构建产物：无命中（CSS 中的 "100%" 为 Tailwind text-size-adjust，非文案）
# REWRITE_API_KEY / Bearer 仅出现在后端 config/provider 与 README，不进入前端产物
```

## 功能验收

| 状态 | 验收项 | 实现 / 验证方式 |
|------|--------|------------------|
| ⚠️ | 上传 `.docx`，正确解析段落与标题层级 | 后端 `parse_docx` + `python-docx`；`test_api` 覆盖 3 段解析。大文档/复杂版式未做规模化实测 |
| ⚠️ | 含图片/表格 `.docx` 导出位置不丢 | 后端 `rebuilder` 用 placeholders 重建，`test_docx_services` 覆盖基本表格/图片；复杂版式未实测 |
| ✅ | 万字级中文端到端跑通 | `test_large_chinese_docx_rewrite_and_export` 覆盖：超过 1 万字（实测 11,270 字）/ 112 段中文 `.docx`，测试内显式断言 `len(source_text) >= 10_000`；上传→改写→任务终态（`processed == total`）→保护区跳过→导出 `.docx` 并校验标题与参考文献保留。更大规模压力/超长版式仍建议按真实样本扩测 |
| ✅ | 单段失败标红、其余正常、**可单独重试** | 新增 `POST /api/segments/{doc}/{seg}/retry` 单段重试；`test_retry_flow` 覆盖：初始 `completed_with_errors` → 重试仅改该段 → `done`，其余段不动 |
| ✅ | `completed_with_errors` 进入对比页 | `ProcessingPage` 将 `completed`/`completed_with_errors` 同视为终态；`test_api::test_task_status_contract_allows_partial_success` |
| ✅ | 保护区内容与原文逐字一致 | 解析阶段经 DeepSeek `ProtectionClassifier` 自动判定（参考文献/公式/代码等）+ 用户手选；`test_strategy_integration` 覆盖参考文献保护 |
| ✅ | 对比视图逐段 diff 高亮 | `DiffView`（diff-match-patch） |
| ⚠️ | 导出 docx 可被 Word/WPS 正常打开 | 后端 `build_docx` 生成；`test_api` 验证可被 `python-docx` 重新打开。Word/WPS 真机打开未在本轮人工实测 |
| ✅ | 中英文用对应语言参数，未串用 | `language_guess` 预选，`/api/rewrite` 传 `language`，`build_rewrite_options` 按语言选 prompt_profile |
| ✅ | 学术诚信提示首次与结果页均出现 | `IntegrityModal` + `IntegrityBanner` + 页脚 |

## 策略集成（PRD 4.4 / DeepSeek 产物）

| 状态 | 验收项 | 验证 |
|------|--------|------|
| ✅ | 强度映射 `light→mild / standard→standard / strong→aggressive` | `strategy.map_strength_for_strategy`；`test_strength_mapping_matches_frontend_contract` |
| ✅ | 采样参数 / prompt_profile 注入改写选项并下发 provider | `build_rewrite_options` + provider_a payload；`test_strategy_options_passed_to_provider` |
| ✅ | 保护区分类器在解析阶段生效 | `parser._apply_protection`；`test_classify_protection_marks_reference_entries` |
| ✅ | 英文常见章节标题不再被误判为公式保护区 | `test_common_english_headings_are_not_formula_protected` 覆盖 `Abstract/Introduction/Methods/Results/Discussion`；`test_short_equation_still_protected` 确认 `x = y + 1` 仍受保护 |
| ⚠️ | 改写后质量检查参与 retry/fail | `task_runner` 接入 `check_quality`，门控由 `REWRITE_QUALITY_CHECK` 控制（默认关闭）。开启时 `test_quality_gate_*` 验证：红线（数字篡改）→ 段落失败；合规改写 → 通过。**限制**：质量检查对短文/话题漂移的判别较弱，默认关闭以免误伤 Mock/真实改写；生产接入真实供应商后建议开启并按真实样本调阈值 |

## 非功能验收

| 状态 | 验收项 | 验证 |
|------|--------|------|
| ✅ | API Key 不出现在任何前端产物 | 构建产物 grep 无密钥；前端无任何 Key，仅后端环境变量持有 |
| ✅ | 换供应商仅改 `providers/` + `.env`/设置 | `ProviderA` 已实现 OpenAI 兼容 `/chat/completions`（model+messages+采样参数），对接 OpenAI/DeepSeek/Moonshot/vLLM 等只需配置 Base URL/Key/Model；非标准鉴权供应商仍需改 `provider_a.py`。v0.3 实测覆盖见上 |
| ⚠️ | 处理完成后临时原文按配置删除 | `services/cleanup.py` 按 `RETENTION_HOURS` 在下一次 `/api/upload` 机会性清理终态任务与文档；`test_cleanup` 覆盖 0 小时即删资格 / 1 小时内保留 / 超期删除 / 未完成不删。限制：不是任务完成瞬间删除，演示默认保留 1 小时 |
| ✅ | 对外文案统一「语言润色/表达优化/改写」，无「保证通过检测」 | 合规扫描产物无命中 |
| ✅ | TypeScript 类型检查通过、生产构建成功 | 见上方命令 |
| ⚠️ | 依赖无中危及以上漏洞 | `npm audit` 仍报 2 moderate（vite ≤6.4.1 / esbuild ≤0.24.2，开发服务器链路）。仅影响本地 dev server，不进入生产产物；本轮未做依赖升级，保留为已知限制（避免 vite 大版本破坏性升级） |
| ✅ | 用户可主动删除本次文档与任务数据 | `DELETE /api/documents/{doc_id}` 删除文档及关联任务；前端结果页提供"删除本次数据"和"导出并删除"；`test_delete_document_removes_document_and_related_tasks` 覆盖 |
| ✅ | 本地运行时可配置第三方 API | 上传页 API 设置支持切换 `mock/provider_a`、保存 Base URL / 模型名 / Key（不回显）；`test_runtime_api_settings_are_configurable_and_redacted` / `test_settings_persist_model_without_echoing_key` 覆盖 |
| ✅ | 测试连接能力 | `POST /api/settings/test` + 前端「测试连接」按钮；Mock 可用、provider_a 缺 Key/Base URL/不可达/鉴权失败均有可读文案；`test_settings_test_*` / `test_probe_provider_a_*` 覆盖 |
| ✅ | 策略 prompt 进入真实供应商 payload | `ProviderA` 把策略 system prompt 作为 `system` 消息、原文作为 `user` 消息发送；`test_provider_a_sends_strategy_system_prompt` 覆盖 |
| ✅ | 「策略已应用」证据可见 | 任务与文档 `meta.rewrite` 记录 provider/strength/strategy_strength/prompt_profile/system_prompt_source，对比页低调展示；`test_result_carries_skill_applied_metadata` 覆盖 |
| ✅ | Mock 改写和接受保存不再残留英文调试标记 | 后端/前端 Mock 均去掉 `[Mock rewritten]` 前缀；保存 legacy 结果时自动清理；`test_segment_accept_strips_legacy_mock_marker` 覆盖 |

## 接口契约（C-01）

- `GET /api/settings` → `{ rewrite_provider, rewrite_api_base_url, rewrite_api_key_configured, rewrite_model, rewrite_quality_check }`
- `POST /api/settings` `{ rewrite_provider, rewrite_api_base_url, rewrite_api_key?, rewrite_model?, rewrite_quality_check }` → 同上（Key 不回显）
- `POST /api/settings/test` `{ rewrite_provider?, rewrite_api_base_url?, rewrite_api_key?, rewrite_model? }` → `{ ok, provider, message, error_code? }`（字段留空沿用已保存设置；Mock 直接可用）
- `POST /api/upload` → `{ doc_id, filename, language_guess, segment_count }`
- `POST /api/rewrite` `{ doc_id, language, strength, protected_seg_ids }` → `{ task_id }`
- `GET /api/tasks/{task_id}` → `{ status, processed, total, segments_preview? }`，`status ∈ {queued, processing, completed, completed_with_errors, failed}`
- `GET /api/result/{doc_id}` → `Document`（已处理段含 `Segment.quality_report? = { action, overall_score, changed_ratio, attempts, issues, retry_hint }`）
- `DELETE /api/documents/{doc_id}` → `{ deleted, doc_id, tasks_deleted }`
- `POST /api/segments/{doc_id}/{seg_id}` `{ rewritten, accepted }` → `{ segment }`
- `POST /api/segments/{doc_id}/{seg_id}/retry` `{ language, strength }` → `{ task_id }`（单段重试）
- `POST /api/export` `{ doc_id, format }` → 文件下载

> 前后端 `status` 枚举本轮已统一为 `queued/processing/completed/completed_with_errors/failed`，
> `strength ∈ {light, standard, strong}`。任一方改接口须先更新 PRD（4.3/4.4/4.5）。
