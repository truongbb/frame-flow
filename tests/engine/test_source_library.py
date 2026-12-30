"""Library items and presets into a video's project: materialize, add, apply (unit B)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import png_bytes
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.db.repositories.presets import insert_preset
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.subtitle_style_library import insert_style_item
from frameflow.db.repositories.watermark_library import (
    delete_watermark_item,
    insert_watermark_item,
    update_watermark_item,
)
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.library import (
    LIBRARY_STYLE_FIELDS,
    FreePlacement,
    LibraryStyleValue,
    SubtitleStyleLibraryItem,
    WatermarkLibraryItem,
    WatermarkPlacement,
    WatermarkSlot,
)
from frameflow.domain.preset import Preset, PresetValue
from frameflow.domain.render import RenderSpecValue, SubtitleStyle, Watermark
from frameflow.domain.types import NormalizedRect, new_id

FONT = b"OTTO" + b"\0" * 32
RECT = NormalizedRect(x=0.1, y=0.1, width=0.2, height=0.1)


def make_library_watermark(app_db, app_data_dir, **extra) -> WatermarkLibraryItem:
    """A library watermark whose files exist under ``library/watermarks``."""
    item_id = new_id()
    values: dict = {
        "id": item_id,
        "name": f"Logo {item_id[:6]}",
        "kind": "image",
        "placement": WatermarkPlacement(anchor="bottom_right", width_pct=20),
    }
    image = extra.pop("image", png_bytes(size=(40, 20)) if values["kind"] == "image" else None)
    if extra.get("kind", "image") == "image" and image is not None:
        rel = f"library/watermarks/{item_id}.png"
        (app_data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (app_data_dir / rel).write_bytes(image)
        values.update(
            image_rel_path=rel, image_sha256=sha256_bytes(image), image_size_bytes=len(image)
        )
    else:
        values.update(text="FrameFlow", font_size_px=40)
    font = extra.pop("font", None)
    if font is not None:
        rel = f"library/watermarks/{item_id}.otf"
        (app_data_dir / rel).write_bytes(font)
        values.update(font_rel_path=rel, font_sha256=sha256_bytes(font), font_size_bytes=len(font))
    values.update(extra)
    with app_db.transaction() as tx:
        return insert_watermark_item(
            tx,
            WatermarkLibraryItem(
                **values, revision=1, created_at=tx.now_iso, updated_at=tx.now_iso
            ),
        )


def make_library_style(app_db, app_data_dir, *, font=FONT, **style) -> SubtitleStyleLibraryItem:
    item_id = new_id()
    values: dict = {}
    if font is not None:
        rel = f"library/styles/{item_id}.otf"
        (app_data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (app_data_dir / rel).write_bytes(font)
        values.update(font_rel_path=rel, font_sha256=sha256_bytes(font), font_size_bytes=len(font))
    with app_db.transaction() as tx:
        return insert_style_item(
            tx,
            SubtitleStyleLibraryItem(
                id=item_id,
                name=f"Style {item_id[:6]}",
                style=LibraryStyleValue(
                    **{"font_size_px": 64, "primary_color": "#FFFF00FF", **style}
                ),
                revision=1,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
                **values,
            ),
        )


def library_slot(item: WatermarkLibraryItem, **extra) -> WatermarkSlot:
    return WatermarkSlot(slot_id=new_id(), source="library", library_id=item.id, **extra)


def inline_slot(
    asset_id: str | None = None, *, mark_enabled: bool = True, **extra
) -> WatermarkSlot:
    mark = (
        Watermark(
            id=new_id(), kind="image", image_artifact_id=asset_id, rect=RECT, enabled=mark_enabled
        )
        if asset_id
        else Watermark(id=new_id(), kind="text", text="inline", rect=RECT, enabled=mark_enabled)
    )
    return WatermarkSlot(slot_id=new_id(), source="inline", inline=mark, **extra)


def insert_slot_preset(app_db, *, slots=None, subtitle_style_id=None, **value) -> Preset:
    value = PresetValue(
        name="Slots", watermark_slots=slots, subtitle_style_id=subtitle_style_id, **value
    )
    with app_db.transaction() as tx:
        return insert_preset(
            tx,
            Preset(
                **value.model_dump(),
                id=new_id(),
                revision=1,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


@pytest.fixture
def source(make_source_video):
    return make_source_video()


def _url(source, tail: str) -> str:
    return f"/sources/{source.id}/{tail}"


def _materialized(app_db, project):
    return [a for a in list_artifacts(app_db.connection(), project.id)]


# --- add a library watermark ----------------------------------------------------------------------


def test_add_library_watermark_copies_files_and_returns_a_new_watermark_each_time(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    item = make_library_watermark(app_db, app_data_dir, font=FONT, kind="image")
    ids = []
    for _ in range(2):
        r = api_client.post(
            _url(source, "library/watermarks"),
            json={"library_id": item.id},
            headers=project_headers,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        ids.append(body["id"])
        assert body["kind"] == "image" and body["enabled"] is True
        assert body["placement"]["anchor"] == "bottom_right"
        # 20% of 1080 wide, the 2:1 image's aspect: height 108 of 1920.
        assert body["rect"]["width"] == pytest.approx(0.2)
        assert body["rect"]["height"] == pytest.approx(108 / 1920)
        art = next(a for a in _materialized(app_db, project) if a.id == body["image_artifact_id"])
        assert art.producer_step == "library_materialize" and art.kind == "watermark"
        assert art.source_video_id == source.id
        assert (Path(project.root_path) / art.path).read_bytes() == png_bytes(size=(40, 20))
        font = next(a for a in _materialized(app_db, project) if a.id == body["font_artifact_id"])
        assert font.kind == "font" and font.producer_step == "library_materialize"
    assert ids[0] != ids[1]
    assert len(_materialized(app_db, project)) == 4  # two copies of image and font each
    assert get_render_spec(app_db.connection(), source.id) is None  # nothing is saved


def test_add_library_watermark_with_free_placement_keeps_the_rect(
    api_client, app_db, app_data_dir, project_headers, source
):
    item = make_library_watermark(app_db, app_data_dir, placement=FreePlacement(rect=RECT))
    body = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    ).json()
    assert body["placement"] is None and body["rect"] == RECT.model_dump()


def test_add_library_watermark_text_has_a_placed_box(
    api_client, app_db, app_data_dir, project_headers, source
):
    item = make_library_watermark(app_db, app_data_dir, kind="text", image=None)
    body = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    ).json()
    assert (
        body["kind"] == "text" and body["text"] == "FrameFlow" and body["image_artifact_id"] is None
    )
    assert 0 < body["rect"]["width"] < 1 and 0 < body["rect"]["height"] < 1


def test_add_library_watermark_errors(api_client, app_db, app_data_dir, project_headers, source):
    unknown = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": new_id()}, headers=project_headers
    )
    assert unknown.status_code == 404
    item = make_library_watermark(app_db, app_data_dir)
    no_source = api_client.post(
        f"/sources/{new_id()}/library/watermarks",
        json={"library_id": item.id},
        headers=project_headers,
    )
    assert no_source.status_code == 404


def test_add_library_watermark_with_a_corrupt_file_keeps_the_file_error(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    item = make_library_watermark(app_db, app_data_dir)
    (app_data_dir / item.image_rel_path).write_bytes(b"changed")
    r = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    )
    assert r.status_code == 422 and r.json()["code"] == "PRESET_ASSET_CORRUPT"
    assert _materialized(app_db, project) == []
    assert not (Path(project.root_path) / "assets").exists() or not list(
        (Path(project.root_path) / "assets").iterdir()
    )


def test_add_library_watermark_for_an_item_deleted_mid_copy_is_a_conflict(
    api_client, app_db, app_data_dir, project, project_headers, source, monkeypatch
):
    item = make_library_watermark(app_db, app_data_dir)
    real = __import__("frameflow.services.presets", fromlist=["x"]).copy_library_file

    def delete_then_copy(*args, **kwargs):
        with app_db.transaction() as tx:
            delete_watermark_item(tx, item.id)
        (app_data_dir / item.image_rel_path).unlink()
        return real(*args, **kwargs)

    monkeypatch.setattr("frameflow.services.presets.copy_library_file", delete_then_copy)
    r = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    )
    assert r.status_code == 409 and r.json()["code"] == "REVISION_CONFLICT"
    assert _materialized(app_db, project) == []


def test_item_edited_between_copy_and_commit_is_a_conflict_and_leaves_no_file(
    api_client, app_db, app_data_dir, project, project_headers, source, monkeypatch
):
    item = make_library_watermark(app_db, app_data_dir)
    real = __import__("frameflow.services.presets", fromlist=["x"]).copy_library_file

    def copy_then_edit(*args, **kwargs):
        result = real(*args, **kwargs)
        with app_db.transaction() as tx:
            update_watermark_item(tx, item, expected_revision=1)
        return result

    monkeypatch.setattr("frameflow.services.presets.copy_library_file", copy_then_edit)
    r = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    )
    assert r.status_code == 409
    assert _materialized(app_db, project) == []
    assets = Path(project.root_path) / "assets"
    assert not assets.exists() or list(assets.iterdir()) == []


# --- apply a library style -------------------------------------------------------------------------


def test_apply_library_style_is_pure_and_keeps_the_videos_position(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    from frameflow.db.repositories.render_specs import upsert_render_spec
    from frameflow.domain.render import RenderSpec

    current = SubtitleStyle(alignment=8, margin_vertical_px=222, font_size_px=30)
    with app_db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=source.editor_revision,
                value=RenderSpecValue(subtitle_style=current),
                updated_at=tx.now_iso,
            ),
        )
    before = get_render_spec(app_db.connection(), source.id)
    item = make_library_style(app_db, app_data_dir)
    for overwrite in (False, True):
        r = api_client.post(
            _url(source, "library/subtitle-style"),
            json={"library_id": item.id, "overwrite_all": overwrite},
            headers=project_headers,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["style"]["font_size_px"] == 64 and body["style"]["primary_color"] == "#FFFF00FF"
        assert body["style"]["alignment"] == 8 and body["style"]["margin_vertical_px"] == 222
        assert set(LIBRARY_STYLE_FIELDS) <= set(body["applied_fields"])
        assert "alignment" not in body["applied_fields"]
        assert "margin_vertical_px" not in body["applied_fields"]
        assert "font_artifact_id" in body["applied_fields"]
        art = next(
            a for a in _materialized(app_db, project) if a.id == body["style"]["font_artifact_id"]
        )
        assert art.kind == "font" and art.producer_step == "library_materialize"
    assert get_render_spec(app_db.connection(), source.id) == before


def test_apply_library_style_without_a_font_keeps_the_videos_font(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    item = make_library_style(app_db, app_data_dir, font=None)
    r = api_client.post(
        _url(source, "library/subtitle-style"),
        json={"library_id": item.id},
        headers=project_headers,
    )
    assert r.status_code == 200
    assert r.json()["style"]["font_artifact_id"] is None
    assert "font_artifact_id" not in r.json()["applied_fields"]
    assert _materialized(app_db, project) == []
    assert (
        api_client.post(
            _url(source, "library/subtitle-style"),
            json={"library_id": new_id()},
            headers=project_headers,
        ).status_code
        == 404
    )


# --- materialize a preset ---------------------------------------------------------------------------


def test_materialize_preset_copies_legacy_assets_and_library_items_in_slot_order(
    api_client,
    app_db,
    app_data_dir,
    project,
    project_headers,
    source,
    make_preset,
    make_preset_asset,
):
    asset = make_preset_asset(kind="watermark", content=png_bytes(), ext=".png")
    lib = make_library_watermark(app_db, app_data_dir)
    style = make_library_style(app_db, app_data_dir)
    slots = [
        inline_slot(asset.id),
        library_slot(lib),
        library_slot(lib, enabled=False),
        inline_slot(),
    ]
    preset = insert_slot_preset(
        app_db,
        slots=slots,
        subtitle_style_id=style.id,
        render_spec_defaults=RenderSpecValue(
            subtitle_style=SubtitleStyle(alignment=8, margin_vertical_px=99)
        ),
    )
    r = api_client.post(
        _url(source, "materialize-preset"), json={"preset_id": preset.id}, headers=project_headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    marks = body["watermarks"]
    assert [m["kind"] for m in marks] == ["image", "image", "image", "text"]
    assert [m["enabled"] for m in marks] == [True, True, False, True]
    assert marks[0]["id"] != slots[0].inline.id
    assert len({mark["id"] for mark in marks}) == len(slots)
    assert marks[1]["id"] != marks[2]["id"]  # a library item in two slots: distinct ids
    assert marks[0]["image_artifact_id"] != asset.id
    arts = {a.id: a for a in _materialized(app_db, project)}
    for mark in marks[:3]:
        art = arts[mark["image_artifact_id"]]
        assert art.producer_step == "library_materialize" and art.source_video_id == source.id
    # The same library file is copied once and shared by both slots.
    assert marks[1]["image_artifact_id"] == marks[2]["image_artifact_id"]
    assert body["subtitle_style"]["font_size_px"] == 64
    assert body["subtitle_style"]["alignment"] == 8
    assert body["subtitle_style"]["margin_vertical_px"] == 99
    assert arts[body["subtitle_style"]["font_artifact_id"]].kind == "font"
    assert body["subtitle_style_font_library_id"] == style.id
    assert get_render_spec(app_db.connection(), source.id) is None


def test_materialize_legacy_preset_without_slots(
    api_client, app_db, project, project_headers, source, make_preset, make_preset_asset
):
    asset = make_preset_asset(kind="watermark", content=png_bytes(), ext=".png")
    preset = make_preset(watermark_asset_id=asset.id)
    r = api_client.post(
        _url(source, "materialize-preset"), json={"preset_id": preset.id}, headers=project_headers
    )
    assert r.status_code == 200, r.text
    (mark,) = r.json()["watermarks"]
    art = next(a for a in _materialized(app_db, project) if a.id == mark["image_artifact_id"])
    assert art.producer_step == "library_materialize" and art.sha256 == asset.sha256


def test_materialize_preset_errors(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    assert (
        api_client.post(
            _url(source, "materialize-preset"),
            json={"preset_id": new_id()},
            headers=project_headers,
        ).status_code
        == 404
    )
    lib = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    (app_data_dir / lib.image_rel_path).write_bytes(b"changed")
    r = api_client.post(
        _url(source, "materialize-preset"), json={"preset_id": preset.id}, headers=project_headers
    )
    assert r.status_code == 422 and r.json()["code"] == "PRESET_ASSET_CORRUPT"
    assert _materialized(app_db, project) == []


def test_materialize_rejects_a_stale_preset_revision(
    api_client, app_db, project, project_headers, source
):
    preset = insert_slot_preset(app_db, slots=[inline_slot()])
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE presets SET revision=revision+1 WHERE id=?", (preset.id,))
    response = api_client.post(
        _url(source, "materialize-preset"),
        json={"preset_id": preset.id, "expected_revision": preset.revision},
        headers=project_headers,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "REVISION_CONFLICT"
    assert _materialized(app_db, project) == []


def test_materialize_does_not_attribute_a_legacy_font_to_a_fontless_library_style(
    api_client, app_db, app_data_dir, project_headers, source, make_preset_asset
):
    font = make_preset_asset(kind="font", content=FONT, ext=".otf")
    style = make_library_style(app_db, app_data_dir, font=None)
    preset = insert_slot_preset(
        app_db,
        subtitle_style_id=style.id,
        render_spec_defaults=RenderSpecValue(
            subtitle_style=SubtitleStyle(font_artifact_id=font.id)
        ),
    )
    response = api_client.post(
        _url(source, "materialize-preset"),
        json={"preset_id": preset.id, "expected_revision": preset.revision},
        headers=project_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subtitle_style"]["font_artifact_id"] not in (None, font.id)
    assert body["subtitle_style_font_library_id"] is None


@pytest.mark.parametrize("change", ["edit", "delete"])
def test_materialize_rechecks_the_preset_before_committing_copies(
    api_client, app_db, app_data_dir, project, project_headers, source, monkeypatch, change
):
    from frameflow.services import library_materialize

    item = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(item)])
    expand = library_materialize.expand_preset

    def change_during_copy(*args, **kwargs):
        values = expand(*args, **kwargs)
        with app_db.transaction() as tx:
            if change == "delete":
                tx.conn.execute("DELETE FROM presets WHERE id=?", (preset.id,))
            else:
                tx.conn.execute("UPDATE presets SET revision=revision+1 WHERE id=?", (preset.id,))
        return values

    monkeypatch.setattr(library_materialize, "expand_preset", change_during_copy)
    response = api_client.post(
        _url(source, "materialize-preset"),
        json={"preset_id": preset.id, "expected_revision": preset.revision},
        headers=project_headers,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "REVISION_CONFLICT"
    assert _materialized(app_db, project) == []


# --- clean-up and the save that still names a cleaned copy --------------------------------------------


def test_a_cleaned_copy_makes_the_save_fail_with_a_clear_message(
    api_client, app_db, app_data_dir, project, project_headers, source
):
    from datetime import timedelta

    from frameflow.errors import ValidationFailed
    from frameflow.jobs.cleanup import plan_cleanup
    from frameflow.services.editor.save import validate_render_spec_assets

    item = make_library_watermark(app_db, app_data_dir, font=FONT)
    added = api_client.post(
        _url(source, "library/watermarks"), json={"library_id": item.id}, headers=project_headers
    ).json()
    spec = RenderSpecValue(watermarks=[Watermark.model_validate(added)])
    validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    with app_db.transaction() as tx:
        plan = plan_cleanup(tx, project, now=tx.now + timedelta(days=31))
    assert len(plan.artifact_ids) == 2  # the image and the font, still unsaved in any spec
    with pytest.raises(ValidationFailed) as caught:
        validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    assert "add it again" in str(caught.value).lower()
