# 验收清单（C-07）—— 前后端集成

> 对应 PRD 第 6 章。✅ = 本轮已实测通过；⚠️ = 已实现但存在已知限制；❌ = 仍缺失。
> 本轮在「集成修复」后重新验证（见下方命令与结果），不再沿用旧的乐观标注。

## 本轮验证命令与结果（2026-06-06）

后端测试（Linux Python 3.10 验证环境；用户本机为 `backend/.venv` Python 3.11）：

```bash
cd backend && .venv/bin/python -m pytest -q
# 结果：31 passed（含英文标题误判修复的 6 项新增用例）
```

前端类型检查与构建：

```bash
cd frontend && npm run typecheck   # tsc -b --noEmit，无错误
cd frontend && npm run build       # tsc -b && vite build，44 modules，构建成功
```

> 注：本轮复核在当前工作区直接运行 `npm run build` 成功（vite v5.4.21，44 modules，✓ built），
> 并刷新了 `frontend/dist/`。若交付时选择不提交 `dist/`，以 `npm run build` 的命令结果为准。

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
| ⚠️ | 1 万字中文端到端跑通 | 异步并发 + 单段隔离已实现；本轮未跑万字级实测，列为限制 |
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
| ⚠️ | 换假供应商仅改 `providers/` + `.env` | provider 适配隔离在 `providers/provider_a.py`；真实字段映射仍是 TODO（待供应商文档） |
| ⚠️ | 处理完成后临时原文按配置删除 | `services/cleanup.py` 按 `RETENTION_HOURS` 在下一次 `/api/upload` 机会性清理终态任务与文档；`test_cleanup` 覆盖 0 小时即删资格 / 1 小时内保留 / 超期删除 / 未完成不删。限制：不是任务完成瞬间删除，演示默认保留 1 小时 |
| ✅ | 对外文案统一「语言润色/表达优化/改写」，无「保证通过检测」 | 合规扫描产物无命中 |
| ✅ | TypeScript 类型检查通过、生产构建成功 | 见上方命令 |
| ⚠️ | 依赖无中危及以上漏洞 | `npm audit` 报 2 moderate（vite/esbuild 开发服务器链路）。仅影响本地 dev server，不进入生产产物；暂记录不强升（避免 vite 大版本破坏性升级），详见 Task 6 |

## 接口契约（C-01）

- `POST /api/upload` → `{ doc_id, filename, language_guess, segment_count }`
- `POST /api/rewrite` `{ doc_id, language, strength, protected_seg_ids }` → `{ task_id }`
- `GET /api/tasks/{task_id}` → `{ status, processed, total, segments_preview? }`，`status ∈ {queued, processing, completed, completed_with_errors, failed}`
- `GET /api/result/{doc_id}` → `Document`
- `POST /api/segments/{doc_id}/{seg_id}` `{ rewritten, accepted }` → `{ segment }`
- `POST /api/segments/{doc_id}/{seg_id}/retry` `{ language, strength }` → `{ task_id }`（单段重试）
- `POST /api/export` `{ doc_id, format }` → 文件下载

> 前后端 `status` 枚举本轮已统一为 `queued/processing/completed/completed_with_errors/failed`，
> `strength ∈ {light, standard, strong}`。任一方改接口须先更新 PRD（4.3/4.4/4.5）。
