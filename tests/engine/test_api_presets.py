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
