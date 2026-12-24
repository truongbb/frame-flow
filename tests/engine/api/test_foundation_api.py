import os
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from frameflow.api.app import create_app
from frameflow.config import SidecarSettings
from frameflow.errors import ConfigInvalid
from frameflow.logging.redaction import redact, register_secret
from frameflow.media.render.encoder import EncoderName

TOKEN = "test-frameflow-token-" + "z" * 32


@pytest.fixture
def settings(tmp_path):
    return SidecarSettings(
        app_data_dir=tmp_path / "app",
        api_token=TOKEN,
        allowed_origins=("tauri://localhost", "http://localhost:1420"),
    )


@pytest.fixture
def client(settings):
    with TestClient(
        create_app(settings),
        headers={"Authorization": f"Bearer {TOKEN}"},
        client=("127.0.0.1", 50000),
        raise_server_exceptions=False,
    ) as value:
        yield value


def test_token_is_popped_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", TOKEN)
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(tmp_path))
    value = SidecarSettings.from_env()
    assert value.api_token == TOKEN
    assert "FRAMEFLOW_API_TOKEN" not in os.environ


def test_invalid_settings_reject_short_token_and_relative_root(tmp_path):
    with pytest.raises(ConfigInvalid):
        SidecarSettings(app_data_dir=tmp_path, api_token="short", allowed_origins=())
    with pytest.raises(ConfigInvalid):
        SidecarSettings(app_data_dir=Path("relative"), api_token=TOKEN, allowed_origins=())


def test_redaction_covers_short_registered_secret_and_signed_urls():
    register_secret("xyz")
    out = redact(
        "Cookie: a=xyz\nAuthorization: Bearer very-secret\nhttps://cdn.example/v?sig=abc&x=1"
    )
    assert "xyz" not in out and "very-secret" not in out and "abc" not in out
    assert "[REDACTED]" in out


def test_http_requires_auth_and_correlates_envelope(settings):
    with TestClient(create_app(settings), client=("127.0.0.1", 50000)) as c:
        r = c.get("/health")
        assert r.status_code == 401
        assert r.json()["diagnostic_id"] == r.headers["x-request-id"]


def test_health_is_honest_and_returns_schema(client):
    r = client.get("/health")
    assert r.status_code == 200
    b = r.json()
    assert b["api_version"] == 1 and b["schema_version"] >= 3
    assert b["asr"]["status"] == "unavailable"
    # The probe runs in the background and may or may not have finished by now.
    assert b["selected_encoder"] in (None, *get_args(EncoderName))


def test_origin_guard_and_preflight(settings, client):
    assert client.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403
    with TestClient(create_app(settings), client=("127.0.0.1", 50000)) as c:
        r = c.options(
            "/projects",
            headers={"Origin": "tauri://localhost", "Access-Control-Request-Method": "POST"},
        )
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == "tauri://localhost"


def test_non_loopback_client_rejected(settings):
    with TestClient(
        create_app(settings),
        client=("192.168.1.2", 1234),
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as c:
        assert c.get("/health").status_code == 403


def test_project_create_list_get_and_duplicate(client, tmp_path):
    root = tmp_path / "Dự án video"
    root.mkdir()
    r = client.post("/projects", json={"name": "Video Việt", "root_path": str(root)})
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["root_path"] == str(root.resolve())
    assert all(
        (root / n).is_dir()
        for n in ("sources", "work", "assets", "snapshots", "previews", "outputs")
    )
    assert client.get("/projects").json() == [project]
    assert client.get("/projects/" + project["id"]).json() == project
    assert (
        client.post("/projects", json={"name": "Again", "root_path": str(root)}).status_code == 409
    )


def test_project_rejects_invalid_paths_and_returns_validation_fields(client, settings):
    for root in ("relative", str(settings.app_data_dir)):
        r = client.post("/projects", json={"name": "Test", "root_path": root})
        assert r.status_code == 422
        assert r.json()["code"] == "PROJECT_ROOT_INVALID"
    r = client.post("/projects", json={})
    assert r.status_code == 422 and "body.name" in r.json()["field_errors"]


def test_internal_error_has_cors_and_safe_envelope(settings):
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/_test/boom")
    def boom():
        raise RuntimeError("private-provider-secret")

    with TestClient(
        create_app(settings, extra_routers=[router]),
        client=("127.0.0.1", 50000),
        headers={"Authorization": f"Bearer {TOKEN}", "Origin": "tauri://localhost"},
        raise_server_exceptions=False,
    ) as c:
        r = c.get("/_test/boom")
        assert r.status_code == 500 and "private-provider-secret" not in r.text
        assert r.json()["diagnostic_id"] == r.headers["x-request-id"]
        assert r.headers["access-control-allow-origin"] == "tauri://localhost"


def test_websocket_rejects_bad_auth_and_accepts_valid(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as e, client.websocket_connect("/events") as ws:
        ws.send_json({"token": "wrong"})
        ws.receive_json()
    assert e.value.code == 4401
    with client.websocket_connect("/events") as ws:
        ws.send_json({"token": TOKEN})
        assert ws.receive_json()["type"] == "authenticated"


def test_openapi_has_event_and_error_contracts(settings):
    schemas = create_app(settings).openapi()["components"]["schemas"]
    assert {
        "ErrorEnvelope",
        "ErrorCode",
        "JobEvent",
        "EventAuthenticatedMessage",
        "JobEventMessage",
    } <= schemas.keys()
