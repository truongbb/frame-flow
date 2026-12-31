import sqlite3

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.preset import FittingOptions, default_preset_value
from frameflow.domain.types import new_id

BV = "https://www.bilibili.com/video/BV1GJ411x7h7"


def _preset_json(**overrides):
    value = default_preset_value().model_dump(mode="json")
    value.update(overrides)
    return value


def _post_batch(api_client, project, headers, inputs, **options):
    return api_client.post(
        f"/projects/{project.id}/batches",
        json={"inputs": inputs, **options},
        headers=headers,
    )


def _url(value=BV):
    return {"kind": "url", "value": value}


def test_v27_upgrade_keeps_existing_presets_without_a_default(tmp_path):
    db = Database(tmp_path / "v26.db")
    assert migrate(db, target=26) == 26
    conn = db.connection()
    preset_id = new_id()
    now = "2026-12-11T08:00:00.000Z"
    conn.execute(
        "INSERT INTO presets(id,revision,created_at,updated_at,name,extraction_defaults_json,"
        "render_spec_defaults_json,voice_json,translation_profile_json,fitting_json,separation,"
        "auto_run_until) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            preset_id,
            1,
            now,
            now,
            "Existing preset",
            "{}",
            "{}",
            "{}",
            "{}",
            "{}",
            "off",
            "preview_rendered",
        ),
    )

    assert migrate(db) == 27
    row = conn.execute("SELECT is_default FROM presets WHERE id=?", (preset_id,)).fetchone()
    assert row[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 27
    db.close()


def test_default_flag_is_singleton_and_api_switches_unsets_and_survives_update(api_client, app_db):
    first = api_client.post("/presets", json=_preset_json(name="First")).json()
    second = api_client.post("/presets", json=_preset_json(name="Second")).json()

    selected = api_client.put(f"/presets/{first['id']}/default", json={"is_default": True})
    assert selected.status_code == 200, selected.text
    assert selected.json()["is_default"] is True
    assert selected.json()["revision"] == first["revision"]

    # Setting an already non-default preset false must not clear the current selection.
    unchanged = api_client.put(f"/presets/{second['id']}/default", json={"is_default": False})
    assert unchanged.status_code == 200 and unchanged.json()["is_default"] is False
    assert api_client.get(f"/presets/{first['id']}").json()["is_default"] is True

    switched = api_client.put(f"/presets/{second['id']}/default", json={"is_default": True})
    assert switched.status_code == 200 and switched.json()["is_default"] is True
    assert api_client.get(f"/presets/{first['id']}").json()["is_default"] is False
    assert (
        app_db.connection().execute("SELECT COUNT(*) FROM presets WHERE is_default=1").fetchone()[0]
        == 1
    )

    value = _preset_json(name="Second edited")
    updated = api_client.put(
        f"/presets/{second['id']}", json={"expected_revision": 1, "value": value}
    )
    assert updated.status_code == 200 and updated.json()["is_default"] is True
    assert updated.json()["revision"] == 2

    unset = api_client.put(f"/presets/{second['id']}/default", json={"is_default": False})
    assert unset.status_code == 200 and unset.json()["is_default"] is False
    assert api_client.get(f"/presets/{first['id']}").json()["is_default"] is False


def test_deleting_default_clears_selection_and_unknown_default_target_is_404(api_client, app_db):
    preset = api_client.post("/presets", json=_preset_json()).json()
    assert (
        api_client.put(f"/presets/{preset['id']}/default", json={"is_default": True}).status_code
        == 200
    )

    deleted = api_client.delete(f"/presets/{preset['id']}")
    assert deleted.status_code == 204
    assert (
        app_db.connection().execute("SELECT COUNT(*) FROM presets WHERE is_default=1").fetchone()[0]
        == 0
    )
    assert (
        api_client.put(f"/presets/{new_id()}/default", json={"is_default": True}).status_code == 404
    )


def test_default_preset_is_frozen_for_url_and_local_file_intake(
    api_client, app_db, project, project_headers, tmp_path
):
    preset = api_client.post(
        "/presets",
        json=_preset_json(
            name="Default intake", fitting=FittingOptions(max_speed=1.35).model_dump(mode="json")
        ),
    ).json()
    assert (
        api_client.put(f"/presets/{preset['id']}/default", json={"is_default": True}).status_code
        == 200
    )
    local_file = tmp_path / "local.mp4"
    local_file.write_bytes(b"fixture video bytes")

    response = _post_batch(
        api_client,
        project,
        project_headers,
        [_url(), {"kind": "file", "value": str(local_file)}],
    )
    assert response.status_code == 201, response.text
    batch = response.json()["batch"]
    assert batch["preset_id"] == preset["id"]
    assert batch["applied_preset"]["is_default"] is True
    assert batch["applied_preset"]["fitting"]["max_speed"] == 1.35
    sources = [item["source_id"] for item in response.json()["items"]]
    assert len(sources) == 2
    for source_id in sources:
        source = get_source_video(app_db.connection(), source_id)
        assert source.preset_id == preset["id"]
        assert source.localization_settings.fitting.max_speed == 1.35
        assert get_extraction_config(app_db.connection(), source_id).revision == 1
        assert get_render_spec(app_db.connection(), source_id).revision == 1

    # The batch keeps its full snapshot if the selected preset is edited later.
    edited = api_client.put(
        f"/presets/{preset['id']}",
        json={"expected_revision": 1, "value": _preset_json(name="Changed later")},
    )
    assert edited.status_code == 200
    stored = (
        app_db.connection()
        .execute("SELECT applied_preset_json FROM batches WHERE id=?", (batch["id"],))
        .fetchone()[0]
    )
    assert '"name":"Default intake"' in stored
    assert '"max_speed":1.35' in stored


def test_explicit_preset_wins_and_default_can_be_opted_out(api_client, project, project_headers):
    default = api_client.post("/presets", json=_preset_json(name="Default")).json()
    explicit = api_client.post("/presets", json=_preset_json(name="Explicit")).json()
    assert (
        api_client.put(f"/presets/{default['id']}/default", json={"is_default": True}).status_code
        == 200
    )

    explicit_batch = _post_batch(
        api_client, project, project_headers, [_url()], preset_id=explicit["id"]
    )
    assert explicit_batch.status_code == 201, explicit_batch.text
    assert explicit_batch.json()["batch"]["preset_id"] == explicit["id"]
    assert explicit_batch.json()["batch"]["applied_preset"]["name"] == "Explicit"

    no_default_batch = _post_batch(
        api_client,
        project,
        project_headers,
        [_url("https://www.bilibili.com/video/BV1Q541167Qg")],
        use_default_preset=False,
    )
    assert no_default_batch.status_code == 201, no_default_batch.text
    assert no_default_batch.json()["batch"]["preset_id"] is None
    assert no_default_batch.json()["batch"]["applied_preset"] is None


def test_database_rejects_a_second_default_preset(api_client, app_db):
    first = api_client.post("/presets", json=_preset_json()).json()
    second = api_client.post("/presets", json=_preset_json()).json()
    app_db.connection().execute("UPDATE presets SET is_default=1 WHERE id=?", (first["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        app_db.connection().execute("UPDATE presets SET is_default=1 WHERE id=?", (second["id"],))
