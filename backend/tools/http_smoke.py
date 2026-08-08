"""Repeatable end-to-end HTTP smoke for the main pipeline.

Exercises the real ``upload -> rewrite -> poll -> result -> summary ->
evaluation -> export(txt/docx/zip) -> delete`` flow against a running backend and
prints a short PASS/FAIL summary.

Design constraints (see docs/reviews/2026-06-27-...):
- Does NOT write any repo fixture; output goes to stdout only.
- Never reads or prints the API key (settings responses only expose a boolean).
- Safe by default: if the backend is on a real provider and you did not opt in
  with ``HTTP_SMOKE_RUN_REAL=1``, it temporarily switches to mock and restores
  the original settings afterwards, so a smoke run never spends real API calls.

Usage:
    ./start.sh --no-front --no-open          # in one terminal
    backend/.venv/bin/python backend/tools/http_smoke.py   # in another

    SMOKE_API=http://127.0.0.1:8000 backend/.venv/bin/python backend/tools/http_smoke.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from io import BytesIO

import httpx
from docx import Document as DocxDocument

API = os.getenv("SMOKE_API", "http://127.0.0.1:8000")
RUN_REAL = os.getenv("HTTP_SMOKE_RUN_REAL") == "1"
DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

TABLE_CELLS = ["指标甲", "指标乙", "数值丙", "数值丁"]


def _sample_docx() -> bytes:
    """A small docx with a heading, two paragraphs, and a 2x2 table.

    The table lets the smoke verify the P2-4 fix (TXT export keeps table cells)
    through the real HTTP path, not just unit tests.
    """
    doc = DocxDocument()
    doc.add_heading("数字化转型研究", level=1)
    doc.add_paragraph("因此，该方法具有重要作用，并对后续研究具有重要意义。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = TABLE_CELLS[0]
    table.cell(0, 1).text = TABLE_CELLS[1]
    table.cell(1, 0).text = TABLE_CELLS[2]
    table.cell(1, 1).text = TABLE_CELLS[3]
    doc.add_paragraph("综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def _check(label: str, ok: bool, detail: str = "") -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise AssertionError(f"smoke step failed: {label} {detail}")


async def _restore_settings(client: httpx.AsyncClient, settings: dict) -> None:
    # Excludes rewrite_api_key on purpose: a blank submit keeps the saved key,
    # so the script never has to read or echo the secret.
    await client.post(
        f"{API}/api/settings",
        json={
            "rewrite_provider": settings.get("rewrite_provider", "mock"),
            "rewrite_api_base_url": settings.get("rewrite_api_base_url", ""),
            "rewrite_model": settings.get("rewrite_model", "deepseek-chat"),
            "rewrite_quality_check": bool(settings.get("rewrite_quality_check", False)),
        },
    )


async def run() -> None:
    # trust_env=False avoids local proxy env vars breaking loopback requests.
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        print(f"HTTP smoke against {API}")

        health = await client.get(f"{API}/health")
        _check("GET /health", health.status_code == 200 and health.json().get("status") == "ok")

        settings = (await client.get(f"{API}/api/settings")).json()
        switched = False
        if not RUN_REAL and settings.get("rewrite_provider") != "mock":
            await client.post(
                f"{API}/api/settings",
                json={
                    "rewrite_provider": "mock",
                    "rewrite_api_base_url": "",
                    "rewrite_model": settings.get("rewrite_model", "deepseek-chat"),
                    "rewrite_quality_check": False,
                },
            )
            switched = True
            print("  (temporarily switched provider to mock for a safe smoke run)")

        doc_id = None
        try:
            upload = await client.post(
                f"{API}/api/upload",
                files={"file": ("smoke.docx", _sample_docx(), DOCX_MEDIA)},
            )
            _check("POST /api/upload", upload.status_code == 200)
            doc_id = upload.json()["doc_id"]
            seg_count = upload.json()["segment_count"]
            _check("upload returned segments", seg_count > 0, f"{seg_count} segments")

            rewrite = await client.post(
                f"{API}/api/rewrite",
                json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
            )
            _check("POST /api/rewrite", rewrite.status_code == 200)
            task_id = rewrite.json()["task_id"]

            # Active-task guard: a second rewrite while the first is in flight may
            # race and return 409; if the first already finished it returns 200.
            # Either is acceptable — we only assert it is never a 5xx.
            guard = await client.post(
                f"{API}/api/rewrite",
                json={"doc_id": doc_id, "language": "zh", "strength": "standard", "protected_seg_ids": []},
            )
            _check("second /api/rewrite handled (200 or 409)", guard.status_code in {200, 409}, f"status {guard.status_code}")

            terminal = {"completed", "completed_with_errors", "failed"}
            status = "queued"
            deadline = time.time() + 60
            while time.time() < deadline:
                task = (await client.get(f"{API}/api/tasks/{task_id}")).json()
                status = task["status"]
                if status in terminal:
                    break
                await asyncio.sleep(0.4)
            _check("task reached terminal status", status in terminal, status)

            result = (await client.get(f"{API}/api/result/{doc_id}")).json()
            statuses = [seg["status"] for seg in result["segments"]]
            done = sum(1 for s in statuses if s == "done")
            _check("GET /api/result", len(statuses) == seg_count, f"{done} done / {len(statuses)} total")

            summary = await client.get(f"{API}/api/result/{doc_id}/summary")
            _check("GET /api/result/{id}/summary", summary.status_code == 200)

            evaluation = await client.get(f"{API}/api/result/{doc_id}/evaluation")
            _check("GET /api/result/{id}/evaluation", evaluation.status_code == 200)

            txt = await client.post(f"{API}/api/export", json={"doc_id": doc_id, "format": "txt"})
            txt_body = txt.content.decode("utf-8")
            _check("POST /api/export txt", txt.status_code == 200, f"{len(txt.content)} bytes")
            missing = [c for c in TABLE_CELLS if c not in txt_body]
            _check("txt export includes table cells (P2-4)", not missing, f"missing={missing}")

            docx = await client.post(f"{API}/api/export", json={"doc_id": doc_id, "format": "docx"})
            _check(
                "POST /api/export docx",
                docx.status_code == 200 and docx.headers.get("content-type", "").startswith(DOCX_MEDIA),
                f"{len(docx.content)} bytes",
            )

            pkg = await client.post(f"{API}/api/export-package", json={"doc_id": doc_id, "format": "docx"})
            import zipfile

            members = zipfile.ZipFile(BytesIO(pkg.content)).namelist() if pkg.status_code == 200 else []
            _check("POST /api/export-package zip", pkg.status_code == 200 and len(members) == 4, f"members={members}")

            deleted = await client.delete(f"{API}/api/documents/{doc_id}")
            _check("DELETE /api/documents/{id}", deleted.status_code == 200 and deleted.json().get("deleted") is True)
            doc_id = None  # already deleted
        finally:
            if switched:
                await _restore_settings(client, settings)
                print("  (restored original provider settings)")
            if doc_id is not None:
                # Best-effort cleanup if the run failed before delete.
                await client.delete(f"{API}/api/documents/{doc_id}")

    print("SMOKE PASS")


def main() -> int:
    try:
        asyncio.run(run())
        return 0
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        print(f"SMOKE ERROR: cannot reach backend at {API} ({exc}). Is ./start.sh running?", file=sys.stderr)
        return 2
    except AssertionError as exc:
        print(f"SMOKE FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
