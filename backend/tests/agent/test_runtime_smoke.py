import json

import httpx

from tools.agent_runtime_smoke import run_smoke


def test_smoke_summary_requires_terminal_replayable_redacted_run(tmp_path):
    fixture = tmp_path / "paper.docx"
    fixture.write_bytes(b"PK\x03\x04dummy")
    doc_id = "doc-1"
    run_id = "run-1"
    original = {
        "language": "zh",
        "segments": [
            {"seg_id": 0, "text": "标题", "protected": True, "rewritten": None},
            {"seg_id": 1, "text": "因此该方法具有重要作用。", "protected": False, "rewritten": None},
        ],
    }
    rewritten = {
        "segments": [
            {"seg_id": 0, "text": "标题", "protected": True, "rewritten": None},
            {"seg_id": 1, "text": "因此该方法具有重要作用。", "protected": False, "rewritten": "因此该方法仍具有作用。"},
        ]
    }
    events = {
        "events": [
            {
                "sequence": 1,
                "event_type": "run.created",
                "summary": "Run created.",
                "payload": {},
                "redaction_status": "clean",
            },
            {
                "sequence": 2,
                "event_type": "checkpoint.requested",
                "summary": "Human checkpoint requested.",
                "payload": {},
                "redaction_status": "clean",
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/settings":
            return httpx.Response(200, json={"agent_planner": "deterministic", "agent_runtime_enabled": True})
        if path == "/api/upload":
            return httpx.Response(200, json={"doc_id": doc_id})
        if path == f"/api/result/{doc_id}":
            return httpx.Response(200, json=rewritten if request.method == "GET" and handler.seen_run else original)
        if path == "/api/agent/runs":
            handler.seen_run = True
            return httpx.Response(
                202,
                json={
                    "run_id": run_id,
                    "status": "awaiting_human",
                    "open_checkpoint": {"checkpoint_id": "cp-1", "allowed_resolutions": ["enter_manual_review"]},
                },
            )
        if path == f"/api/agent/runs/{run_id}/events":
            return httpx.Response(200, json=events)
        if path == f"/api/agent/runs/{run_id}":
            return httpx.Response(
                200,
                json={
                    "status": "awaiting_human",
                    "open_checkpoint": {
                        "checkpoint_id": "cp-1",
                        "allowed_resolutions": ["enter_manual_review"],
                    },
                },
            )
        if path.endswith("/resolve"):
            return httpx.Response(200, json={"status": "completed"})
        if path == f"/api/documents/{doc_id}" and request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={"detail": path})

    handler.seen_run = False
    transport = httpx.MockTransport(handler)
    summary = run_smoke(
        base_url="http://test",
        fixture=fixture,
        output=tmp_path / "summary.json",
        transport=transport,
    )
    assert summary["planner"] == "deterministic"
    assert summary["terminal_status"] in {"completed", "completed_with_errors"}
    assert summary["protected_mutations"] == 0
    assert summary["redaction_failures"] == 0
    assert "detection_rate" not in str(summary).lower()


def test_smoke_does_not_treat_style_sample_configured_as_leak(tmp_path):
    fixture = tmp_path / "paper.docx"
    fixture.write_bytes(b"PK\x03\x04dummy")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/settings":
            return httpx.Response(200, json={"agent_planner": "deterministic", "agent_runtime_enabled": True})
        if path == "/api/upload":
            return httpx.Response(200, json={"doc_id": "doc-1"})
        if path == "/api/result/doc-1":
            return httpx.Response(
                200,
                json={"language": "zh", "segments": [{"seg_id": 0, "text": "标题", "protected": True, "rewritten": None}]},
            )
        if path == "/api/agent/runs":
            return httpx.Response(202, json={"run_id": "run-1", "status": "completed", "open_checkpoint": None})
        if path == "/api/agent/runs/run-1/events":
            return httpx.Response(
                200,
                json={
                    "events": [
                        {
                            "sequence": 1,
                            "event_type": "run.created",
                            "payload": {"style_sample_configured": False},
                            "redaction_status": "clean",
                        }
                    ]
                },
            )
        if path == "/api/agent/runs/run-1":
            return httpx.Response(200, json={"status": "completed", "open_checkpoint": None})
        if path == "/api/documents/doc-1" and request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={"detail": path})

    summary = run_smoke(
        base_url="http://test",
        fixture=fixture,
        output=tmp_path / "summary.json",
        transport=httpx.MockTransport(handler),
    )
    assert summary["redaction_failures"] == 0


def test_smoke_uses_allowed_integrity_resolution(tmp_path):
    fixture = tmp_path / "paper.docx"
    fixture.write_bytes(b"PK\x03\x04dummy")
    posted: list[dict] = []
    state = {"status": "awaiting_human"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/settings":
            return httpx.Response(200, json={"agent_planner": "deterministic", "agent_runtime_enabled": True})
        if path == "/api/upload":
            return httpx.Response(200, json={"doc_id": "doc-1"})
        if path == "/api/result/doc-1":
            return httpx.Response(
                200,
                json={
                    "language": "zh",
                    "segments": [
                        {"seg_id": 0, "text": "标题", "protected": True, "rewritten": None},
                        {"seg_id": 1, "text": "因此该方法具有重要作用。", "protected": False, "rewritten": None},
                    ],
                },
            )
        if path == "/api/agent/runs":
            return httpx.Response(
                202,
                json={
                    "run_id": "run-1",
                    "status": "awaiting_human",
                    "open_checkpoint": {
                        "checkpoint_id": "cp-integrity",
                        "kind": "integrity_failure",
                        "allowed_resolutions": [
                            "keep_original",
                            "continue_without_failed_segments",
                            "end_run_for_manual_review",
                        ],
                    },
                },
            )
        if path == "/api/agent/runs/run-1/events":
            return httpx.Response(200, json={"events": []})
        if path == "/api/agent/runs/run-1":
            checkpoint = None
            if state["status"] == "awaiting_human":
                checkpoint = {
                    "checkpoint_id": "cp-integrity",
                    "kind": "integrity_failure",
                    "allowed_resolutions": [
                        "keep_original",
                        "continue_without_failed_segments",
                        "end_run_for_manual_review",
                    ],
                }
            return httpx.Response(200, json={"status": state["status"], "open_checkpoint": checkpoint})
        if path.endswith("/resolve"):
            body = json.loads(request.content.decode())
            posted.append(body)
            if body.get("resolution") != "end_run_for_manual_review":
                return httpx.Response(409, json={"detail": "checkpoint resolution is not allowed"})
            state["status"] = "completed"
            return httpx.Response(200, json={"status": "completed"})
        if path == "/api/documents/doc-1" and request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={"detail": path})

    summary = run_smoke(
        base_url="http://test",
        fixture=fixture,
        output=tmp_path / "summary.json",
        transport=httpx.MockTransport(handler),
    )
    assert posted == [{"resolution": "end_run_for_manual_review"}]
    assert summary["terminal_status"] == "completed"
    assert summary["checkpoint_resolutions"] == ["end_run_for_manual_review"]


def test_smoke_fails_closed_on_redacted_or_protected_mutations(tmp_path):
    fixture = tmp_path / "paper.docx"
    fixture.write_bytes(b"PK\x03\x04dummy")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/settings":
            return httpx.Response(200, json={"agent_planner": "deterministic", "agent_runtime_enabled": True})
        if path == "/api/upload":
            return httpx.Response(200, json={"doc_id": "doc-1"})
        if path == "/api/result/doc-1":
            return httpx.Response(
                200,
                json={
                    "language": "zh",
                    "segments": [{"seg_id": 0, "text": "标题", "protected": True, "rewritten": "被改了"}],
                },
            )
        if path == "/api/agent/runs":
            return httpx.Response(
                202,
                json={"run_id": "run-1", "status": "completed", "open_checkpoint": None},
            )
        if path == "/api/agent/runs/run-1/events":
            return httpx.Response(
                200,
                json={"events": [{"sequence": 1, "event_type": "run.created", "payload": {"api_key": "x"}, "redaction_status": "clean"}]},
            )
        if path == "/api/agent/runs/run-1":
            return httpx.Response(200, json={"status": "completed", "open_checkpoint": None})
        if path == "/api/documents/doc-1" and request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404, json={"detail": path})

    try:
        run_smoke(
            base_url="http://test",
            fixture=fixture,
            output=tmp_path / "summary.json",
            transport=httpx.MockTransport(handler),
        )
    except AssertionError as exc:
        assert "protected_mutations" in str(exc) or "redaction_failures" in str(exc)
    else:
        raise AssertionError("smoke should fail closed")
