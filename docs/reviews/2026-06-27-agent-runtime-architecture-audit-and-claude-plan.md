# Agent Runtime Architecture Audit and Claude Execution Plan

日期：2026-06-27

审计范围：后端 FastAPI 运行时、任务编排、Provider 接入、文档解析/导出、前端 API 契约、Mock/真实后端一致性、本地启动脚本、测试与依赖风险。

## 结论

当前仓库在本地单用户 Mock 模式下可以正常使用：后端测试、前端类型检查、生产构建、启动脚本、真实 HTTP 主流程 smoke 均通过。没有发现会阻断常规「上传 -> 改写 -> 对比 -> 导出 -> 删除」流程的 P0 问题。

但要把它交给 agent/Claude 长期维护或面向真实用户使用，仍有几类需要优先加固的问题：

- 同一文档可以同时启动多个 rewrite/retry 后台任务，任务会并发修改同一个内存 Document 对象，存在结果覆盖和状态漂移风险。
- 运行时 API Key 只能覆盖，不能显式清除；本地单用户问题不大，但不符合隐私/安全预期。
- OpenAPI 中很多端点没有 response_model，schema 对前端无法形成强约束，容易让 TypeScript 契约与真实响应漂移。
- 前端重试类型没有显式承载 style controls，当前依赖后端从 meta 继承 style_profile/change_density；raw custom style sample 不复用是安全设计，但 UI/契约不够清楚。
- Vite/esbuild 开发服务器链路存在 npm audit 风险，修复会涉及 Vite 大版本升级，不能盲跑 `npm audit fix --force`。
- 缺少固定的浏览器/端到端自动化 smoke，历史 ACCEPTANCE 里有人工或一次性记录，但没有稳定脚本保障。
- TXT 导出会丢弃表格单元格内容；如果用户上传含表格的 docx 后导出 txt，会出现内容缺失。
- 数据清理只在下一次上传时机会性触发，空闲时不会自动过期清理内存中的原文和源 DOCX bytes。

## 本轮验证

本轮没有修改业务代码，只新增本报告。

通过项：

- `cd backend && .venv/bin/python -m pytest` -> 209 passed, 5 warnings.
- `cd frontend && npm run typecheck` -> 退出码 0.
- `cd frontend && npm run build` -> 退出码 0，Vite build 成功，57 modules transformed.
- `git diff --check` -> 无输出，退出码 0.
- `./start.sh --no-front --no-open` -> 后端成功启动。
- `GET /health` -> `{"status":"ok"}`.
- `GET /api/settings` -> mock 默认设置正常返回。
- 真实 HTTP 主流程 smoke：
  - 上传 `smoke.txt` -> 2 段，语言 zh.
  - `POST /api/rewrite` -> task created.
  - task -> `completed`, processed 2, total 2.
  - `/api/result`, `/summary`, `/evaluation` -> 正常。
  - `/api/export` txt/docx 和 `/api/export-package` -> 正常。
  - `DELETE /api/documents/{doc_id}` -> 200，关联 task 删除 1 个。

风险验证：

- `cd frontend && npm audit --audit-level=moderate` -> 失败，报告 2 个漏洞：1 moderate + 1 high，链路为 `vite <=6.4.2` 依赖受影响 `esbuild <=0.24.2`。audit 建议 `npm audit fix --force` 会安装 `vite@8.1.0`，属于破坏性升级，必须由 Claude 有计划地升级和回归验证。

## 架构概览

后端当前已经形成比较清楚的模块分工：

- `backend/app/routers/api.py`：HTTP contract、请求校验、任务创建、404/409/413 映射。
- `backend/app/services/parser.py`：docx/pdf/txt 解析，docx 表格/图片/公式占位。
- `backend/app/services/segmenter.py`：长段切分和 segment id 重映射。
- `backend/app/services/rewrite_plan.py`：保护段、目标段、重试前状态复位。
- `backend/app/services/segment_state.py`：段落状态机和导出文本策略。
- `backend/app/services/task_state.py`：task dict 生命周期。
- `backend/app/services/task_runner.py`：Provider 编排、并发、重试、质量审计。
- `backend/app/services/store.py`：进程内 `DOCUMENTS/TASKS/DOCUMENT_SOURCES`。
- `backend/app/services/rebuilder.py`：txt/docx 导出。
- `backend/app/providers/provider_a.py`：OpenAI-compatible `/chat/completions` adapter。
- `frontend/src/api/client.ts`：真实后端 API client。
- `frontend/src/api/mock.ts`：前端内置 Mock。
- `frontend/src/pages/*`：上传、处理、对比三步 UI。

总体判断：模块已经比早期版本深很多，主要问题不是“结构完全混乱”，而是运行时边界还缺几道硬约束，尤其是任务并发、契约生成、隐私清理和自动化验收。

## Findings

### P1-1 同一文档缺少 active task guard，可能并发覆盖改写状态

证据：

- `backend/app/routers/api.py:246` 的 `/api/rewrite` 只检查文档存在，然后直接创建 task。
- `backend/app/routers/api.py:345` 的 `/api/segments/{doc_id}/retry-batch` 也直接创建 task。
- `backend/app/services/store.py:38` 已有 `has_active_tasks(doc_id)`，但目前只在删除文档前使用。
- `backend/app/services/task_runner.py:375` 后台任务直接拿同一个 `DOCUMENTS[doc_id]` 对象并在 worker 中原地修改 segment。

影响：

- 用户双击开始改写、多标签页操作、或 rewrite 与 retry 同时发起时，两个后台任务会并发写同一个 Document。
- `document.meta["rewrite"]` 会被最后启动/最后写入的任务覆盖。
- segment 的 `status/rewritten/accepted/quality_report` 可能由较旧任务覆盖较新任务。
- task progress 看起来都完成，但最终文档内容不一定对应用户最后一次操作。

建议修复：

- 在 `store.py` 增加 `get_active_task_for_document(doc_id)` 或 `ensure_no_active_task(doc_id)`。
- 在 `/api/rewrite`、单段 retry、批量 retry 入口统一调用。若存在 active task，返回 409，detail 带 active task id。
- 前端收到 409 时展示“当前文档已有任务处理中，请等待完成后再重试”，并保留当前页面状态。
- 增加 API 回归测试：
  - 第一个 task 人为保持 queued/processing 时，第二个 `/api/rewrite` 返回 409。
  - retry while active 返回 409。
  - active task 完成后允许再次 retry。
  - 不同 doc_id 的 task 可以并行创建。

### P1-2 npm audit 暴露 Vite/esbuild 开发服务器漏洞

证据：

- `frontend/package.json:27` 使用 `vite ^5.4.11`。
- `npm audit --audit-level=moderate` 报告 `vite <=6.4.2` 和 `esbuild <=0.24.2` 风险，包含 1 high。
- audit 自动修复会升级到 `vite@8.1.0`，属于破坏性升级。

影响：

- 主要影响本地 dev server，不一定进入生产产物。
- 但此项目依赖 `start.sh` 拉起本地 Vite，用户可能长时间开放 5173；不能继续只把它当作低优先级备注。

建议修复：

- 不要直接运行 `npm audit fix --force`。
- 由 Claude 先检查当前 Vite 8 迁移说明和 `@vitejs/plugin-react` 兼容版本。
- 升级 `vite` 与 `@vitejs/plugin-react` 到兼容组合，更新 `package-lock.json`。
- 运行 `npm run typecheck`、`npm run build`、Mock 浏览器 smoke、真实后端 proxy smoke。
- 若升级成本太高，先在 README/start.sh 中限制 host 为 `127.0.0.1` 并记录风险，再安排独立 Vite 升级任务。

### P1-3 运行时 API Key 无法显式清除

证据：

- `backend/app/routers/api.py:123` 里空 `rewrite_api_key` 会回退到 `current.rewrite_api_key`。
- `backend/app/routers/api.py:141` 只有非空 key 才写入 runtime overrides。
- 既有审查文档也把这点列为 deferred。

影响：

- 用户在设置面板中清空 API Key 并保存，不会真正清除内存中的旧 key。
- 切回 mock 后，key 仍留在后端进程内，直到重启或被新 key 覆盖。

建议修复：

- 给 settings payload 增加明确布尔字段，例如 `clear_rewrite_api_key: bool = False`。
- UI 增加“清除本地 API Key”按钮或 checkbox。
- 当 `clear_rewrite_api_key=true` 时，将 runtime override 的 `REWRITE_API_KEY` 设为空字符串。
- 若当前 provider 是 `provider_a` 且清除后无 key，保存应返回 400；若切到 mock，则允许清除。
- 增加测试：保存 key -> configured true；清除 key -> configured false；清除后 provider_a test 返回 missing_api_key；清除不会回显 key。

### P2-1 OpenAPI response schema 太多 `{}`，前后端契约没有强约束

证据：

- 本轮 `GET /openapi.json` 可见多个端点响应 schema 是 `{}`，例如 `/api/upload`、`/api/rewrite`、`/api/tasks/{task_id}`、`/api/documents/{doc_id}/diagnostics`、`/api/export` 等。
- 这些端点在 `backend/app/routers/api.py` 中多数没有 `response_model`。
- 前端在 `frontend/src/types.ts` 手写契约。

影响：

- 后端字段调整不会被 OpenAPI schema 捕捉。
- 前端类型即使通过，也可能与真实 HTTP 响应漂移。
- 交给 agent 继续迭代时，agent 很容易只改 Python 或只改 TS，漏掉另一边。

建议修复：

- 为非 Blob/Response 的 API 增加 Pydantic response models：
  - UploadResponse
  - RewriteResponse
  - TaskStatusResponse
  - DocumentDiagnosticsResponse
  - DeleteDocumentResponse
  - SegmentUpdateResponse
  - Export metadata 保持 Response 不建 model。
- 增加后端测试，断言 `/openapi.json` 中关键路径不再是空 schema。
- 可选：引入生成 TS 类型的脚本，至少在 CI/verify 脚本中 diff 检查。

### P2-2 重试 style controls 契约不够显式

证据：

- 后端 retry payload 支持 `style_profile/change_density/style_sample`，见 `backend/app/models/rewrite.py` 的 `RetryControlsPayload`。
- 后端 `_resolve_retry_controls` 会从上次 `document.meta.rewrite` 继承 style profile 和 density，但 raw `style_sample` 不会复用，这是隐私设计。
- `frontend/src/api/client.ts:47` 和 `frontend/src/api/client.ts:63` 的 retry 入参没有 style 字段。
- `frontend/src/pages/ComparePage.tsx:148`、`:178`、`:229` 调用 retry 时只传 language/strength/preset/protected_terms。

影响：

- 当前普通重试会因为后端 meta 继承而大体保持 style profile/density，但这属于隐式行为。
- raw custom style sample 不复用是正确的隐私取舍，但 UI 没有明确提示。
- 后续 agent 可能误以为重试完整复用了自定义样文，或者改动时破坏这条安全约束。

建议修复：

- 在 `ApiClient` retry body 类型中补充可选 `style_profile/change_density/style_sample`。
- ComparePage 至少传 `style_profile=config.styleProfile`、`change_density=config.changeDensity`。
- 继续不要跨页面保存 raw `style_sample`。若 `styleSampleConfigured=true`，在对比页显示一句低调提示：单段/批量重试会沿用风格档位与密度，但不会复用自定义样文原文。
- 后端增加测试：retry 显式传 style profile/density 时覆盖 meta；省略时继承；style_sample 原文不写入 meta/history/export。

### P2-3 缺少稳定的自动化端到端 smoke

证据：

- `frontend/package.json` 只有 `dev/build/preview/typecheck`。
- `frontend/ACCEPTANCE.md` 有大量历史手工/一次性 smoke 记录，但没有固定脚本。
- 本轮必须手工启动 `start.sh` 并用临时 HTTP 脚本验证主流程。

影响：

- 以后 Claude 改 UI 或 API 时，容易只跑 unit/typecheck，漏掉真实端口、Vite proxy、浏览器流程。
- Mock 模式和真实后端模式可能重新漂移。

建议修复：

- 增加 `scripts/smoke_backend_http.py` 或 `backend/tools/http_smoke.py`，可重复执行，不写 fixture。
- 增加 `npm run smoke:mock` 和 `npm run smoke:real`。若引入 Playwright，覆盖：
  - 首次诚信弹窗确认。
  - 上传 txt。
  - 选择语言/强度/预设/术语/风格。
  - 改写完成。
  - 对比页摘要/评估/批量工具栏可见。
  - 单段接受、批量接受、风险重试按钮状态。
  - 导出按钮可点击。
  - 移动宽度无横向溢出。
- 将 smoke 命令写入 README 和 ACCEPTANCE 最新段。

### P2-4 TXT 导出丢弃表格内容

证据：

- `backend/app/services/parser.py:91` 会把 docx table cell 解析为 `type="table_cell"` segment。
- `backend/app/services/rebuilder.py:103` 的 `build_txt` 过滤掉所有 `table_cell`。

影响：

- 用户上传含表格 docx 后导出 txt，会缺少表格文字。
- docx 源回填路径保留表格格式，但 txt 是明确支持的导出格式，内容缺失应当修复或明确标注。

建议修复：

- 用 placeholders 中的 table 信息重建 txt 表格文本。
- 以行优先顺序输出 cell 内容，可用 tab 分隔单元格，表格与段落之间空行分隔。
- 增加测试：docx 含 2x2 表格，txt export 包含四个单元格且顺序正确。
- 如果决定不支持 txt 表格，前端导出前应提示“txt 导出不含表格”，但更推荐修复。

### P2-5 数据 retention 只在下一次上传时触发

证据：

- `backend/app/services/cleanup.py:1` 文档说明清理是 opportunistic。
- `backend/app/services/cleanup.py:19` 的 cleanup 只由 `/api/upload` 调用。

影响：

- `RETENTION_HOURS=0` 也不是任务完成瞬间删除，而是下一次 upload 时才清。
- 用户处理敏感论文后如果不再上传，原文和 source DOCX bytes 会在内存中保留到进程结束。

建议修复：

- 在 FastAPI lifespan 中启动轻量 periodic cleanup，每 1-5 分钟执行一次。
- 或者在 `/api/history`、`/api/usage`、`/api/result` 等读接口前也调用 cleanup。
- 保持 active task 不被清理。
- 增加测试：终态 task 过期后，不需要下一次 upload 也能由 cleanup loop 或读接口触发移除。

### P2-6 前端默认 Mock 容易让开发者误以为连上真实后端

证据：

- `frontend/src/api/index.ts:6` 中 `VITE_USE_MOCK` 未设置时默认为 true。
- `start.sh` 会写 `VITE_USE_MOCK=false`，但开发者直接 `npm run dev` 时会进入 Mock。

影响：

- 本地开发者可能在 Mock 模式下验证通过，却没有测真实后端。
- 对 agent 来说，直接进 `frontend/` 跑 dev 可能产生“看起来都正常”的假信号。

建议修复：

- 保持演示方便，但在 UI 顶部继续明显展示 Mock badge。
- README 增加“直接 npm run dev 默认 Mock，不代表真实后端已验证”的硬提示。
- 可选：改成 `.env.example` 明确 `VITE_USE_MOCK=true`，同时在 `npm run dev` 前检查 `.env` 是否存在并打印模式。
- 验收文档要求真实后端 smoke 必跑。

### P3-1 多进程/多用户部署边界仍是 MVP

证据：

- `backend/app/services/store.py:4` 到 `:9` 是模块级 dict，无数据库、无跨进程同步。
- `start.sh` 启动单个 Uvicorn 进程时可接受。

影响：

- Uvicorn 多 worker、Docker 横向扩展或多用户场景下任务/文档不可共享。
- 进程重启后全部数据丢失。

建议修复：

- 本地单用户 MVP 可继续保留。
- 若准备面向多人或长任务，先写 ADR，明确从 in-memory store 迁移到 SQLite/Postgres/Redis queue 的计划。

### P3-2 真实 ProviderA 仍缺凭据级验收

证据：

- ProviderA 单元测试覆盖 URL、payload、key 不泄漏、输出清洗。
- 本轮真实 HTTP smoke 使用 mock provider。
- 没有真实第三方 API key，无法验收真实模型输出质量和延迟。

建议修复：

- 增加 opt-in integration test：仅当 `RUN_REAL_PROVIDER_SMOKE=1` 且 env key 存在时运行。
- 测试必须检查 key 不出现在 response/log/export 中。
- 不要默认调用真实 provider，避免消耗和泄漏。

## Claude 执行计划

### Phase 0: 建立基线与保护工作树

1. 运行 `git status --short`，确认大量既有脏改动存在，不回滚无关文件。
2. 运行基线命令并记录结果：
   - `cd backend && .venv/bin/python -m pytest`
   - `cd frontend && npm run typecheck`
   - `cd frontend && npm run build`
   - `git diff --check`
   - `cd frontend && npm audit --audit-level=moderate`
3. 只修改本计划涉及文件。不要整理旧计划文档、旧 fixture 或迁移后的 skill 文件。

### Phase 1: 修 active task guard

目标：同一 doc_id 同一时间只允许一个 active rewrite/retry task。

建议文件：

- `backend/app/services/store.py`
- `backend/app/routers/api.py`
- `backend/tests/test_api.py` 或 `backend/tests/test_retry_flow.py`
- `frontend/src/api/client.ts`
- `frontend/src/pages/ComparePage.tsx` 和 `ProcessingPage.tsx` 仅在需要改善错误展示时修改。

验收：

- active doc 二次 rewrite/retry 返回 409。
- terminal 后可再次 retry。
- 不同 doc 可并行。
- 后端全量测试通过。

### Phase 2: 修 API Key 清除能力

目标：用户可以明确清空后端内存中的 API Key。

建议文件：

- `backend/app/routers/api.py`
- `backend/app/config.py` 如需要辅助函数
- `backend/tests/test_api.py`
- `frontend/src/types.ts`
- `frontend/src/api/client.ts`
- `frontend/src/components/ApiSettingsPanel.tsx`
- `README.md`

验收：

- save key -> configured true。
- clear key in mock mode -> configured false。
- provider_a without key -> 400 或 test missing_api_key。
- 响应、history、usage、export 不包含 key。

### Phase 3: 收紧 API response models 和 TS 契约

目标：OpenAPI 不再对核心 JSON 端点返回 `{}` schema，前后端契约可被测试守住。

建议文件：

- `backend/app/models/*.py` 新增 response models，或在现有 model 中补充。
- `backend/app/routers/api.py` 增加 `response_model=...`。
- `backend/tests/test_api.py` 增加 OpenAPI schema 断言。
- `frontend/src/types.ts` 与 response model 对齐。

验收：

- `/api/upload`、`/api/rewrite`、`/api/tasks/{task_id}`、`/api/documents/{doc_id}/diagnostics`、`/api/segments/*`、`/api/history`、`/api/usage` 等核心 JSON 端点 schema 不为空。
- `npm run typecheck` 通过。

### Phase 4: 显式化 retry style controls

目标：重试继续保留 style profile/density，且 raw custom style sample 不跨页面/不复用的安全设计写进 UI 和测试。

建议文件：

- `frontend/src/types.ts`
- `frontend/src/api/client.ts`
- `frontend/src/api/mock.ts`
- `frontend/src/pages/ComparePage.tsx`
- `backend/tests/test_task_runner_context.py` 或 `test_api.py`
- `frontend/ACCEPTANCE.md`

验收：

- retry 请求类型支持 style profile/density。
- ComparePage 传 profile/density，不传 raw style sample。
- 后端测试证明省略时继承、显式传时覆盖、raw sample 不泄漏。

### Phase 5: 修 TXT 表格导出

目标：txt 导出包含表格内容。

建议文件：

- `backend/app/services/rebuilder.py`
- `backend/tests/test_docx_services.py` 或新增 `test_export_table_txt.py`

验收：

- 上传/构造含表格 docx 后，txt export 包含表格所有 cell 文本，顺序正确。
- docx export 既有测试不回归。

### Phase 6: 加自动化 smoke

目标：把本轮手工 HTTP 主流程变成可重复脚本。

建议文件：

- `backend/tools/http_smoke.py`
- `README.md`
- `frontend/ACCEPTANCE.md`
- 可选：`frontend/package.json` 增加 smoke scripts。

验收：

- `./start.sh --no-front --no-open` 启动后，`backend/.venv/bin/python backend/tools/http_smoke.py` 能上传、改写、拉结果、评估、导出、删除，并输出简短 summary。
- 脚本不写仓库 fixture，不打印 API Key。

### Phase 7: 处理 Vite/esbuild audit

目标：消除 npm audit 中 Vite/esbuild dev server 漏洞或明确可接受的临时缓解。

建议文件：

- `frontend/package.json`
- `frontend/package-lock.json`
- `frontend/vite.config.ts`
- `README.md`
- `frontend/ACCEPTANCE.md`

验收：

- `npm audit --audit-level=moderate` 通过，或报告中只剩明确接受且有缓解的项。
- `npm run typecheck`、`npm run build` 通过。
- Mock dev server 可启动。
- 若 Vite 大版本升级引入 breaking changes，单独记录迁移说明。

### Phase 8: 数据 retention 自动清理

目标：敏感文档不依赖下一次上传才过期清理。

建议文件：

- `backend/app/main.py`
- `backend/app/services/cleanup.py`
- `backend/tests/test_cleanup.py`

验收：

- active task 不被清。
- terminal task/doc/source bytes/history 到期后会被清。
- 不需要新 upload 也能触发清理，或清理 loop 有测试覆盖。

### Phase 9: 最终验收和文档

最终必须运行：

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest

cd /Users/qianfufu/Desktop/skills_distill/frontend
npm run typecheck
npm run build
npm audit --audit-level=moderate

cd /Users/qianfufu/Desktop/skills_distill
git diff --check
./start.sh --no-front --no-open
```

启动后另开命令运行 smoke：

```bash
backend/.venv/bin/python backend/tools/http_smoke.py
```

完成后停止 `start.sh` 进程，更新 `frontend/ACCEPTANCE.md` 最新段，记录真实 pass/fail 数字。

## 可直接复制给 Claude 的提示词

```text
你现在在 /Users/qianfufu/Desktop/skills_distill。请按 docs/reviews/2026-06-27-agent-runtime-architecture-audit-and-claude-plan.md 执行修复和加固。

重要约束：
1. 当前工作树很脏，包含大量用户/此前 agent 的既有改动。不要 git reset，不要 checkout，不要回滚无关文件，不要整理旧计划文档或 fixture。
2. 先运行并记录基线：
   - cd backend && .venv/bin/python -m pytest
   - cd frontend && npm run typecheck
   - cd frontend && npm run build
   - git diff --check
   - cd frontend && npm audit --audit-level=moderate
3. 按优先级完成：
   P1:
   - 同一 doc_id 增加 active task guard，/api/rewrite、单段 retry、批量 retry 在已有 queued/processing task 时返回 409，并补测试。
   - 修复运行时 API Key 无法清除的问题，增加显式 clear API key 能力和 UI，补不泄漏测试。
   - 有计划地处理 Vite/esbuild npm audit 风险，不要盲跑 npm audit fix --force；若升级 Vite，完整跑前端构建和 smoke。
   P2:
   - 为核心 JSON API 增加 response_model，补 OpenAPI schema 不为空的测试，并同步 TS 类型。
   - 显式化 retry style controls：前端 retry 类型支持 style_profile/change_density，但不要跨页面保存或发送 raw style_sample；后端测试省略继承、显式覆盖、raw 不泄漏。
   - 修 TXT 导出丢表格内容的问题，补表格 txt export 测试。
   - 增加可重复 HTTP smoke 脚本，覆盖上传、改写、结果、summary、evaluation、txt/docx/zip 导出、删除，不写仓库 fixture，不打印 key。
   - 改进 retention 清理，避免只靠下一次 upload 才清理过期敏感数据。
4. 每一步都用小提交粒度思维实现，但本次不要自动 commit，除非用户明确要求。
5. 最终必须运行：
   - cd backend && .venv/bin/python -m pytest
   - cd frontend && npm run typecheck
   - cd frontend && npm run build
   - cd frontend && npm audit --audit-level=moderate
   - git diff --check
   - ./start.sh --no-front --no-open，然后运行新增 HTTP smoke，最后停止服务
6. 更新 frontend/ACCEPTANCE.md 最新段，写清楚真实命令、通过数量、剩余限制。最终回复要列出改动文件、验证结果和任何未解决风险。
```
