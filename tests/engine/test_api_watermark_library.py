"""The watermark library API: create, list, edit, delete and serve library watermarks."""

from __future__ import annotations

import json

from conftest import png_bytes
from frameflow.db.repositories.watermark_library import get_watermark_item
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.library import WatermarkSlot
from frameflow.domain.preset import default_preset_value
from frameflow.domain.types import new_id

PNG = png_bytes((40, 20))
FONT = b"OTTO" + b"\0" * 32
FOLDER = "library/watermarks"


def _files(app_data_dir):
    folder = app_data_dir / FOLDER
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def _text_data(**extra):
    return json.dumps(
        {
            "name": "Chữ góc",
            "kind": "text",
            "text": "FrameFlow",
            "font_size_px": 40,
            "placement": {"mode": "anchor", "anchor": "bottom_right"},
            **extra,
        }
    )


def _image_data(**extra):
    return json.dumps({"name": "Logo", "kind": "image", **extra})


def _post(api_client, data, **files):
    return api_client.post(
        "/watermark-library",
        data={"data": data},
        files={k: (f"{k}.bin", v) for k, v in files.items()},
    )


def _put(api_client, item_id, data, **files):
    return api_client.put(
        f"/watermark-library/{item_id}",
        data={"data": data},
        files={k: (f"{k}.bin", v) for k, v in files.items()},
    )


def _update_data(created, **extra):
    body = {
        "name": created["name"],
        "kind": created["kind"],
        "text": created["text"],
        "font_size_px": created["font_size_px"],
        "placement": created["placement"],
        "expected_revision": created["revision"],
        **extra,
    }
    return json.dumps(body)


def _use_in_preset(api_client, item_id, *, name="Dùng logo"):
    value = default_preset_value().model_dump(mode="json")
    value["name"] = name
    value["watermark_slots"] = [
        json.loads(
            WatermarkSlot(slot_id=new_id(), source="library", library_id=item_id).model_dump_json()
        )
    ]
    created = api_client.post("/presets", json=value)
    assert created.status_code == 201, created.text
    return created.json()


# --- create / list / get -------------------------------------------------------------------


def test_create_text_watermark_and_list(api_client, app_data_dir):
    response = _post(api_client, _text_data())
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["kind"] == "text" and created["revision"] == 1
    assert created["image_sha256"] is None and created["font_sha256"] is None
    assert created["used_by"] == []
    assert created["placement"]["anchor"] == "bottom_right"
    assert _files(app_data_dir) == []
    listed = api_client.get("/watermark-library").json()
    assert [i["id"] for i in listed] == [created["id"]]
    assert api_client.get(f"/watermark-library/{created['id']}").json() == created
    assert api_client.get(f"/watermark-library/{new_id()}").status_code == 404


def test_create_image_watermark_stores_the_file(api_client, app_data_dir, app_db):
    response = _post(api_client, _image_data(), image=PNG)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["image_sha256"] == sha256_bytes(PNG)
    [name] = _files(app_data_dir)
    assert name.startswith(created["id"] + "-") and name.endswith(".png")
    row = get_watermark_item(app_db.connection(), created["id"])
    assert row.image_rel_path == f"{FOLDER}/{name}"
    assert row.image_size_bytes == len(PNG)
    assert (app_data_dir / row.image_rel_path).read_bytes() == PNG


def test_create_text_watermark_with_its_own_font(api_client, app_data_dir):
    created = _post(api_client, _text_data(), font=FONT).json()
    assert created["font_sha256"] == sha256_bytes(FONT)
    [name] = _files(app_data_dir)
    assert name.endswith(".otf")


def test_create_rejects_bad_input_and_leaves_no_file(api_client, app_data_dir):
    cases = [
        _post(api_client, _image_data()),  # image kind needs the image file
        _post(api_client, _image_data(), image=b"not an image"),
        _post(api_client, _text_data(), image=PNG),  # text takes no image
        _post(api_client, _image_data(), image=PNG, font=FONT),  # image takes no font
        _post(api_client, _text_data(), font=b"not a font"),
        _post(api_client, _text_data(text=None)),  # text watermark without text
        _post(api_client, _text_data(font_size_px=None)),  # a placed text needs a size
        _post(api_client, "{not json"),
        _post(api_client, _text_data(name="  ")),
        _post(api_client, _text_data(name="a\0b")),
        _post(api_client, _text_data(opacity=3)),
    ]
    for response in cases:
        assert response.status_code == 422, response.text
        assert response.json()["code"] in {"VALIDATION_FAILED", "ASSET_INVALID"}
    assert _files(app_data_dir) == []
    assert api_client.get("/watermark-library").json() == []


def test_duplicate_name_is_a_validation_error(api_client, app_data_dir):
    assert _post(api_client, _text_data()).status_code == 201
    response = _post(api_client, _image_data(name="Chữ góc"), image=PNG)
    assert response.status_code == 422
    assert "name" in str(response.json()["field_errors"])
    assert _files(app_data_dir) == []  # the file of the refused item is removed


def test_free_placement_round_trips(api_client):
    placement = {"mode": "free", "rect": {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.1}}
    created = _post(api_client, _text_data(placement=placement, font_size_px=None)).json()
    assert created["placement"]["mode"] == "free"
    assert created["placement"]["rect"]["width"] == 0.3


# --- update --------------------------------------------------------------------------------


def test_update_bumps_revision_without_touching_files(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    before = _files(app_data_dir)
    response = _put(api_client, created["id"], _update_data(created, name="Logo mới"))
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2 and response.json()["name"] == "Logo mới"
    assert response.json()["image_sha256"] == created["image_sha256"]
    assert _files(app_data_dir) == before


def test_update_with_a_new_file_writes_a_new_name_and_removes_the_old(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    [old] = _files(app_data_dir)
    other = png_bytes((10, 10))
    response = _put(api_client, created["id"], _update_data(created), image=other)
    assert response.status_code == 200, response.text
    assert response.json()["image_sha256"] == sha256_bytes(other)
    [new] = _files(app_data_dir)
    assert new != old and new.startswith(created["id"] + "-")


def test_update_can_add_and_clear_the_font(api_client, app_data_dir):
    created = _post(api_client, _text_data()).json()
    with_font = _put(api_client, created["id"], _update_data(created), font=FONT).json()
    assert with_font["font_sha256"] == sha256_bytes(FONT) and len(_files(app_data_dir)) == 1
    kept = _put(api_client, created["id"], _update_data(with_font)).json()
    assert kept["font_sha256"] == with_font["font_sha256"]
    cleared = _put(api_client, created["id"], _update_data(kept, clear_font=True)).json()
    assert cleared["font_sha256"] is None and _files(app_data_dir) == []


def test_update_changing_kind_drops_the_other_kinds_file(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    data = _update_data(created, kind="text", text="Chữ", font_size_px=30)
    response = _put(api_client, created["id"], data)
    assert response.status_code == 200, response.text
    assert response.json()["kind"] == "text" and response.json()["image_sha256"] is None
    assert _files(app_data_dir) == []
    back = _put(api_client, created["id"], _update_data(response.json(), kind="image", text=None))
    assert back.status_code == 422  # an image watermark needs its image


def test_stale_revision_conflicts_and_leaves_no_orphan_file(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    assert _put(api_client, created["id"], _update_data(created)).status_code == 200
    before = _files(app_data_dir)
    response = _put(api_client, created["id"], _update_data(created), image=png_bytes((9, 9)))
    assert response.status_code == 409
    assert response.json()["code"] == "REVISION_CONFLICT"
    assert _files(app_data_dir) == before
    again = api_client.get(f"/watermark-library/{created['id']}").json()
    assert again["revision"] == 2 and again["image_sha256"] == created["image_sha256"]


def test_update_duplicate_name_and_unknown_id(api_client, app_data_dir):
    first = _post(api_client, _text_data(name="Một")).json()
    second = _post(api_client, _text_data(name="Hai")).json()
    clash = _put(api_client, second["id"], _update_data(second, name="Một"), font=FONT)
    assert clash.status_code == 422
    assert _files(app_data_dir) == []
    same = _put(api_client, first["id"], _update_data(first))  # keeping its own name is fine
    assert same.status_code == 200
    assert _put(api_client, new_id(), _update_data(first)).status_code == 404


# --- delete --------------------------------------------------------------------------------


def test_delete_removes_row_and_file(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    assert len(_files(app_data_dir)) == 1
    assert api_client.delete(f"/watermark-library/{created['id']}").status_code == 204
    assert api_client.get(f"/watermark-library/{created['id']}").status_code == 404
    assert _files(app_data_dir) == []
    assert api_client.delete(f"/watermark-library/{created['id']}").status_code == 404


def test_delete_of_an_item_in_use_is_blocked(api_client, app_data_dir):
    created = _post(api_client, _image_data(), image=PNG).json()
    preset = _use_in_preset(api_client, created["id"], name="Preset A")
    response = api_client.delete(f"/watermark-library/{created['id']}")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "LIBRARY_ITEM_IN_USE"
    assert response.json()["details"] == {"presets": ["Preset A"]}
    assert len(_files(app_data_dir)) == 1
    assert api_client.get(f"/watermark-library/{created['id']}").status_code == 200
    shown = api_client.get(f"/watermark-library/{created['id']}").json()
    assert shown["used_by"] == ["Preset A"]
    assert api_client.delete(f"/presets/{preset['id']}").status_code == 204
    assert api_client.delete(f"/watermark-library/{created['id']}").status_code == 204
    assert _files(app_data_dir) == []


# --- content -------------------------------------------------------------------------------


def test_content_serves_the_image_and_the_font(api_client):
    created = _post(api_client, _text_data(), font=FONT).json()
    font = api_client.get(f"/watermark-library/{created['id']}/content?part=font")
    assert font.status_code == 200 and font.content == FONT
    assert font.headers["etag"] == f'"{created["font_sha256"]}"'
    assert api_client.get(f"/watermark-library/{created['id']}/content").status_code == 404
    image = _post(api_client, _image_data(), image=PNG).json()
    served = api_client.get(f"/watermark-library/{image['id']}/content")
    assert served.status_code == 200 and served.content == PNG
    assert served.headers["content-type"] == "image/png"
    assert api_client.get(f"/watermark-library/{image['id']}/content?part=font").status_code == 404
    assert api_client.get(f"/watermark-library/{new_id()}/content").status_code == 404


def test_content_refuses_a_row_pointing_outside_the_library(api_client, app_data_dir, app_db):
    created = _post(api_client, _image_data(), image=PNG).json()
    secret = app_data_dir / "secret.png"
    secret.write_bytes(PNG)
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE watermark_library SET image_rel_path=? WHERE id=?",
            ("secret.png", created["id"]),
        )
    response = api_client.get(f"/watermark-library/{created['id']}/content")
    assert response.status_code == 422
    assert response.json()["code"] == "PRESET_ASSET_CORRUPT"


def test_content_of_a_missing_or_changed_file(api_client, app_data_dir, app_db):
    created = _post(api_client, _image_data(), image=PNG).json()
    path = app_data_dir / get_watermark_item(app_db.connection(), created["id"]).image_rel_path
    path.write_bytes(PNG + b"x")
    assert api_client.get(f"/watermark-library/{created['id']}/content").status_code == 404
    path.unlink()
    assert api_client.get(f"/watermark-library/{created['id']}/content").status_code == 404
