"""Runtime API key can be explicitly cleared (P1-3).

A blank ``rewrite_api_key`` on save means "keep the saved key" (so the password
field never has to be re-entered). The only way to actually wipe the in-memory
secret is the explicit ``clear_rewrite_api_key`` flag. The key is never echoed
back in any settings response.
"""

from fastapi.testclient import TestClient

from app.main import app

SECRET = "sk-super-secret-key-DO-NOT-LEAK-123"
BASE_URL = "https://vendor.example/api"


def _save_provider_a_key(client, key=SECRET):
    return client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_api_key": key,
            "rewrite_quality_check": False,
        },
    )


def test_save_then_clear_toggles_configured_flag():
    client = TestClient(app)

    saved = _save_provider_a_key(client)
    assert saved.status_code == 200
    assert saved.json()["rewrite_api_key_configured"] is True

    # Blank submit keeps the saved key (regression guard for the refactor).
    kept = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_quality_check": False,
        },
    )
    assert kept.json()["rewrite_api_key_configured"] is True

    # Explicit clear (switching to mock) wipes the key.
    cleared = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "mock",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_quality_check": False,
            "clear_rewrite_api_key": True,
        },
    )
    assert cleared.status_code == 200
    assert cleared.json()["rewrite_api_key_configured"] is False

    # And it stays cleared on a fresh read.
    assert client.get("/api/settings").json()["rewrite_api_key_configured"] is False


def test_provider_a_test_reports_missing_key_after_clear():
    client = TestClient(app)
    _save_provider_a_key(client)
    client.post(
        "/api/settings",
        json={
            "rewrite_provider": "mock",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_quality_check": False,
            "clear_rewrite_api_key": True,
        },
    )

    # Testing provider_a now has no key -> missing_api_key (no network call made).
    result = client.post(
        "/api/settings/test",
        json={"rewrite_provider": "provider_a", "rewrite_api_base_url": BASE_URL},
    )
    body = result.json()
    assert body["ok"] is False
    assert body["error_code"] == "missing_api_key"


def test_clear_while_staying_provider_a_is_rejected():
    client = TestClient(app)
    _save_provider_a_key(client)

    # Clearing the key but keeping provider_a leaves it unusable -> 400.
    rejected = client.post(
        "/api/settings",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_quality_check": False,
            "clear_rewrite_api_key": True,
        },
    )
    assert rejected.status_code == 400
    # The saved key must be untouched by the rejected request.
    assert client.get("/api/settings").json()["rewrite_api_key_configured"] is True


def test_api_key_is_never_echoed_in_responses(monkeypatch):
    client = TestClient(app)

    save_body = _save_provider_a_key(client).text
    assert SECRET not in save_body

    assert SECRET not in client.get("/api/settings").text

    # Stub the provider probe so no real network call is made; capture what it
    # received to confirm the key flows to the provider but never into the body.
    seen = {}

    async def fake_probe(base_url, api_key, model):
        seen["api_key"] = api_key
        return {"ok": True, "message": "connected", "error_code": None}

    monkeypatch.setattr("app.providers.provider_a.probe_provider_a", fake_probe)

    test_body = client.post(
        "/api/settings/test",
        json={
            "rewrite_provider": "provider_a",
            "rewrite_api_base_url": BASE_URL,
            "rewrite_api_key": SECRET,
        },
    ).text
    assert seen["api_key"] == SECRET  # provider got the key...
    assert SECRET not in test_body  # ...but it is never echoed back
