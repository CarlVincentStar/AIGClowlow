"""Reproducible real-HTTP acceptance matrix for supported upload formats.

The script creates small temporary fixtures, exercises the running FastAPI
service, prints JSON results, and removes every created document through the
public delete endpoint. It refuses to run unless the backend provider is Mock,
so an acceptance check cannot spend external API calls accidentally.

Usage from the repository root::

    SMOKE_API=http://127.0.0.1:8000 \
      /path/to/python backend/tools/acceptance_format_matrix.py \
      --json-output outputs/evaluation/v1.8-real-mode/format-matrix-results.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import fitz
import httpx
from docx import Document as DocxDocument


API = os.getenv("SMOKE_API", "http://127.0.0.1:8000")
TERMINAL = {"completed", "completed_with_errors", "failed"}
MATRIX_TERMINAL = {"completed", "completed_with_errors"}
CORRUPTED_DOCX_DETAIL = "无法读取 DOCX 文件，请确认文件未损坏。"


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    document = DocxDocument()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(path)


def _build_fixtures(directory: Path) -> list[tuple[str, Path, str]]:
    english_docx = directory / "english-paper.docx"
    _write_docx(
        english_docx,
        [
            "This study evaluates coherent light-field control under noisy measurements.",
            "However, the comparison remains limited by the available calibration data.",
        ],
    )

    chinese_docx = directory / "中文文件名论文.docx"
    _write_docx(
        chinese_docx,
        [
            "本研究讨论结构光场调控，并保留数字 2026 与引用 [1]。",
            "然而，现有实验结果仍需要进一步复核。",
        ],
    )

    chinese_txt = directory / "sample.txt"
    chinese_txt.write_text(
        "本研究讨论可复现的语言润色。\n\n然而，结果仍需人工核对。",
        encoding="utf-8",
    )

    english_pdf = directory / "english-paper.pdf"
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text(
        (72, 72),
        "English PDF acceptance sample. Results require human review.",
    )
    pdf.save(english_pdf)
    pdf.close()

    corrupted = directory / "corrupted.docx"
    corrupted.write_bytes(b"PK\x03\x04not-a-valid-office-package")

    return [
        ("english_docx", english_docx, "en"),
        ("txt", chinese_txt, "zh"),
        ("pdf", english_pdf, "en"),
        ("chinese_filename_docx", chinese_docx, "zh"),
        ("corrupted_docx", corrupted, "zh"),
    ]


async def _valid_journey(
    client: httpx.AsyncClient,
    case: str,
    path: Path,
    language: str,
) -> dict:
    result: dict = {"case": case, "filename": path.name}
    doc_id: str | None = None
    try:
        with path.open("rb") as source:
            upload = await client.post(
                f"{API}/api/upload", files={"file": (path.name, source)}
            )
        result["upload_status"] = upload.status_code
        upload.raise_for_status()
        payload = upload.json()
        doc_id = payload["doc_id"]
        result["segments"] = payload["segment_count"]

        diagnostics = await client.get(
            f"{API}/api/documents/{doc_id}/diagnostics"
        )
        result["diagnostics_status"] = diagnostics.status_code
        diagnostics.raise_for_status()

        rewrite = await client.post(
            f"{API}/api/rewrite",
            json={
                "doc_id": doc_id,
                "language": language,
                "strength": "standard",
                "protected_seg_ids": [],
            },
        )
        result["rewrite_status"] = rewrite.status_code
        rewrite.raise_for_status()
        task_id = rewrite.json()["task_id"]

        status = "queued"
        for _ in range(200):
            task = await client.get(f"{API}/api/tasks/{task_id}")
            task.raise_for_status()
            status = task.json()["status"]
            if status in TERMINAL:
                break
            await asyncio.sleep(0.05)
        result["terminal_status"] = status

        document = await client.get(f"{API}/api/result/{doc_id}")
        document.raise_for_status()
        segments = document.json()["segments"]
        result["segment_statuses"] = {
            state: sum(row["status"] == state for row in segments)
            for state in ("done", "skipped", "failed")
        }

        accepted = await client.post(f"{API}/api/segments/{doc_id}/accept-all")
        result["accept_all_status"] = accepted.status_code
        accepted.raise_for_status()
        result["accepted_count"] = accepted.json()["updated"]

        exports: dict = {}
        for output_format in ("docx", "txt"):
            exported = await client.post(
                f"{API}/api/export",
                json={"doc_id": doc_id, "format": output_format},
            )
            exports[output_format] = {
                "status": exported.status_code,
                "bytes": len(exported.content),
                "content_type": exported.headers.get("content-type"),
            }

        package = await client.post(
            f"{API}/api/export-package",
            json={"doc_id": doc_id, "format": "docx"},
        )
        bad_member = None
        members: list[str] = []
        if package.status_code == 200:
            with zipfile.ZipFile(BytesIO(package.content)) as archive:
                bad_member = archive.testzip()
                members = archive.namelist()
        exports["zip"] = {
            "status": package.status_code,
            "bytes": len(package.content),
            "testzip": bad_member,
            "member_count": len(members),
        }
        result["exports"] = exports

        deleted = await client.delete(f"{API}/api/documents/{doc_id}")
        result["delete_status"] = deleted.status_code
        deleted.raise_for_status()
        result["deleted"] = deleted.json()["deleted"]
        doc_id = None
        return result
    finally:
        if doc_id is not None:
            await client.delete(f"{API}/api/documents/{doc_id}")


async def _run() -> list[dict]:
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        health = await client.get(f"{API}/health")
        health.raise_for_status()
        settings = await client.get(f"{API}/api/settings")
        settings.raise_for_status()
        if settings.json().get("rewrite_provider") != "mock":
            raise RuntimeError(
                "acceptance format matrix requires rewrite_provider=mock; "
                "refusing to spend external provider calls"
            )

        with tempfile.TemporaryDirectory(prefix="v18-format-matrix-") as raw_dir:
            fixtures = _build_fixtures(Path(raw_dir))
            results: list[dict] = []
            for case, path, language in fixtures[:-1]:
                results.append(
                    await _valid_journey(client, case, path, language)
                )

            case, corrupted, _ = fixtures[-1]
            with corrupted.open("rb") as source:
                response = await client.post(
                    f"{API}/api/upload",
                    files={"file": (corrupted.name, source)},
                )
            results.append(
                {
                    "case": case,
                    "filename": corrupted.name,
                    "upload_status": response.status_code,
                    "detail": response.json().get("detail"),
                }
            )
            return results


def _matrix_passed(results: list[dict]) -> bool:
    valid = results[:-1]
    corrupt = results[-1]
    return all(
        row.get("upload_status") == 200
        and row.get("segments", 0) > 0
        and row.get("diagnostics_status") == 200
        and row.get("rewrite_status") == 200
        and row.get("terminal_status") in MATRIX_TERMINAL
        and row.get("accept_all_status") == 200
        and row.get("accepted_count")
        == row.get("segment_statuses", {}).get("done")
        and all(
            row.get("exports", {}).get(kind, {}).get("status") == 200
            and row.get("exports", {}).get(kind, {}).get("bytes", 0) > 0
            for kind in ("docx", "txt", "zip")
        )
        and row.get("exports", {}).get("zip", {}).get("testzip") is None
        and row.get("exports", {}).get("zip", {}).get("member_count") == 4
        and row.get("delete_status") == 200
        and row.get("deleted") is True
        for row in valid
    ) and (
        corrupt.get("upload_status") == 400
        and corrupt.get("detail") == CORRUPTED_DOCX_DETAIL
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()
    results = asyncio.run(_run())
    rendered = json.dumps(results, ensure_ascii=False, indent=2)
    print(rendered)
    if args.json_output:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(rendered + "\n", encoding="utf-8")
        print(f"json={args.json_output}")
    passed = _matrix_passed(results)
    print("FORMAT MATRIX PASS" if passed else "FORMAT MATRIX FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
