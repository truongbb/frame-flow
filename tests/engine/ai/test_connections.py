import pytest
from frameflow.ai.connections import normalize_base_url, request_snapshot
from frameflow.errors import ValidationFailed

PREFIX = "/settings/ai-connections"
API_KEY = "test-credential-never-stored-in-sqlite"


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com/v1",
        "https://name:secret@example.com/v1",
        "https://example.com/v1#hidden",
        "https://example.com/v1?key=secret",
        "https://example.com./v1",
        "https://example.com/v1/../hidden",
        "https://example.com/v1/%2e%2e",
        "https://example.com/v1/chat/completions",
        "https://169.254.169.254/v1",
        "https://example.com:invalid",
        "http://127.0.0.1.example.com/v1",
    ],
)
def test_rejects_unsafe_or_ambiguous_base_url(value):
    with pytest.raises(ValidationFailed):
        normalize_base_url(value, "gemini_native")


def test_normalizes_host_and_loopback():
    assert normalize_base_url("https://TEST.EXAMPLE:443/", "gemini_native") == (
        "https://test.example/v1beta"
    )
    assert normalize_base_url("http://[::1]:8080/v1/", "openai_chat_completions") == (
        "http://[::1]:8080/v1"
    )


def test_settings_crud_keeps_key_out_of_state_and_detaches_on_destination_change(
    api_client, app_db, keystore
):
    assert api_client.get(PREFIX).json() == {"connections": []}
    created = api_client.post(PREFIX, json={"label": "Demo", "model": "models/gemini-test"})
    assert created.status_code == 201, created.text
    view = created.json()
    path = f"{PREFIX}/{view['id']}"
    assert view["protocol"] == "gemini_native"
    assert view["model"] == "gemini-test"
    assert view["revision"] == 1
    assert not view["key_present"]

    response = api_client.put(
        f"{path}/credential", json={"api_key": API_KEY, "expected_revision": 1}
    )
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2 and response.json()["key_present"]
    assert API_KEY not in response.text
    row = app_db.connection().execute("SELECT * FROM ai_connections").fetchone()
    assert all(API_KEY not in str(field) for field in row)
    ref = row["credential_ref"]
    assert keystore.get(ref) == API_KEY

    stale = api_client.put(path, json={"model": "other", "expected_revision": 1})
    assert stale.status_code == 409
    changed = api_client.put(path, json={"label": "Renamed", "expected_revision": 2})
    assert changed.status_code == 200, changed.text
    assert changed.json()["key_present"] and keystore.get(ref) == API_KEY

    changed = api_client.put(
        path, json={"base_url": "https://different.example/v1beta", "expected_revision": 3}
    )
    assert changed.status_code == 200, changed.text
    assert not changed.json()["key_present"] and keystore.get(ref) is None
    assert api_client.post(f"{path}/probe").json()["probe_status"] == "auth_failed"

    updated = api_client.put(
        f"{path}/credential", json={"api_key": API_KEY, "expected_revision": 4}
    )
    assert updated.status_code == 200
    deleted = api_client.delete(f"{path}/credential", params={"expected_revision": 5})
    assert deleted.status_code == 200 and not deleted.json()["key_present"]
    assert api_client.delete(path, params={"expected_revision": 5}).status_code == 409
    assert api_client.delete(path, params={"expected_revision": 6}).status_code == 204
    assert api_client.get(PREFIX).json() == {"connections": []}


def test_settings_require_sidecar_auth(unauthenticated_client):
    assert unauthenticated_client.get(PREFIX).status_code == 401


def test_key_hint_masks_the_key_and_follows_the_credential(api_client):
    view = api_client.post(PREFIX, json={"label": "Demo", "model": "m"}).json()
    path = f"{PREFIX}/{view['id']}"
    assert view["key_hint"] is None

    def put_key(key):
        return api_client.put(f"{path}/credential", json={"api_key": key}).json()["key_hint"]

    assert put_key("sk-K" + "x" * 12 + "3xXA") == "sk-K••••3xXA"
    assert put_key("short-key-of-19-chr") == "••••"
    assert put_key("sk-K" + "x" * 12 + "3xXA") == "sk-K••••3xXA"
    renamed = api_client.put(path, json={"label": "Other", "expected_revision": 4}).json()
    assert renamed["key_hint"] == "sk-K••••3xXA"
    moved = api_client.put(
        path, json={"base_url": "https://other.example/v1beta", "expected_revision": 5}
    ).json()
    assert moved["key_hint"] is None and not moved["key_present"]
    assert put_key("sk-K" + "x" * 12 + "3xXA")
    assert api_client.delete(f"{path}/credential").json()["key_hint"] is None


def test_hint_of_an_older_key_is_filled_when_the_key_is_used(api_client, app_context, app_db):
    view = api_client.post(PREFIX, json={"label": "Demo", "model": "m"}).json()
    saved = api_client.put(f"{PREFIX}/{view['id']}/credential", json={"api_key": API_KEY}).json()
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE ai_connections SET key_hint=NULL")
    listed = api_client.get(PREFIX).json()["connections"][0]
    assert listed["key_hint"] is None and listed["key_present"]
    connection, key = request_snapshot(app_context, view["id"], None)
    assert key == API_KEY and connection.key_hint == "test••••lite"
    listed = api_client.get(PREFIX).json()["connections"][0]
    assert listed["key_hint"] == "test••••lite"
    assert listed["revision"] == saved["revision"]


def test_draft_models_route_checks_the_draft(api_client):
    def post(**body):
        draft = {"protocol": "openai_chat_completions", "base_url": "https://api.example/v1"}
        return api_client.post(f"{PREFIX}/models", json=draft | body)

    assert post().status_code == 401 and post().json()["code"] == "PROVIDER_AUTH_FAILED"
    assert post(base_url="http://example.com/v1").status_code == 422
    bad = post(api_key="secret with spaces")
    assert bad.status_code == 422 and "secret with spaces" not in bad.text
    assert post(extra=1).status_code == 422


def test_turning_a_connection_off_keeps_its_revision_and_configuration(api_client):
    created = api_client.post(PREFIX, json={"label": "Demo", "model": "gemini-test"}).json()
    assert created["enabled"] is True
    path = f"{PREFIX}/{created['id']}"

    off = api_client.put(f"{path}/enabled", json={"enabled": False})
    assert off.status_code == 200, off.text
    assert off.json()["enabled"] is False
    # Not a configuration change: runs pinned to this revision keep working.
    assert off.json()["revision"] == created["revision"]
    assert off.json()["probe_status"] == created["probe_status"]
    assert api_client.get(PREFIX).json()["connections"][0]["enabled"] is False

    # Editing the configuration keeps the switch where the user left it.
    edited = api_client.put(path, json={"expected_revision": created["revision"], "label": "Renamed"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["enabled"] is False

    on = api_client.put(f"{path}/enabled", json={"enabled": True})
    assert on.json()["enabled"] is True

    assert api_client.put(f"{PREFIX}/missing/enabled", json={"enabled": True}).status_code == 404
    bad = api_client.put(f"{path}/enabled", json={"enabled": True, "revision": 1})
    assert bad.status_code == 422
