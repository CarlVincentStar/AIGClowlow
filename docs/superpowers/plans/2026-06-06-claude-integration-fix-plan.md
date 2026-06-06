# Claude Integration Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the remaining PRD gaps after the three-agent handoff: align frontend/backend contracts, add real failed-segment retry, integrate DeepSeek strategy artifacts into the backend rewrite pipeline, implement retention cleanup, and produce a fresh acceptance report.

**Architecture:** Keep the existing FastAPI + React/Vite architecture. Treat PRD sections 4.3, 4.4, and 4.5 as the source of truth, but make small backward-compatible contract additions where needed. Keep third-party vendor details isolated in `backend/app/providers/provider_a.py`; keep strategy rules in a backend-importable module rather than scattering prompt logic through UI code.

**Tech Stack:** Python 3.11, FastAPI, pytest, python-docx, httpx, tenacity, React, TypeScript, Vite, Tailwind CSS, diff-match-patch.

---

## Current Verified State

- Backend tests currently pass: `cd backend && .venv/bin/python -m pytest` reports `8 passed`.
- Frontend build and typecheck currently pass after `npm install`: `npm run build`, `npm run typecheck`.
- Strategy files exist under `outputs/strategy/`, and `protected_rules.py` / `quality_check.py` compile.
- Gaps found during review:
  - Backend task statuses are `queued/processing/completed/completed_with_errors`; frontend expects `pending/running/completed/failed`.
  - Failed-segment retry is not real single-segment retry. Frontend triggers whole-document rewrite and does not poll the new task.
  - DeepSeek strategy artifacts are not imported by backend rewrite flow.
  - Strength naming differs: frontend/backend use `light/standard/strong`; strategy uses `mild/standard/aggressive`.
  - `RETENTION_HOURS` exists but no cleanup logic deletes in-memory documents/tasks.
  - `npm audit` reports 2 moderate vulnerabilities in Vite/esbuild dev server dependency chain.

## File Structure

Modify:
- `backend/app/models/document.py`  
  Keep document/segment models; optionally add task status literals if you choose to type task responses.
- `backend/app/routers/api.py`  
  Align task response status, add single-segment retry endpoint, call cleanup where appropriate.
- `backend/app/services/task_runner.py`  
  Normalize strengths, call strategy prompt/options, call quality check, support retrying selected segment IDs.
- `backend/app/services/parser.py`  
  Apply DeepSeek protection classifier to parsed segments.
- `backend/app/services/store.py`  
  Add created/updated timestamps or helper functions if useful for cleanup.
- `backend/app/services/rebuilder.py`  
  No major behavior change expected; only touch if tests reveal export regressions.
- `backend/tests/test_api.py`  
  Add contract tests for task statuses, `completed_with_errors`, and single-segment retry.
- `backend/tests/test_strategy_integration.py`  
  Add tests for strength mapping, protection classification, and quality-check retry/fail behavior.
- `frontend/src/types.ts`  
  Align `TaskStatusResponse.status` with backend.
- `frontend/src/pages/ProcessingPage.tsx`  
  Treat `completed_with_errors` as a terminal state that moves to compare view.
- `frontend/src/pages/ComparePage.tsx`  
  Implement true single-segment retry flow with polling.
- `frontend/src/api/client.ts`  
  Add `retrySegment(docId, segId, language, strength)` client method.
- `frontend/src/api/mock.ts`  
  Add matching mock retry behavior.
- `frontend/ACCEPTANCE.md`  
  Update only after fresh verification.
- `README.md`  
  Update startup and full acceptance instructions if commands change.
- `docker-compose.yml` and possibly root/frontend Dockerfile if Docker-based frontend startup is expected by PRD.

Create:
- `backend/app/services/strategy.py`  
  Backend adapter around `outputs/strategy` artifacts. Responsible for strength mapping, prompt option lookup, protection classifier calls, and quality check calls.
- `backend/app/services/cleanup.py`  
  Implements `RETENTION_HOURS` deletion from in-memory document/task stores.
- `backend/tests/test_cleanup.py`
- `backend/tests/test_retry_flow.py`
- Optional: `frontend/src/api/taskStatus.ts` if frontend status handling becomes clearer as a helper.

Do not modify:
- Do not add frontend API keys.
- Do not put provider-specific request/response mapping outside `backend/app/providers/provider_a.py`.
- Do not add any user-facing claim of guaranteed detection avoidance.

---

## Task 1: Align Task Status Contract

**Files:**
- Modify: `backend/app/routers/api.py`
- Modify: `backend/app/services/task_runner.py`
- Modify: `frontend/src/types.ts`
- Modify: `frontend/src/pages/ProcessingPage.tsx`
- Test: `backend/tests/test_api.py`

- [ ] Step 1: Add a failing backend test that documents the intended status contract.

Expected contract:
- Initial task status may be `queued`.
- Running status is `processing`.
- Success terminal status is `completed`.
- Partial failure terminal status is `completed_with_errors`.
- Frontend must treat both `completed` and `completed_with_errors` as "go to compare view".

Add to `backend/tests/test_api.py`:

```python
def test_task_status_contract_allows_partial_success(client_with_failing_provider):
    # Use a provider fixture that fails exactly one segment and succeeds others.
    uploaded = client_with_failing_provider.upload_sample_docx(["第一段。", "第二段。", "第三段。"])
    task_id = client_with_failing_provider.start_rewrite(uploaded["doc_id"])

    task = client_with_failing_provider.get(f"/api/tasks/{task_id}").json()

    assert task["status"] == "completed_with_errors"
    assert task["processed"] == task["total"]
    assert any(seg["status"] == "failed" for seg in task["segments_preview"])
```

If existing tests do not have helpers, implement the same test inline using `TestClient`, a sample docx, and monkeypatching `app.providers.factory.get_provider` or `app.services.task_runner.get_provider`.

- [ ] Step 2: Run the failing test.

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_api.py -q
```

Expected: new test fails until failing-provider fixture/helper exists and frontend status handling is not yet updated.

- [ ] Step 3: Implement the minimal backend fixture/helper or monkeypatch in tests.

Use a fake provider:

```python
class OneFailureProvider:
    async def rewrite(self, text, language, strength, options):
        if options["seg_id"] == 1:
            raise RuntimeError("provider failed for test")
        return RewriteResult(
            rewritten_text=f"ok:{text}",
            raw={},
            tokens_used=None,
            provider="test",
        )
```

Patch the import actually used by `task_runner.py`:

```python
monkeypatch.setattr("app.services.task_runner.get_provider", lambda: OneFailureProvider())
```

- [ ] Step 4: Update frontend task status types.

Change `frontend/src/types.ts`:

```ts
export type TaskStatus =
  | "queued"
  | "processing"
  | "completed"
  | "completed_with_errors"
  | "failed";

export interface TaskStatusResponse {
  status: TaskStatus;
  processed: number;
  total: number;
  segments_preview?: Segment[];
}
```

- [ ] Step 5: Update `ProcessingPage` terminal handling.

In `frontend/src/pages/ProcessingPage.tsx`, replace:

```ts
if (t.status === "completed") {
```

with:

```ts
if (t.status === "completed" || t.status === "completed_with_errors") {
```

Keep `failed` as a hard task failure.

- [ ] Step 6: Verify.

Run:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_api.py -q
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm run typecheck
npm run build
```

Expected: backend API tests pass; frontend typecheck/build pass.

---

## Task 2: Add Real Single-Segment Retry

**Files:**
- Modify: `backend/app/routers/api.py`
- Modify: `backend/app/services/task_runner.py`
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/api/mock.ts`
- Modify: `frontend/src/pages/ComparePage.tsx`
- Test: `backend/tests/test_retry_flow.py`

- [ ] Step 1: Write failing backend retry test.

Create `backend/tests/test_retry_flow.py`:

```python
from io import BytesIO

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from app.main import app
from app.models.provider import RewriteResult


def _docx_bytes(paragraphs):
    doc = DocxDocument()
    for text in paragraphs:
        doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    return stream


def test_retry_segment_rewrites_only_failed_segment(monkeypatch):
    calls = []

    class Provider:
        async def rewrite(self, text, language, strength, options):
            calls.append(options["seg_id"])
            if options["seg_id"] == 1 and calls.count(1) == 1:
                raise RuntimeError("first attempt fails")
            return RewriteResult(rewritten_text=f"retry-ok:{text}", raw={}, provider="test")

    monkeypatch.setattr("app.services.task_runner.get_provider", lambda: Provider())
    client = TestClient(app)

    upload = client.post(
        "/api/upload",
        files={"file": ("paper.docx", _docx_bytes(["A", "B", "C"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    ).json()

    task_id = client.post(
        "/api/rewrite",
        json={"doc_id": upload["doc_id"], "language": "zh", "strength": "standard", "protected_seg_ids": []},
    ).json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed_with_errors"

    retry_task_id = client.post(
        f"/api/segments/{upload['doc_id']}/1/retry",
        json={"language": "zh", "strength": "standard"},
    ).json()["task_id"]

    retry_task = client.get(f"/api/tasks/{retry_task_id}").json()
    result = client.get(f"/api/result/{upload['doc_id']}").json()

    assert retry_task["status"] == "completed"
    assert calls[-1] == 1
    assert result["segments"][1]["status"] == "done"
    assert result["segments"][1]["rewritten"] == "retry-ok:B"
```

- [ ] Step 2: Run and confirm failure.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_retry_flow.py -q
```

Expected: fails because `/api/segments/{doc_id}/{seg_id}/retry` does not exist.

- [ ] Step 3: Refactor task runner to support selected segment IDs.

Change `run_rewrite_task(...)` signature to include optional `target_seg_ids: list[int] | None = None`.

Behavior:
- Full rewrite: process all non-protected segments.
- Segment retry: process only requested segment IDs; reset those segments to `pending` before retry; do not modify other segment statuses or rewritten text.
- If a requested segment is protected, mark it `skipped` and do not call provider.

Core logic:

```python
target_id_set = set(target_seg_ids) if target_seg_ids is not None else None
targets = [
    segment
    for segment in document.segments
    if not segment.protected and (target_id_set is None or segment.seg_id in target_id_set)
]
task["total"] = len(targets) + protected_count_for_this_run
```

- [ ] Step 4: Add retry endpoint.

In `backend/app/routers/api.py` add request model:

```python
class SegmentRetryRequest(BaseModel):
    language: Literal["zh", "en"]
    strength: Literal["light", "standard", "strong"]
```

Add endpoint:

```python
@router.post("/segments/{doc_id}/{seg_id}/retry")
async def retry_segment(doc_id: str, seg_id: int, request: SegmentRetryRequest, background_tasks: BackgroundTasks):
    document = DOCUMENTS.get(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not any(segment.seg_id == seg_id for segment in document.segments):
        raise HTTPException(status_code=404, detail="Segment not found.")

    task_id = str(uuid.uuid4())
    TASKS[task_id] = {
        "task_id": task_id,
        "doc_id": doc_id,
        "status": "queued",
        "processed": 0,
        "total": 1,
        "logs": [],
    }
    background_tasks.add_task(
        run_rewrite_task,
        task_id,
        doc_id,
        request.language,
        request.strength,
        [],
        [seg_id],
    )
    return {"task_id": task_id}
```

- [ ] Step 5: Update frontend API interface.

In `frontend/src/api/client.ts` add:

```ts
retrySegment(docId: string, segId: number, body: { language: Language; strength: Strength }): Promise<RewriteResponse>;
```

Implement in `HttpApiClient`:

```ts
async retrySegment(docId: string, segId: number, body: { language: Language; strength: Strength }): Promise<RewriteResponse> {
  const res = await fetch(`/api/segments/${docId}/${segId}/retry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return asJson<RewriteResponse>(res);
}
```

- [ ] Step 6: Update `ComparePage` retry to poll.

Change `handleRetry`:
- Accept the failed segment.
- Call `api.retrySegment`.
- Poll `api.getTask(task_id)` until `completed` or `completed_with_errors`.
- Then call `api.getResult`.
- Show error only on `failed` or thrown exception.

Use the current document language and the original selected strength if available. If `ComparePage` does not have strength prop, add it from `App.tsx` so retries use the same user-selected strength instead of hard-coded `standard`.

- [ ] Step 7: Update `frontend/src/api/mock.ts` with the same method.

Mock behavior:
- Locate `segId`.
- Replace `rewritten` with deterministic mock text.
- Set `status = "done"`.
- Return `{ task_id: "mock-retry-..." }`.

- [ ] Step 8: Verify.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_retry_flow.py tests/test_api.py -q
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm run typecheck
npm run build
```

Expected: retry test passes; frontend builds.

---

## Task 3: Integrate DeepSeek Strategy Artifacts Into Backend

**Files:**
- Create: `backend/app/services/strategy.py`
- Modify: `backend/app/services/parser.py`
- Modify: `backend/app/services/task_runner.py`
- Modify: `backend/app/providers/provider_a.py`
- Test: `backend/tests/test_strategy_integration.py`

- [ ] Step 1: Write failing strength mapping tests.

Create `backend/tests/test_strategy_integration.py`:

```python
from app.services.strategy import map_strength_for_strategy, build_rewrite_options


def test_strength_mapping_matches_frontend_contract():
    assert map_strength_for_strategy("light") == "mild"
    assert map_strength_for_strategy("standard") == "standard"
    assert map_strength_for_strategy("strong") == "aggressive"


def test_rewrite_options_include_strategy_params():
    options = build_rewrite_options(seg_id=2, segment_type="paragraph", language="zh", strength="strong")

    assert options["strategy_strength"] == "aggressive"
    assert options["temperature"] == 0.8
    assert options["top_p"] == 0.95
    assert "prompt_profile" in options
```

- [ ] Step 2: Run and confirm failure.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_strategy_integration.py -q
```

Expected: fails because `app.services.strategy` does not exist.

- [ ] Step 3: Implement `backend/app/services/strategy.py`.

Implementation requirements:
- Do not import Markdown prompts as executable code.
- Keep a small backend-local config table matching DeepSeek docs.
- Use `light/standard/strong` as API contract and map to `mild/standard/aggressive` internally.

Suggested implementation:

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

StrategyStrength = Literal["mild", "standard", "aggressive"]
ApiStrength = Literal["light", "standard", "strong"]

STRENGTH_MAP: dict[str, StrategyStrength] = {
    "light": "mild",
    "standard": "standard",
    "strong": "aggressive",
}

PARAMS = {
    "mild": {"temperature": 0.3, "top_p": 0.85},
    "standard": {"temperature": 0.6, "top_p": 0.90},
    "aggressive": {"temperature": 0.8, "top_p": 0.95},
}

PROMPT_PROFILE = {
    "zh": {
        "mild": "zh_light_academic_polish",
        "standard": "zh_standard_academic_rewrite",
        "aggressive": "zh_strong_academic_rewrite",
    },
    "en": {
        "mild": "en_light_academic_polish",
        "standard": "en_standard_academic_rewrite",
        "aggressive": "en_strong_academic_rewrite",
    },
}


def map_strength_for_strategy(strength: str) -> StrategyStrength:
    try:
        return STRENGTH_MAP[strength]
    except KeyError as exc:
        raise ValueError(f"Unsupported strength: {strength}") from exc


def build_rewrite_options(seg_id: int, segment_type: str, language: str, strength: str) -> dict:
    strategy_strength = map_strength_for_strategy(strength)
    params = PARAMS[strategy_strength]
    return {
        "seg_id": seg_id,
        "segment_type": segment_type,
        "strategy_strength": strategy_strength,
        "temperature": params["temperature"],
        "top_p": params["top_p"],
        "prompt_profile": PROMPT_PROFILE.get(language, PROMPT_PROFILE["zh"])[strategy_strength],
    }
```

- [ ] Step 4: Add protection classifier integration test.

Add to `backend/tests/test_strategy_integration.py`:

```python
from app.services.strategy import classify_protection


def test_classify_protection_marks_reference_entries():
    result = classify_protection("[1] 张三. 某研究[J]. 2020.", seg_type="paragraph")

    assert result.is_protected is True
```

- [ ] Step 5: Implement classifier loading in `strategy.py`.

Make `outputs/strategy/protected_rules.py` importable without moving files:

```python
import importlib.util

ROOT = Path(__file__).resolve().parents[3]
PROTECTED_RULES_PATH = ROOT / "outputs" / "strategy" / "protected_rules.py"

def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

_protected_rules = _load_module(PROTECTED_RULES_PATH, "protected_rules_strategy")

def classify_protection(text: str, seg_type: str, level: int | None = None):
    classifier = _protected_rules.ProtectionClassifier()
    segment_info = _protected_rules.SegmentInfo(text=text, seg_type=seg_type, level=level)
    return classifier.classify(segment_info)
```

- [ ] Step 6: Apply classifier in parser.

In `backend/app/services/parser.py`, after creating each non-empty segment, call:

```python
from app.services.strategy import classify_protection

result = classify_protection(text, seg_type=segment.type, level=segment.level)
segment.protected = result.is_protected
if result.reason:
    segment.error = None
```

Do not expose classifier reasons in `error`; if needed later, add `meta`.

- [ ] Step 7: Pass strategy options to provider.

In `task_runner.py`, replace raw options:

```python
options={"seg_id": segment.seg_id, "segment_type": segment.type}
```

with:

```python
options=build_rewrite_options(
    seg_id=segment.seg_id,
    segment_type=segment.type,
    language=language,
    strength=strength,
)
```

Import `build_rewrite_options`.

- [ ] Step 8: Update provider payload to include strategy params.

In `backend/app/providers/provider_a.py`, keep TODO but include options fields in payload:

```python
payload = {
    "text": text,
    "language": language,
    "strength": options.get("strategy_strength", strength),
    "temperature": options.get("temperature"),
    "top_p": options.get("top_p"),
    "prompt_profile": options.get("prompt_profile"),
    "options": options,
}
```

- [ ] Step 9: Integrate quality checker after rewrite.

Add `check_quality(original, rewritten, language, strength)` helper in `strategy.py`, loading `outputs/strategy/quality_check.py`.

In `task_runner.py`, after provider rewrite:
- Call quality check.
- If action is `fail`, mark segment failed with concise error.
- If action is `retry`, raise a retryable exception so tenacity retries.
- If action is `pass`, save rewritten text.

Keep this YAGNI: one check after each provider call; no detect loop until real provider detect fields are known.

- [ ] Step 10: Verify.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_strategy_integration.py tests/test_api.py tests/test_retry_flow.py -q
```

Expected: strategy integration tests and existing API flow pass.

---

## Task 4: Implement Retention Cleanup

**Files:**
- Create: `backend/app/services/cleanup.py`
- Modify: `backend/app/services/store.py`
- Modify: `backend/app/routers/api.py`
- Modify: `backend/app/services/task_runner.py`
- Test: `backend/tests/test_cleanup.py`

- [ ] Step 1: Write failing cleanup test.

Create `backend/tests/test_cleanup.py`:

```python
import time

from app.models.document import Document, Segment
from app.services.cleanup import cleanup_expired_items
from app.services.store import DOCUMENTS, TASKS


def test_cleanup_removes_completed_documents_when_retention_zero(monkeypatch):
    DOCUMENTS.clear()
    TASKS.clear()
    DOCUMENTS["doc-1"] = Document(
        doc_id="doc-1",
        filename="paper.txt",
        segments=[Segment(seg_id=0, type="paragraph", text="A")],
    )
    TASKS["task-1"] = {
        "task_id": "task-1",
        "doc_id": "doc-1",
        "status": "completed",
        "processed": 1,
        "total": 1,
        "finished_at": time.time() - 1,
    }
    monkeypatch.setenv("RETENTION_HOURS", "0")

    cleanup_expired_items()

    assert "doc-1" not in DOCUMENTS
    assert "task-1" not in TASKS
```

- [ ] Step 2: Run and confirm failure.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_cleanup.py -q
```

Expected: fails because cleanup module does not exist.

- [ ] Step 3: Implement cleanup.

Create `backend/app/services/cleanup.py`:

```python
import time

from app.config import get_settings
from app.services.store import DOCUMENTS, TASKS

TERMINAL_STATUSES = {"completed", "completed_with_errors", "failed"}


def cleanup_expired_items(now: float | None = None) -> None:
    settings = get_settings()
    current = time.time() if now is None else now
    retention_seconds = max(settings.retention_hours, 0) * 3600

    expired_doc_ids = set()
    for task_id, task in list(TASKS.items()):
        if task.get("status") not in TERMINAL_STATUSES:
            continue
        finished_at = task.get("finished_at")
        if finished_at is None:
            continue
        if retention_seconds == 0 or current - finished_at >= retention_seconds:
            expired_doc_ids.add(task.get("doc_id"))
            TASKS.pop(task_id, None)

    for doc_id in expired_doc_ids:
        DOCUMENTS.pop(doc_id, None)
```

- [ ] Step 4: Call cleanup opportunistically.

Call `cleanup_expired_items()`:
- At the beginning of `/api/upload`.
- After `run_rewrite_task` marks `finished_at`.
- Before `/api/result` and `/api/export`, knowing that `RETENTION_HOURS=0` may make immediate result/export impossible if cleanup runs too soon.

Important product decision:
- For MVP usability, do not delete immediately before the user can view/export. Prefer cleanup on next upload or next server activity after a short grace window, or set default retention to `1` hour. If retaining PRD default `0`, update README to explain that in-memory cleanup is opportunistic and final export should occur before next cleanup.

Recommended compromise:
- Change default `RETENTION_HOURS=1` in `.env.example` for demo usability.
- Document that production can set `0` for immediate cleanup after export.

- [ ] Step 5: Verify.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest tests/test_cleanup.py tests/test_api.py -q
```

Expected: cleanup tests pass and API flow still permits result/export in normal tests.

---

## Task 5: Update Acceptance Docs and Run Full Verification

**Files:**
- Modify: `frontend/ACCEPTANCE.md`
- Modify: `README.md`
- Optional modify: `docker-compose.yml`

- [ ] Step 1: Run backend verification.

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest
```

Expected: all backend tests pass.

- [ ] Step 2: Run frontend verification.

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm run typecheck
npm run build
```

Expected: both pass.

- [ ] Step 3: Run strategy compile verification.

```bash
cd /Users/qianfufu/Desktop/skills_distill
python3 -m py_compile outputs/strategy/protected_rules.py outputs/strategy/quality_check.py
```

Expected: no output and exit code 0.

- [ ] Step 4: Run frontend dependency audit.

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm audit --audit-level=moderate
```

Expected now may still report Vite/esbuild moderate vulnerabilities. If so:
- Do not run `npm audit fix --force` blindly.
- Record it in `frontend/ACCEPTANCE.md` as a known dev-server dependency risk.
- If choosing to fix, upgrade Vite intentionally and rerun build/typecheck.

- [ ] Step 5: Run compliance scan.

```bash
cd /Users/qianfufu/Desktop/skills_distill
rg -n "保证通过|100% 通过|保证不被检测|API_KEY|REWRITE_API_KEY|Bearer|sk-[A-Za-z0-9]" frontend/dist backend/app outputs/strategy README.md docker-compose.yml
```

Expected:
- No real API keys.
- `REWRITE_API_KEY` only appears in backend config/docs.
- No user-facing guarantee language in `frontend/dist`.

- [ ] Step 6: Start backend and frontend for manual smoke test.

Backend:

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend, in another terminal:

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
cp .env.example .env
printf "VITE_USE_MOCK=false\nVITE_API_TARGET=http://localhost:8000\n" > .env
npm run dev
```

Manual smoke:
- Upload a small `.docx`.
- Confirm segment count appears.
- Select language/strength.
- Start rewrite.
- Confirm progress reaches compare view.
- Confirm protected segment remains unchanged.
- Confirm export `.docx` downloads.

- [ ] Step 7: Update `frontend/ACCEPTANCE.md`.

Change statuses from `⏳` to:
- `✅` only if freshly verified.
- `⚠️` if partially implemented with known risk.
- `❌` if still missing.

Must include exact commands and outcomes.

- [ ] Step 8: Update `README.md`.

Add:
- How to run backend.
- How to run frontend against backend.
- How to use mock mode.
- Known limitations:
  - Real third-party provider still needs vendor field mapping.
  - PDF complex layout is text-level only.
  - Docker CLI availability may vary locally.
  - Dependency audit status.

---

## Task 6: Optional Dependency Security Fix

**Files:**
- Modify: `frontend/package.json`
- Modify: `frontend/package-lock.json`

- [ ] Step 1: Inspect current Vite version.

```bash
cd /Users/qianfufu/Desktop/skills_distill/frontend
npm ls vite esbuild
```

- [ ] Step 2: Choose one of two paths.

Path A, document risk:
- Keep current Vite.
- Record `npm audit` finding as dev-server-only moderate risk.
- Suitable for MVP local prototype.

Path B, upgrade:
- Upgrade Vite to latest compatible major.
- Rerun `npm install`.
- Rerun `npm run typecheck`, `npm run build`, `npm audit --audit-level=moderate`.
- Fix any Vite config breakage.

Do not use `npm audit fix --force` without reviewing the Vite major upgrade.

---

## Completion Criteria

The work is complete only when all are true:

- Backend tests pass with new retry, strategy, cleanup tests.
- Frontend build and typecheck pass.
- `ProcessingPage` reaches compare view for both `completed` and `completed_with_errors`.
- Failed segments can be retried one at a time and then refresh in the compare view.
- Strategy strength mapping is explicit: `light -> mild`, `standard -> standard`, `strong -> aggressive`.
- Protection classifier marks obvious reference/code/formula-like segments protected during parsing.
- Quality checker participates in rewrite retry/fail decisions.
- `RETENTION_HOURS` behavior is implemented and documented.
- `frontend/ACCEPTANCE.md` contains fresh evidence, not optimistic claims.
- No frontend production artifact contains API keys or forbidden guarantee language.

## Suggested Execution Order

1. Task 1: Status contract.
2. Task 2: Single-segment retry.
3. Task 3: Strategy integration.
4. Task 4: Retention cleanup.
5. Task 5: Full verification and docs.
6. Task 6: Dependency audit handling.

This order keeps the user-visible broken flow first, then integrates DeepSeek strategy, then closes privacy and documentation.
