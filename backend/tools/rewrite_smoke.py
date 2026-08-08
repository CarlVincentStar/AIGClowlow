"""Repeatable rewrite smoke test against a running backend.

Uploads a small bilingual-ish academic sample, runs a standard rewrite, and
prints original / rewritten / quality_report for each segment so a human can
eyeball real rewrite quality.

Safety: defaults to MOCK. It will not spend real API calls unless the configured
provider is already a real one AND ``V0_5_RUN_REAL_PROVIDER=1`` is set. The API
key is never read or printed here; it stays in the backend.

Usage:
    # mock (safe default)
    .venv/bin/python tools/rewrite_smoke.py

    # real provider (only when you want to spend API calls)
    V0_5_RUN_REAL_PROVIDER=1 .venv/bin/python tools/rewrite_smoke.py
"""

import asyncio
import json
import os
from pathlib import Path

import httpx


API = os.getenv("SMOKE_API", "http://localhost:8000")
RUN_REAL = os.getenv("V0_5_RUN_REAL_PROVIDER") == "1"

SAMPLE_TEXT = """因此，该方法具有重要作用，并对后续研究具有重要意义。

综上所述，数字化转型显著影响企业绩效，但不同样本之间仍存在差异。"""


def should_switch_to_mock(settings: dict, run_real: bool) -> bool:
    """Whether to temporarily force ``mock`` for a safe local smoke run.

    Returns True only when the caller did not explicitly request a real run and
    the backend is currently on a non-mock provider. This is what makes the
    safe default real: instead of merely refusing to run, the script switches to
    mock and restores the original settings afterwards.
    """
    return not run_real and settings.get("rewrite_provider") != "mock"


def restore_payload(settings: dict) -> dict:
    """Settings payload used to restore the backend after a mock-switched run.

    Deliberately excludes ``rewrite_api_key``: ``POST /api/settings`` keeps the
    already-configured backend key when no new key is supplied, so the key never
    needs to be read or echoed by this script.
    """
    return {
        "rewrite_provider": settings.get("rewrite_provider", "mock"),
        "rewrite_api_base_url": settings.get("rewrite_api_base_url", ""),
        "rewrite_model": settings.get("rewrite_model", "deepseek-chat"),
        "rewrite_quality_check": bool(settings.get("rewrite_quality_check", False)),
    }


def schema_has_segment_quality_report(schema: dict) -> bool:
    """Return True only when the running OpenAPI schema exposes Segment.quality_report."""
    try:
        props = schema["components"]["schemas"]["Segment"]["properties"]
    except KeyError:
        return False
    return "quality_report" in props


async def assert_running_backend_is_current(client: httpx.AsyncClient) -> None:
    """Fail before smoke work if localhost still points at an old backend."""
    response = await client.get(f"{API}/openapi.json")
    response.raise_for_status()
    schema = response.json()
    if not schema_has_segment_quality_report(schema):
        raise RuntimeError(
            "Running backend OpenAPI schema does not include Segment.quality_report. "
            "The service on SMOKE_API is stale; restart backend before running smoke."
        )


def assert_result_rows_have_quality_reports(rows: list[dict]) -> None:
    """Prevent stale backend smoke output from overwriting the latest fixture."""
    missing = [
        row.get("seg_id")
        for row in rows
        if row.get("quality_report") is None
    ]
    if missing:
        raise RuntimeError(
            "Smoke result rows are missing quality_report for seg_id(s): "
            + ", ".join(str(seg_id) for seg_id in missing)
        )


async def main() -> None:
    # trust_env=False disables proxy/env handling that breaks localhost smoke
    # requests in some local/proxy environments (observed RemoteProtocolError;
    # a direct trust_env=False client succeeded).
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        await assert_running_backend_is_current(client)
        settings = (await client.get(f"{API}/api/settings")).json()
        original_settings = settings
        switched_to_mock = False
        if should_switch_to_mock(settings, RUN_REAL):
            await client.post(
                f"{API}/api/settings",
                json={
                    "rewrite_provider": "mock",
                    "rewrite_api_base_url": "",
                    "rewrite_model": settings.get("rewrite_model", "deepseek-chat"),
                    "rewrite_quality_check": False,
                },
            )
            switched_to_mock = True
            print("Temporarily switched provider to mock for safe smoke test.")

        try:
            files = {
                "file": ("v0.5-smoke.txt", SAMPLE_TEXT.encode("utf-8"), "text/plain")
            }
            upload = (await client.post(f"{API}/api/upload", files=files)).json()
            rewrite = (
                await client.post(
                    f"{API}/api/rewrite",
                    json={
                        "doc_id": upload["doc_id"],
                        "language": "zh",
                        "strength": "standard",
                        "protected_seg_ids": [],
                    },
                )
            ).json()
            task_id = rewrite["task_id"]
            for _ in range(60):
                task = (await client.get(f"{API}/api/tasks/{task_id}")).json()
                if task["status"] in {"completed", "completed_with_errors", "failed"}:
                    break
                await asyncio.sleep(0.5)

            result = (await client.get(f"{API}/api/result/{upload['doc_id']}")).json()
            rows = []
            for seg in result["segments"]:
                rows.append(
                    {
                        "seg_id": seg["seg_id"],
                        "status": seg["status"],
                        "original": seg["text"],
                        "rewritten": seg.get("rewritten"),
                        "quality_report": seg.get("quality_report"),
                    }
                )
            assert_result_rows_have_quality_reports(rows)
            print(json.dumps(rows, ensure_ascii=False, indent=2))

            out_dir = Path(__file__).resolve().parents[2] / "outputs" / "test-fixtures"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / "v0.5-rewrite-smoke-latest.json"
            out_path.write_text(
                json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"Wrote {out_path}")
        finally:
            if switched_to_mock:
                await client.post(
                    f"{API}/api/settings", json=restore_payload(original_settings)
                )
                print("Restored original provider settings after smoke test.")


if __name__ == "__main__":
    asyncio.run(main())
