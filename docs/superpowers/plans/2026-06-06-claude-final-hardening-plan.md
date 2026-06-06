# Claude Final Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the final review findings before the project moves to real third-party provider integration.

**Architecture:** Keep the current FastAPI + React/Vite implementation intact. This is a hardening pass only: fix one strategy-rule false positive, make the privacy cleanup policy explicit and testable, clean generated artifacts from git, and refresh acceptance documentation with evidence.

**Tech Stack:** Python 3.11, FastAPI, pytest, React, TypeScript, Vite, npm.

---

## Current Review Findings To Address

1. `outputs/strategy/protected_rules.py` incorrectly marks common English headings such as `Abstract`, `Introduction`, `Methods`, `Results`, and `Discussion` as formulas because the short-line formula regex is too broad.
2. Privacy cleanup is implemented as opportunistic cleanup on the next `/api/upload`, with default `RETENTION_HOURS=1`. This is acceptable for demo if explicitly documented, but not identical to the PRD phrase "默认处理后即删". Decide and document the product stance clearly.
3. Git staging/index contains generated artifacts: `.DS_Store`, `frontend/tsconfig.tsbuildinfo`, `frontend/vite.config.ts.timestamp-*`, `__pycache__/*.pyc`, and `outputs/strategy/__pycache__/*.pyc`.
4. `frontend/ACCEPTANCE.md` says `frontend/dist` may be stale, but the latest local review ran `npm run build` successfully and refreshed `frontend/dist`. Update wording.
5. `npm audit --audit-level=moderate` still reports 2 moderate Vite/esbuild dev-server vulnerabilities. Keep as a documented known risk unless deliberately upgrading Vite.

Do not expand scope into real provider API mapping. `backend/app/providers/provider_a.py` may keep its provider-field TODO until vendor docs exist.

---

## Task 1: Fix English Heading False Positives In Protection Rules

**Files:**
- Modify: `outputs/strategy/protected_rules.py`
- Modify: `backend/tests/test_strategy_integration.py`

- [ ] **Step 1: Add failing tests for English headings**

Append these tests to `backend/tests/test_strategy_integration.py`:

```python
import pytest

from app.services.strategy import classify_protection


@pytest.mark.parametrize(
    "heading",
    ["Abstract", "Introduction", "Methods", "Results", "Discussion"],
)
def test_common_english_headings_are_not_formula_protected(heading):
    result = classify_protection(heading, seg_type="heading", level=2)

    assert result.is_protected is False


def test_short_equation_still_protected():
    result = classify_protection("x = y + 1", seg_type="paragraph")

    assert result.is_protected is True
```

- [ ] **Step 2: Run the tests and confirm the heading test fails**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_strategy_integration.py -q
```

Expected before fix: at least one heading case fails because it is classified as protected.

- [ ] **Step 3: Narrow the formula regex in `outputs/strategy/protected_rules.py`**

Replace the broad formula pattern:

```python
r'^\s*[\(\)\[\]\w\s\^\+\-\*\/\=\.\,\;\:\(\)\[\]]{3,60}\s*$',
```

with a stricter pattern that requires at least one operator or math marker:

```python
r'^\s*(?=.*[=+\-*/^_<>])[\(\)\[\]A-Za-z0-9_\s\^\+\-\*\/\=\.\,\;\:]{3,80}\s*$',
```

This keeps `x = y + 1` protected while allowing ordinary short English headings.

- [ ] **Step 4: Run targeted tests**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_strategy_integration.py -q
```

Expected: all strategy integration tests pass.

- [ ] **Step 5: Run full backend tests**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest
```

Expected: all backend tests pass.

---

## Task 2: Make Privacy Retention Policy Explicit

**Files:**
- Modify: `backend/.env.example`
- Modify: `README.md`
- Modify: `frontend/ACCEPTANCE.md`
- Optional Modify: `backend/app/config.py`

Choose one policy and apply it consistently:

### Recommended Policy For MVP Demo

- Default `RETENTION_HOURS=1`.
- Cleanup is opportunistic and runs on the next `/api/upload`.
- Production operators may set `RETENTION_HOURS=0` to make terminal tasks eligible for cleanup on the next cleanup pass.
- Do not claim "立即删除" in acceptance docs. Use "按配置在下一次清理时删除".

- [ ] **Step 1: Confirm `.env.example` says demo default is 1 hour**

`backend/.env.example` should contain:

```env
REWRITE_PROVIDER=mock
REWRITE_API_BASE_URL=
REWRITE_API_KEY=
REWRITE_TIMEOUT=60
REWRITE_CONCURRENCY=5
REWRITE_MAX_CHARS=1500
REWRITE_QUALITY_CHECK=false
RETENTION_HOURS=1
```

- [ ] **Step 2: Update README wording**

In `README.md`, ensure the data retention section says:

```markdown
`RETENTION_HOURS`（默认 `1`）控制内存中原文与任务的保留时长。清理在下一次 `/api/upload` 时机会性触发：删除已超期的终态任务及其文档。设 `0` 表示终态后在下一次清理时立即符合删除条件；演示默认 `1` 小时以保证用户在对比/导出前数据仍在。
```

- [ ] **Step 3: Update acceptance wording**

In `frontend/ACCEPTANCE.md`, change the privacy row from a plain ✅ if it implies immediate deletion to:

```markdown
| ⚠️ | 处理完成后临时原文按配置删除 | `services/cleanup.py` 按 `RETENTION_HOURS` 在下一次 `/api/upload` 机会性清理终态任务与文档；`test_cleanup` 覆盖 0 小时即删资格 / 1 小时内保留 / 超期删除 / 未完成不删。限制：不是任务完成瞬间删除，演示默认保留 1 小时 |
```

- [ ] **Step 4: Verify cleanup tests**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_cleanup.py -q
```

Expected: cleanup tests pass.

---

## Task 3: Clean Generated Artifacts From Git Staging

**Files:**
- Modify or Create: `.gitignore`
- Modify: `frontend/.gitignore`
- Modify: `backend/.gitignore`
- Git index only: unstage/remove generated artifacts from tracking.

Important: Do not delete user source files. Only remove generated/cache/build artifacts from git staging and working tree if they are not needed.

- [ ] **Step 1: Inspect generated files currently staged**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill
git diff --cached --name-only | rg '(__pycache__|\.pyc$|\.DS_Store|tsbuildinfo|timestamp|frontend/dist|node_modules|\.env$)'
```

Expected: command lists generated artifacts if they are still staged.

- [ ] **Step 2: Add root `.gitignore` if missing**

If `.gitignore` does not exist at repo root, create it. If it exists, ensure it contains:

```gitignore
.DS_Store
.env
.venv/
__pycache__/
*.pyc
.pytest_cache/
node_modules/
dist/
*.tsbuildinfo
*.timestamp-*.mjs
```

Also ensure `backend/.gitignore` contains:

```gitignore
.env
.venv/
__pycache__/
.pytest_cache/
*.pyc
```

And ensure `frontend/.gitignore` contains:

```gitignore
node_modules/
dist/
.env
.DS_Store
*.local
*.tsbuildinfo
vite.config.ts.timestamp-*.mjs
```

- [ ] **Step 3: Unstage generated artifacts**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill
git restore --staged .DS_Store frontend/tsconfig.tsbuildinfo frontend/vite.config.ts.timestamp-*.mjs outputs/__pycache__ outputs/strategy/__pycache__ backend/app/__pycache__ backend/app/models/__pycache__ backend/app/providers/__pycache__ backend/app/routers/__pycache__ backend/app/services/__pycache__ backend/tests/__pycache__
```

If `git restore --staged` fails because some pathspecs do not match, use:

```bash
git diff --cached --name-only | rg '(__pycache__|\.pyc$|\.DS_Store|tsbuildinfo|timestamp)' | xargs git restore --staged
```

- [ ] **Step 4: Remove generated artifacts from working tree**

Only remove generated cache/build metadata, not source:

```bash
cd /Users/qianfufu/Desktop/skills_distill
find backend outputs -type d -name __pycache__ -prune -exec rm -rf {} +
find frontend -maxdepth 1 -name 'vite.config.ts.timestamp-*.mjs' -delete
rm -f .DS_Store frontend/tsconfig.tsbuildinfo
```

Do not remove `frontend/dist` unless the project decision is to exclude build artifacts. If excluding build artifacts, remove and unstage `frontend/dist` too.

- [ ] **Step 5: Verify no generated artifacts remain staged**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill
git diff --cached --name-only | rg '(__pycache__|\.pyc$|\.DS_Store|tsbuildinfo|timestamp|node_modules|\.env$)' || true
```

Expected: no output.

---

## Task 4: Refresh Acceptance Documentation

**Files:**
- Modify: `frontend/ACCEPTANCE.md`
- Modify: `README.md`

- [ ] **Step 1: Update stale build note**

In `frontend/ACCEPTANCE.md`, remove or replace this stale note:

```markdown
仓库内现存 `dist/` 为修复前的旧构建，交付后请在本机重跑 `npm run build` 刷新。
```

Use:

```markdown
本轮复核在当前工作区直接运行 `npm run build` 成功，并刷新了 `frontend/dist/`。若交付时选择不提交 `dist/`，以 `npm run build` 的命令结果为准。
```

- [ ] **Step 2: Add the English-heading protection fix to acceptance**

Add a row under Strategy Integration:

```markdown
| ✅ | 英文常见章节标题不再被误判为公式保护区 | `test_common_english_headings_are_not_formula_protected` 覆盖 `Abstract/Introduction/Methods/Results/Discussion` |
```

- [ ] **Step 3: Keep Vite/esbuild audit as known risk unless upgraded**

Do not mark dependency security as ✅ unless `npm audit --audit-level=moderate` exits 0.

Use:

```markdown
| ⚠️ | 依赖无中危及以上漏洞 | `npm audit --audit-level=moderate` 仍报 2 moderate（vite/esbuild 开发服务器链路）。未强制升级，避免 Vite 大版本破坏性变更；生产构建产物不包含 dev server |
```

- [ ] **Step 4: Verify docs do not claim forbidden guarantees**

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill
rg -n "保证通过|100% 通过|保证不被检测" README.md frontend/ACCEPTANCE.md frontend/src backend/app outputs/strategy
```

Expected: only strategy constraint text may mention forbidden phrases as "do not use"; no user-facing promise.

---

## Task 5: Final Verification

**Files:**
- No code edits unless verification reveals a bug.

- [ ] **Step 1: Run backend tests**

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest
```

Expected: all tests pass.

- [ ] **Step 2: Run frontend typecheck/build**

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm run typecheck
npm run build
```

Expected: both pass.

- [ ] **Step 3: Compile strategy artifacts**

```bash
cd /Users/qianfufu/Desktop/skills_distill
python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py
```

Expected: exit 0.

- [ ] **Step 4: Run npm audit**

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm audit --audit-level=moderate
```

Expected: if still 2 moderate, document exactly. Do not call `npm audit fix --force` unless explicitly choosing the Vite major upgrade path.

- [ ] **Step 5: Run final compliance scan**

```bash
cd /Users/qianfufu/Desktop/skills_distill
rg -n "sk-[A-Za-z0-9]|REWRITE_API_KEY=.+|Bearer [A-Za-z0-9_-]{8,}|保证通过|100% 通过|保证不被检测" backend/.env backend/.env.example frontend/.env frontend/.env.example frontend/dist backend/app README.md frontend/ACCEPTANCE.md
```

Expected:
- No real keys.
- No user-facing guarantee claim.
- `REWRITE_API_KEY` may appear only as an empty env var name or documentation.

- [ ] **Step 6: Report final status**

Final response to product owner must include:
- Backend test result.
- Frontend build/typecheck result.
- Strategy compile result.
- npm audit result.
- Whether privacy cleanup is demo-default 1 hour or strict immediate cleanup.
- Whether git staging is clean of generated artifacts.

---

## Completion Criteria

Claude's next pass is complete when:

- English headings are not protected as formulas, while obvious equations still are.
- Retention policy is explicitly documented as either demo-retention or strict immediate cleanup.
- Acceptance docs match fresh local verification evidence.
- Generated artifacts are not staged for commit.
- Backend tests, frontend typecheck/build, and strategy compile pass.
- No frontend production artifact contains API keys or forbidden guarantee language.
