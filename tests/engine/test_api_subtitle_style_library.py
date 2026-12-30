"""The subtitle style library API: create, list, edit, delete and serve library styles."""

from __future__ import annotations

import json

from frameflow.db.repositories.subtitle_style_library import get_style_item
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.preset import default_preset_value
from frameflow.domain.types import new_id

FONT = b"OTTO" + b"\0" * 32
FOLDER = "library/styles"
STYLE = {"font_size_px": 60, "primary_color": "#FFFF00FF"}


def _files(app_data_dir):
    folder = app_data_dir / FOLDER
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def _data(name="Vàng đậm", style=None, **extra):
    return json.dumps({"name": name, "style": STYLE if style is None else style, **extra})


def _post(api_client, data, font=None):
    files = {"font": ("font.otf", font)} if font is not None else None
    return api_client.post("/subtitle-style-library", data={"data": data}, files=files)


def _put(api_client, item_id, data, font=None):
    files = {"font": ("font.otf", font)} if font is not None else None
    return api_client.put(f"/subtitle-style-library/{item_id}", data={"data": data}, files=files)


def _use_in_preset(api_client, item_id, *, name):
    value = default_preset_value().model_dump(mode="json")
    value["name"] = name
    value["subtitle_style_id"] = item_id
    created = api_client.post("/presets", json=value)
    assert created.status_code == 201, created.text
    return created.json()


def test_create_list_and_get(api_client, app_data_dir):
    response = _post(api_client, _data())
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["style"]["font_size_px"] == 60 and created["revision"] == 1
    assert created["font_sha256"] is None and created["used_by"] == []
    assert _files(app_data_dir) == []
    assert [i["id"] for i in api_client.get("/subtitle-style-library").json()] == [created["id"]]
    assert api_client.get(f"/subtitle-style-library/{created['id']}").json() == created
    assert api_client.get(f"/subtitle-style-library/{new_id()}").status_code == 404


def test_style_has_no_position_fields(api_client):
    created = _post(api_client, _data()).json()
    for name in ("alignment", "margin_left_px", "margin_right_px", "margin_vertical_px"):
        assert name not in created["style"]
    assert "font_artifact_id" not in created["style"]


def test_create_with_a_font_stores_it(api_client, app_data_dir, app_db):
    created = _post(api_client, _data(), font=FONT).json()
    assert created["font_sha256"] == sha256_bytes(FONT)
    [name] = _files(app_data_dir)
    assert name.startswith(created["id"] + "-") and name.endswith(".otf")
    row = get_style_item(app_db.connection(), created["id"])
    assert row.font_rel_path == f"{FOLDER}/{name}" and row.font_size_bytes == len(FONT)
    served = api_client.get(f"/subtitle-style-library/{created['id']}/content")
    assert served.status_code == 200 and served.content == FONT
    assert served.headers["etag"] == f'"{created["font_sha256"]}"'


def test_content_is_404_for_a_bundled_font(api_client):
    created = _post(api_client, _data()).json()
    assert api_client.get(f"/subtitle-style-library/{created['id']}/content").status_code == 404
    assert api_client.get(f"/subtitle-style-library/{new_id()}/content").status_code == 404


def test_create_rejects_bad_input_and_leaves_no_file(api_client, app_data_dir):
    cases = [
        _post(api_client, "{not json"),
        _post(api_client, _data(name=" ")),
        _post(api_client, _data(name="a\0b")),
        _post(api_client, _data(style={"font_size_px": 5})),
        _post(api_client, _data(), font=b"not a font"),
    ]
    for response in cases:
        assert response.status_code == 422, response.text
    assert _files(app_data_dir) == []
    assert _post(api_client, _data()).status_code == 201
    clash = _post(api_client, _data(), font=FONT)
    assert clash.status_code == 422 and "name" in str(clash.json()["field_errors"])
    assert _files(app_data_dir) == []


def test_update_with_a_new_font_swaps_the_file(api_client, app_data_dir):
    created = _post(api_client, _data(), font=FONT).json()
    [old] = _files(app_data_dir)
    other = b"OTTO" + b"\1" * 40
    body = _data(name="Đổi tên", expected_revision=1)
    response = _put(api_client, created["id"], body, font=other)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["revision"] == 2 and updated["name"] == "Đổi tên"
    assert updated["font_sha256"] == sha256_bytes(other)
    [new] = _files(app_data_dir)
    assert new != old


def test_update_keeps_or_clears_the_font(api_client, app_data_dir):
    created = _post(api_client, _data(), font=FONT).json()
    kept = _put(api_client, created["id"], _data(expected_revision=1)).json()
    assert kept["font_sha256"] == created["font_sha256"] and len(_files(app_data_dir)) == 1
    cleared = _put(api_client, created["id"], _data(expected_revision=2, clear_font=True)).json()
    assert cleared["font_sha256"] is None and _files(app_data_dir) == []


def test_stale_revision_conflicts_and_leaves_no_orphan_file(api_client, app_data_dir):
    created = _post(api_client, _data(), font=FONT).json()
    assert _put(api_client, created["id"], _data(expected_revision=1)).status_code == 200
    before = _files(app_data_dir)
    response = _put(api_client, created["id"], _data(expected_revision=1), font=b"OTTO" + b"2" * 9)
    assert response.status_code == 409 and response.json()["code"] == "REVISION_CONFLICT"
    assert _files(app_data_dir) == before


def test_update_duplicate_name_and_unknown_id(api_client, app_data_dir):
    _post(api_client, _data(name="Một"))
    second = _post(api_client, _data(name="Hai")).json()
    clash = _put(api_client, second["id"], _data(name="Một", expected_revision=1), font=FONT)
    assert clash.status_code == 422 and _files(app_data_dir) == []
    assert _put(api_client, new_id(), _data(expected_revision=1)).status_code == 404


def test_delete_removes_row_and_font(api_client, app_data_dir):
    created = _post(api_client, _data(), font=FONT).json()
    assert api_client.delete(f"/subtitle-style-library/{created['id']}").status_code == 204
    assert api_client.get(f"/subtitle-style-library/{created['id']}").status_code == 404
    assert _files(app_data_dir) == []
    assert api_client.delete(f"/subtitle-style-library/{created['id']}").status_code == 404


def test_delete_of_a_style_in_use_is_blocked(api_client, app_data_dir):
    created = _post(api_client, _data(), font=FONT).json()
    preset = _use_in_preset(api_client, created["id"], name="Preset B")
    response = api_client.delete(f"/subtitle-style-library/{created['id']}")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "LIBRARY_ITEM_IN_USE"
    assert response.json()["details"] == {"presets": ["Preset B"]}
    assert len(_files(app_data_dir)) == 1
    assert api_client.get(f"/subtitle-style-library/{created['id']}").json()["used_by"] == [
        "Preset B"
    ]
    assert api_client.delete(f"/presets/{preset['id']}").status_code == 204
    assert api_client.delete(f"/subtitle-style-library/{created['id']}").status_code == 204


def test_content_refuses_a_font_outside_the_library(api_client, app_data_dir, app_db):
    created = _post(api_client, _data(), font=FONT).json()
    (app_data_dir / "secret.otf").write_bytes(FONT)
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE subtitle_style_library SET font_rel_path='secret.otf' WHERE id=?",
            (created["id"],),
        )
    response = api_client.get(f"/subtitle-style-library/{created['id']}/content")
    assert response.status_code == 422 and response.json()["code"] == "PRESET_ASSET_CORRUPT"
