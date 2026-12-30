import pytest
from conftest import png_bytes
from frameflow.db.repositories.batches import get_batch
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.preset import default_preset_value
from frameflow.domain.types import new_id

PNG = png_bytes()


def preset_value_json(**overrides):
    value = default_preset_value().model_dump(mode="json")
    value.update(overrides)
    return value


def test_create_get_and_list_preset(api_client):
    r = api_client.post("/presets", json=preset_value_json(name="Douyin 9:16"))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["revision"] == 1
    assert api_client.get(f"/presets/{body['id']}").json()["name"] == "Douyin 9:16"
    assert [p["id"] for p in api_client.get("/presets").json()] == [body["id"]]


def test_put_preset_requires_expected_revision(api_client):
    created = api_client.post("/presets", json=preset_value_json()).json()
    ok = api_client.put(
        f"/presets/{created['id']}",
        json={"expected_revision": 1, "value": preset_value_json(name="v2")},
    )
    assert ok.status_code == 200 and ok.json()["revision"] == 2 and ok.json()["name"] == "v2"
    stale = api_client.put(
        f"/presets/{created['id']}",
        json={"expected_revision": 1, "value": preset_value_json(name="v3")},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    assert stale.json()["details"]["current_revision"] == 2


def test_preset_value_validation_matches_render_spec(api_client):
    value = preset_value_json()
    value["render_spec_defaults"]["masks"] = [
        {
            "id": new_id(),
            "rect": {"x": 0.9, "y": 0.1, "width": 0.2, "height": 0.1},
            "mode": "blur",
            "blur_radius": 10,
        }
    ]
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"


def test_preset_referencing_unknown_or_wrong_kind_asset_is_422(api_client, make_preset_asset):
    font_asset = make_preset_asset(kind="font", content=b"OTTO" + b"\0" * 10, ext=".otf")
    value = preset_value_json()
    value["render_spec_defaults"]["watermarks"] = [
        {
            "id": new_id(),
            "kind": "image",
            "image_artifact_id": font_asset.id,
            "rect": {"x": 0.0, "y": 0.0, "width": 0.2, "height": 0.2},
        }
    ]
    value["render_spec_defaults"]["subtitle_style"]["font_artifact_id"] = new_id()
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422
    fields = r.json()["field_errors"]
    assert "body.render_spec_defaults.watermarks.0.image_artifact_id" in fields
    assert "body.render_spec_defaults.subtitle_style.font_artifact_id" in fields


def test_preset_holds_zoom_but_no_trim_or_added_music(api_client):
    value = preset_value_json()
    value["render_spec_defaults"]["transform"]["zoom"] = 1.5
    assert api_client.post("/presets", json=value).status_code == 201
    value["render_spec_defaults"]["transform"]["trim_start_ms"] = 1_000
    value["render_spec_defaults"]["audio"]["music_artifact_id"] = new_id()
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422
    assert set(r.json()["field_errors"]) == {
        "body.render_spec_defaults.transform",
        "body.render_spec_defaults.audio.music_artifact_id",
    }


def test_upload_preset_asset_stores_under_app_data_and_returns_hash(
    api_client, app_data_dir, make_preset
):
    p = make_preset()
    r = api_client.post(
        f"/presets/{p.id}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    a = r.json()
    assert r.status_code == 201, r.text
    assert a["sha256"] == sha256_bytes(PNG) and a["owner_preset_id"] == p.id
    assert (app_data_dir / a["rel_path"]).read_bytes() == PNG
    assert a["rel_path"].startswith(f"presets/{p.id}/assets/")


def _insert_reference(app_db, app_data_dir, preset, seconds, *, write=True):
    import io
    import wave

    from frameflow.db.repositories.presets import insert_preset_asset
    from frameflow.domain.preset import PresetAsset

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * int(seconds * 24000))
    content = buf.getvalue()
    aid = new_id()
    rel = f"presets/{preset.id}/assets/{aid}.wav"
    if write:
        (app_data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (app_data_dir / rel).write_bytes(content)
    with app_db.transaction() as tx:
        return insert_preset_asset(
            tx,
            PresetAsset(
                id=aid,
                owner_preset_id=preset.id,
                kind="voice_reference",
                rel_path=rel,
                sha256=sha256_bytes(content),
                size_bytes=len(content),
                created_at=tx.now_iso,
                transcript="Xin chào",
            ),
        )


def test_preset_assets_list_excludes_voice_reference(api_client, app_db, app_data_dir, make_preset):
    p = make_preset()
    _insert_reference(app_db, app_data_dir, p, 5.0)
    assert api_client.get(f"/presets/{p.id}/assets").json() == []


def test_preset_asset_upload_rejects_voice_reference(api_client, app_data_dir, make_preset):
    p = make_preset()
    r = api_client.post(
        f"/presets/{p.id}/assets",
        data={"kind": "voice_reference", "transcript": "Xin chào"},
        files={"file": ("ref.wav", b"RIFF0000WAVE")},
    )
    assert r.status_code == 422, r.text
    assert "kind" in r.json()["field_errors"] and "/voices" in r.json()["message"]
    assert api_client.get(f"/presets/{p.id}/assets").json() == []
    assert not list((app_data_dir / "presets").rglob("*.wav"))


def test_preset_create_with_unknown_voice_id_422(api_client):
    value = preset_value_json()
    value["voice"]["reference_asset_id"] = new_id()
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422
    assert "body.voice.reference_asset_id" in r.json()["field_errors"]


def test_preset_accepts_a_library_voice_id(api_client, app_db, app_data_dir):
    from test_api_voices import insert_voice_row

    voice = insert_voice_row(app_db, app_data_dir)
    value = preset_value_json()
    value["voice"]["reference_asset_id"] = voice.id
    r = api_client.post("/presets", json=value)
    assert r.status_code == 201, r.text
    assert r.json()["voice"]["reference_asset_id"] == voice.id


def test_preset_update_keeping_dangling_voice_id_ok(api_client, app_db, app_data_dir):
    from test_api_voices import insert_voice_row

    voice = insert_voice_row(app_db, app_data_dir)
    value = preset_value_json()
    value["voice"]["reference_asset_id"] = voice.id
    created = api_client.post("/presets", json=value).json()
    with app_db.transaction() as tx:
        tx.conn.execute("DELETE FROM voices WHERE id=?", (voice.id,))  # leaves the id dangling
    value["name"] = "Đổi tên"
    r = api_client.put(f"/presets/{created['id']}", json={"expected_revision": 1, "value": value})
    assert r.status_code == 200, r.text
    assert r.json()["voice"]["reference_asset_id"] == voice.id
    value["voice"]["reference_asset_id"] = new_id()
    r = api_client.put(f"/presets/{created['id']}", json={"expected_revision": 2, "value": value})
    assert r.status_code == 422
    assert "body.voice.reference_asset_id" in r.json()["field_errors"]


def test_preset_asset_view_is_false_for_other_kinds_and_fresh_uploads(api_client, make_preset):
    p = make_preset()
    r = api_client.post(
        f"/presets/{p.id}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    assert r.status_code == 201 and r.json()["needs_replacement"] is False
    listed = api_client.get(f"/presets/{p.id}/assets").json()
    assert [a["needs_replacement"] for a in listed] == [False]


def test_list_assets_of_unknown_preset_404(api_client):
    assert api_client.get(f"/presets/{new_id()}/assets").status_code == 404


def test_upload_preset_asset_rejects_svg_and_leaves_no_file(api_client, app_data_dir, make_preset):
    p = make_preset()
    r = api_client.post(
        f"/presets/{p.id}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")},
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSET_INVALID"
    d = app_data_dir / "presets" / p.id / "assets"
    assert not d.exists() or list(d.iterdir()) == []


def test_upload_to_unknown_preset_404(api_client):
    r = api_client.post(
        f"/presets/{new_id()}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    assert r.status_code == 404


def test_preset_asset_content_returns_bytes_for_owning_preset(api_client, make_preset):
    p = make_preset()
    a = api_client.post(
        f"/presets/{p.id}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    ).json()
    r = api_client.get(f"/presets/{p.id}/assets/{a['id']}/content")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png" and r.headers["etag"] == f'"{a["sha256"]}"'
    assert (
        r.headers["cache-control"] == "no-store"
        and r.headers["x-content-type-options"] == "nosniff"
    )


def test_preset_asset_content_404_for_other_preset_unknown_or_missing_file(
    api_client, app_data_dir, make_preset
):
    a_preset, b_preset = make_preset(), make_preset()
    a = api_client.post(
        f"/presets/{a_preset.id}/assets",
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    ).json()
    r = api_client.get(f"/presets/{b_preset.id}/assets/{a['id']}/content")
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    assert api_client.get(f"/presets/{a_preset.id}/assets/{new_id()}/content").status_code == 404
    (app_data_dir / a["rel_path"]).unlink()
    r = api_client.get(f"/presets/{a_preset.id}/assets/{a['id']}/content")
    assert r.status_code == 404 and r.json()["code"] == "ARTIFACT_MISSING"


def test_preset_asset_content_requires_token(
    unauthenticated_client, make_preset, make_preset_asset
):
    p = make_preset()
    a = make_preset_asset(kind="watermark", content=PNG, ext=".png", preset=p)
    assert unauthenticated_client.get(f"/presets/{p.id}/assets/{a.id}/content").status_code == 401


def test_delete_preset_keeps_frozen_batch_and_removes_unreferenced_asset_files(
    api_client, app_db, project, project_root, app_data_dir, make_preset, make_preset_asset
):
    from frameflow.services.presets import create_batch, prepare_preset_freeze

    owner = make_preset()
    asset = make_preset_asset(kind="watermark", content=PNG, ext=".png", preset=owner)
    p = make_preset(watermark_asset_id=asset.id)
    with (
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
        app_db.transaction() as tx,
    ):
        batch = create_batch(tx, project=project, input_count=1, prepared=prepared)
    copied = list((project_root / "assets").iterdir())
    assert api_client.delete(f"/presets/{p.id}").status_code == 204
    assert api_client.delete(f"/presets/{owner.id}").status_code == 204
    assert get_batch(app_db.connection(), batch.id).applied_preset.id == p.id
    assert not (app_data_dir / asset.rel_path).exists()
    assert [c.exists() for c in copied] == [True]


def test_delete_unknown_preset_404(api_client):
    assert api_client.delete(f"/presets/{new_id()}").status_code == 404


@pytest.mark.parametrize("path", ["/presets/not-a-uuid", "/presets/not-a-uuid/assets/x/content"])
def test_malformed_ids_are_not_found(api_client, path):
    assert api_client.get(path).status_code == 404


# --- watermark slots and library references (watermark / subtitle style library) ----------------


def _inline_slot(**mark):
    return {
        "slot_id": new_id(),
        "source": "inline",
        "enabled": True,
        "inline": {
            "id": new_id(),
            "kind": "image",
            "rect": {"x": 0.0, "y": 0.0, "width": 0.2, "height": 0.2},
            **mark,
        },
    }


def test_legacy_preset_without_slots_still_validates(api_client):
    r = api_client.post("/presets", json=preset_value_json())
    assert r.status_code == 201 and r.json()["watermark_slots"] is None


def test_unknown_library_ids_are_422(api_client):
    value = preset_value_json(
        watermark_slots=[{"slot_id": new_id(), "source": "library", "library_id": new_id()}],
        subtitle_style_id=new_id(),
    )
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"
    fields = r.json()["field_errors"]
    assert "body.watermark_slots.0.library_id" in fields
    assert "body.subtitle_style_id" in fields


def test_inline_slot_assets_are_checked_like_inline_watermarks(api_client, make_preset_asset):
    font_asset = make_preset_asset(kind="font", content=b"OTTO" + b"\0" * 10, ext=".otf")
    value = preset_value_json(
        watermark_slots=[
            _inline_slot(image_artifact_id=font_asset.id),  # wrong kind
            _inline_slot(kind="text", text="Hi", font_artifact_id=new_id()),  # unknown
        ]
    )
    r = api_client.post("/presets", json=value)
    assert r.status_code == 422
    fields = r.json()["field_errors"]
    assert "body.watermark_slots.0.inline.image_artifact_id" in fields
    assert "body.watermark_slots.1.inline.font_artifact_id" in fields


def test_preset_with_slots_round_trips_and_put_validates(api_client, make_preset_asset):
    asset = make_preset_asset(kind="watermark", content=PNG, ext=".png")
    slots = [_inline_slot(image_artifact_id=asset.id)]
    created = api_client.post("/presets", json=preset_value_json(watermark_slots=slots))
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["watermark_slots"][0]["inline"]["image_artifact_id"] == asset.id
    bad = api_client.put(
        f"/presets/{body['id']}",
        json={
            "expected_revision": 1,
            "value": preset_value_json(
                watermark_slots=[{"slot_id": new_id(), "source": "library", "library_id": new_id()}]
            ),
        },
    )
    assert bad.status_code == 422


def test_preset_asset_content_is_served_for_an_inline_slot_reference(
    api_client, make_preset_asset, make_preset
):
    owner = make_preset()
    asset = make_preset_asset(kind="watermark", content=PNG, ext=".png", preset=owner)
    other = api_client.post(
        "/presets",
        json=preset_value_json(watermark_slots=[_inline_slot(image_artifact_id=asset.id)]),
    ).json()
    r = api_client.get(f"/presets/{other['id']}/assets/{asset.id}/content")
    assert r.status_code == 200 and r.content == PNG


def test_deleting_a_preset_keeps_assets_an_inline_slot_of_another_preset_uses(
    app_db, app_data_dir, make_preset, make_preset_asset
):
    from frameflow.db.repositories.presets import (
        delete_preset,
        get_preset_asset,
        insert_preset,
        preset_asset_referenced,
    )
    from frameflow.domain.library import WatermarkSlot
    from frameflow.domain.preset import Preset, default_preset_value
    from frameflow.domain.render import Watermark
    from frameflow.domain.types import NormalizedRect

    owner = make_preset()
    asset = make_preset_asset(kind="watermark", content=PNG, ext=".png", preset=owner)
    mark = Watermark(
        id=new_id(),
        kind="image",
        image_artifact_id=asset.id,
        rect=NormalizedRect(x=0, y=0, width=0.2, height=0.2),
    )
    value = default_preset_value().model_copy(
        update={"watermark_slots": [WatermarkSlot(slot_id=new_id(), source="inline", inline=mark)]}
    )
    with app_db.transaction() as tx:
        user = insert_preset(
            tx,
            Preset(
                **value.model_dump(),
                id=new_id(),
                revision=1,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
    assert preset_asset_referenced(app_db.connection(), asset.id, excluding_preset_id=owner.id)
    with app_db.transaction() as tx:
        assert delete_preset(tx, owner.id) == []
    assert get_preset_asset(app_db.connection(), asset.id) is not None
    with app_db.transaction() as tx:
        # Last user gone: the now unreferenced asset is freed through the slot's reference.
        assert [a.id for a in delete_preset(tx, user.id)] == [asset.id]


def test_preset_with_existing_library_items_is_created(api_client, app_db, app_data_dir):
    from test_source_library import make_library_style, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir)
    style = make_library_style(app_db, app_data_dir)
    value = preset_value_json(
        watermark_slots=[{"slot_id": new_id(), "source": "library", "library_id": lib.id}],
        subtitle_style_id=style.id,
    )
    r = api_client.post("/presets", json=value)
    assert r.status_code == 201, r.text
    assert r.json()["subtitle_style_id"] == style.id
    assert r.json()["watermark_slots"][0]["library_id"] == lib.id
