"""Deterministic agent-runtime HTTP smoke.

Uploads a fixture, creates a deterministic agent run, follows public events
through a final-review checkpoint, reads the result, deletes the document, and
writes a JSON summary. This proves orchestration only. It does not claim rewrite
quality or any external detection-rate effect.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

FIXTURE = Path("outputs/test-fixtures/light_field_control_ai_generated_v1.docx")
DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
SENSITIVE = ("api_key", "authorization", "style_sample", "segment_text", "rewritten_text")
_RESOLUTION_PREFERENCE = (
    "enter_manual_review",
    "end_run_for_manual_review",
    "keep_original",
    "continue_without_failed_segments",
    "retry_selected_within_budget",
)


def _pick_resolution(checkpoint: dict[str, Any]) -> str:
    allowed = [item for item in checkpoint.get("allowed_resolutions") or [] if isinstance(item, str)]
    if not allowed:
        raise AssertionError(f"checkpoint has no allowed resolutions: {checkpoint}")
    for candidate in _RESOLUTION_PREFERENCE:
        if candidate in allowed:
            return candidate
    return allowed[0]


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_smoke(
    *,
    base_url: str,
    fixture: Path,
    output: Path,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    fixture = Path(fixture)
    client = httpx.Client(base_url=base_url, transport=transport, timeout=timeout, trust_env=False)
    try:
        settings = client.get("/api/settings").json()
        if settings.get("agent_planner") not in {None, "", "deterministic"} and settings.get("agent_runtime_enabled"):
            planner = settings.get("agent_planner")
        else:
            planner = settings.get("agent_planner") or "deterministic"
        if planner != "deterministic":
            raise AssertionError("smoke requires a deterministic planner")

        upload = client.post(
            "/api/upload",
            files={"file": (fixture.name, fixture.read_bytes(), DOCX_MEDIA)},
        )
        upload.raise_for_status()
        doc_id = upload.json()["doc_id"]
        original = client.get(f"/api/result/{doc_id}").json()
        protected = {
            segment["seg_id"]: segment["text"]
            for segment in original["segments"]
            if segment.get("protected")
        }

        created = client.post(
            "/api/agent/runs",
            json={
                "doc_id": doc_id,
                "goal": "在保持事实、引文、数字、术语和论证关系的前提下优化学术表达",
                "language": original.get("language") or "zh",
                "strength": "standard",
                "protected_seg_ids": [],
            },
        )
        if created.status_code == 503:
            raise AssertionError("agent runtime is disabled")
        created.raise_for_status()
        run_id = created.json()["run_id"]

        after = 0
        events: list[dict[str, Any]] = []
        resolutions: list[str] = []
        terminal = created.json().get("status")
        open_checkpoint = created.json().get("open_checkpoint")
        for _ in range(80):
            page = client.get(f"/api/agent/runs/{run_id}/events", params={"after": after})
            page.raise_for_status()
            batch = page.json()["events"]
            events.extend(batch)
            if batch:
                after = batch[-1]["sequence"]
            snapshot = client.get(f"/api/agent/runs/{run_id}").json()
            terminal = snapshot["status"]
            open_checkpoint = snapshot.get("open_checkpoint")
            if terminal in {"completed", "completed_with_errors", "cancelled", "failed"}:
                break
            if snapshot["status"] == "awaiting_human" and open_checkpoint:
                resolution = _pick_resolution(open_checkpoint)
                resolve = client.post(
                    f"/api/agent/runs/{run_id}/checkpoints/{open_checkpoint['checkpoint_id']}/resolve",
                    json={"resolution": resolution},
                )
                if resolve.status_code >= 400:
                    raise AssertionError(
                        f"checkpoint resolve {resolve.status_code} resolution={resolution} detail={resolve.text}"
                    )
                resolutions.append(resolution)
                terminal = resolve.json()["status"]
                if terminal in {"completed", "completed_with_errors", "cancelled", "failed"}:
                    break
            time.sleep(0.25)

        if terminal not in {"completed", "completed_with_errors"}:
            raise AssertionError(f"run did not reach a successful terminal state: {terminal}")

        result = client.get(f"/api/result/{doc_id}").json()
        protected_mutations = 0
        for segment in result["segments"]:
            if segment["seg_id"] in protected and segment.get("rewritten") not in {None, protected[segment["seg_id"]]}:
                if segment.get("rewritten") != protected[segment["seg_id"]]:
                    protected_mutations += 1

        redaction_failures = 0
        serialized = json.dumps(events, ensure_ascii=False)
        for token in SENSITIVE:
            if re.search(rf'"{re.escape(token)}"\s*:', serialized, flags=re.IGNORECASE):
                redaction_failures += 1
        if any(event.get("redaction_status") not in {None, "clean", "redacted"} for event in events):
            redaction_failures += 1
        sequences = [int(event["sequence"]) for event in events if "sequence" in event]
        if sequences != sorted(set(sequences)):
            redaction_failures += 1

        deleted = client.delete(f"/api/documents/{doc_id}")
        deleted.raise_for_status()

        if protected_mutations or redaction_failures:
            raise AssertionError(
                f"smoke fail-closed: protected_mutations={protected_mutations} redaction_failures={redaction_failures}"
            )

        summary = {
            "planner": planner,
            "terminal_status": terminal,
            "event_count": len(events),
            "protected_mutations": protected_mutations,
            "redaction_failures": redaction_failures,
            "deleted": bool(deleted.json().get("deleted", True)),
            "fixture_sha256": _hash_file(fixture),
            "provider_evidence": "mock_or_demo",
            "checkpoint_resolutions": resolutions,
        }
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return summary
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--fixture", default=str(FIXTURE))
    parser.add_argument("--output", default="outputs/evaluation/v1.9-agent-runtime-smoke.json")
    args = parser.parse_args()
    summary = run_smoke(base_url=args.base_url, fixture=Path(args.fixture), output=Path(args.output))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
