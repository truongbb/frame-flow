import pytest
from frameflow.ai.connections import normalize_base_url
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
