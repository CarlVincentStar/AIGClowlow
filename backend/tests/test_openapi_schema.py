"""OpenAPI contract guard (P2-1).

Before this round several core JSON endpoints had an empty ``{}`` response
schema in /openapi.json, so the hand-written TypeScript contract had nothing to
be checked against and could silently drift. These tests assert the key paths
now expose a real (non-empty) response schema.
"""

from fastapi.testclient import TestClient

from app.main import app


CORE_JSON_ENDPOINTS = [
    ("/api/upload", "post"),
    ("/api/rewrite", "post"),
    ("/api/tasks/{task_id}", "get"),
    ("/api/documents/{doc_id}/diagnostics", "get"),
    ("/api/documents/{doc_id}", "delete"),
    ("/api/segments/{doc_id}/{seg_id}", "post"),
    ("/api/segments/{doc_id}/{seg_id}/retry", "post"),
    ("/api/segments/{doc_id}/retry-batch", "post"),
    ("/api/history", "get"),
    ("/api/usage", "get"),
    ("/api/agent/runs", "post"),
    ("/api/agent/runs/{run_id}", "get"),
    ("/api/agent/runs/{run_id}/events", "get"),
    ("/api/agent/runs/{run_id}/pause", "post"),
    ("/api/agent/runs/{run_id}/resume", "post"),
    ("/api/agent/runs/{run_id}/cancel", "post"),
    ("/api/agent/runs/{run_id}/checkpoints/{checkpoint_id}/resolve", "post"),
]


def _success_schema(spec, path, method):
    responses = spec["paths"][path][method]["responses"]
    ok = responses.get("200") or responses.get("201") or responses.get("202")
    assert ok is not None, f"{method.upper()} {path} has no 2xx response"
    return ok["content"]["application/json"]["schema"]


def test_core_endpoints_expose_non_empty_response_schema():
    client = TestClient(app)
    spec = client.get("/openapi.json").json()

    for path, method in CORE_JSON_ENDPOINTS:
        schema = _success_schema(spec, path, method)
        assert schema and schema != {}, f"{method.upper()} {path} still has an empty schema"
        # A real contract is either a component reference or an inline object
        # with declared properties (allOf covers a ref + extra).
        assert (
            "$ref" in schema or schema.get("properties") or "allOf" in schema
        ), f"{method.upper()} {path} schema is not a structured object: {schema}"


def test_referenced_response_models_are_defined_in_components():
    client = TestClient(app)
    spec = client.get("/openapi.json").json()
    components = spec.get("components", {}).get("schemas", {})

    for path, method in CORE_JSON_ENDPOINTS:
        schema = _success_schema(spec, path, method)
        ref = schema.get("$ref")
        if ref:
            name = ref.rsplit("/", 1)[-1]
            assert name in components, f"{ref} referenced by {path} is undefined"
            assert components[name].get("properties"), f"{name} component has no properties"
