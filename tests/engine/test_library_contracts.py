"""Phase 0 contracts of the watermark and subtitle style libraries."""

import json

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.db.repositories.library_refs import validate_library_refs
from frameflow.db.repositories.presets import get_preset
from frameflow.db.repositories.subtitle_style_library import (
    delete_style_item,
    get_style_item,
    insert_style_item,
    list_style_items,
    presets_using_style,
    update_style_item,
)
from frameflow.db.repositories.subtitle_style_library import (
    find_same_content as find_same_style,
)
from frameflow.db.repositories.watermark_library import (
    delete_watermark_item,
    find_same_content,
    get_watermark_item,
    insert_watermark_item,
    list_watermark_items,
    presets_using_watermark,
    update_watermark_item,
)
from frameflow.db.rows import encode
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.library import (
    LIBRARY_STYLE_FIELDS,
    STYLE_POSITION_FIELDS,
    FreePlacement,
    LibraryStyleValue,
    SubtitleStyleLibraryItem,
    WatermarkLibraryItem,
    WatermarkPlacement,
    WatermarkSlot,
    effective_watermark_slots,
    merge_library_style,
)
from frameflow.domain.preset import Preset, PresetValue
from frameflow.domain.recap import RecapScript
from frameflow.domain.render import RenderSpecValue, SubtitleStyle, Watermark
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import (
    ErrorCode,
    LibraryItemInUse,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.services.library_files import LIBRARY_ROOTS, safe_library_file
from pydantic import ValidationError

T0 = "2026-12-30T08:00:00.000Z"
SHA = "a" * 64
RECT = NormalizedRect(x=0.1, y=0.1, width=0.2, height=0.1)


def _text_mark(**extra) -> Watermark:
    return Watermark(id=new_id(), kind="text", text="FrameFlow", rect=RECT, **extra)


def _wm_item(**extra) -> WatermarkLibraryItem:
    values = {
        "id": new_id(),
        "name": "Logo",
        "kind": "text",
        "text": "FrameFlow",
        "font_size_px": 40,
        "placement": WatermarkPlacement(anchor="bottom_right"),
        "created_at": T0,
        "updated_at": T0,
    }
    return WatermarkLibraryItem(**{**values, **extra})


def _style_item(**extra) -> SubtitleStyleLibraryItem:
    values = {
        "id": new_id(),
        "name": "Vàng đậm",
        "style": LibraryStyleValue(font_size_px=60, primary_color="#FFFF00FF"),
        "created_at": T0,
        "updated_at": T0,
    }
    return SubtitleStyleLibraryItem(**{**values, **extra})


# --- migration ---------------------------------------------------------------------------


def test_migration_0024_keeps_a_legacy_preset_with_inline_watermarks(tmp_path):
    db = Database(tmp_path / "v23.db")
    assert migrate(db, target=23) == 23
    first, second = _text_mark(), _text_mark(enabled=False)
    preset = Preset(
        **PresetValue(
            name="Old", render_spec_defaults=RenderSpecValue(watermarks=[first, second])
        ).model_dump(),
        id=new_id(),
        revision=3,
        created_at=T0,
        updated_at=T0,
    )
    row = encode(preset)
    row.pop("watermark_slots_json")
    row.pop("subtitle_style_id")
    row.pop("is_default")  # App metadata added in schema 27, absent in this v23 fixture.
    conn = db.connection()
    conn.execute(
        f"INSERT INTO presets ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
        tuple(row.values()),
    )
    assert SCHEMA_VERSION >= 24
    assert migrate(db) == SCHEMA_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"watermark_library", "subtitle_style_library"} <= tables
    stored = get_preset(conn, preset.id)
    assert stored == preset
    assert stored.watermark_slots is None and stored.subtitle_style_id is None
    slots = effective_watermark_slots(stored)
    assert [(s.slot_id, s.source, s.inline, s.enabled) for s in slots] == [
        (first.id, "inline", first, True),
        (second.id, "inline", second, True),
    ]
    db.close()


# --- domain ------------------------------------------------------------------------------


def test_library_style_fields_are_the_style_minus_font_and_position():
    assert set(LIBRARY_STYLE_FIELDS) == set(LibraryStyleValue.model_fields)
    assert set(STYLE_POSITION_FIELDS) == {
        "alignment",
        "margin_left_px",
        "margin_right_px",
        "margin_vertical_px",
    }
    assert set(LIBRARY_STYLE_FIELDS) | set(STYLE_POSITION_FIELDS) | {"font_artifact_id"} == set(
        SubtitleStyle.model_fields
    )
    # The library value's defaults are the style's defaults.
    assert LibraryStyleValue.from_style(SubtitleStyle()) == LibraryStyleValue()


def test_merge_library_style_keeps_position_fields():
    base = SubtitleStyle(alignment=8, margin_left_px=11, margin_right_px=12, margin_vertical_px=13)
    lib = LibraryStyleValue(font_size_px=72, primary_color="#FF0000FF", font_family="Bebas")
    font = new_id()
    merged = merge_library_style(base, lib, font)
    assert (merged.alignment, merged.margin_left_px, merged.margin_right_px) == (8, 11, 12)
    assert merged.margin_vertical_px == 13
    assert (merged.font_size_px, merged.primary_color, merged.font_family) == (
        72,
        "#FF0000FF",
        "Bebas",
    )
    assert merged.font_artifact_id == font
    assert merge_library_style(base, lib, None).font_artifact_id is None


def test_slot_validator():
    mark = _text_mark()
    assert WatermarkSlot(slot_id=new_id(), source="inline", inline=mark).enabled
    WatermarkSlot(slot_id=new_id(), source="library", library_id=new_id(), enabled=False)
    with pytest.raises(ValidationError):
        WatermarkSlot(slot_id=new_id(), source="inline")
    with pytest.raises(ValidationError):
        WatermarkSlot(slot_id=new_id(), source="library")
    with pytest.raises(ValidationError):
        WatermarkSlot(slot_id=new_id(), source="library", library_id=new_id(), inline=mark)
    with pytest.raises(ValidationError):
        WatermarkSlot(slot_id=new_id(), source="inline", inline=mark, library_id=new_id())


def test_preset_has_one_watermark_source():
    slot = WatermarkSlot(slot_id=new_id(), source="library", library_id=new_id())
    assert PresetValue(watermark_slots=[slot]).watermark_slots == [slot]
    assert PresetValue(watermark_slots=[]).watermark_slots == []
    with pytest.raises(ValidationError, match="keeps no"):
        PresetValue(
            watermark_slots=[slot],
            render_spec_defaults=RenderSpecValue(watermarks=[_text_mark()]),
        )
    with pytest.raises(ValidationError, match="unique"):
        PresetValue(watermark_slots=[slot, slot])


def test_effective_slots_returns_stored_slots_in_order():
    a = WatermarkSlot(slot_id=new_id(), source="library", library_id=new_id())
    b = WatermarkSlot(slot_id=new_id(), source="inline", inline=_text_mark())
    assert effective_watermark_slots(PresetValue(watermark_slots=[a, b])) == [a, b]
    assert effective_watermark_slots(PresetValue()) == []


def test_placed_text_watermark_needs_font_size():
    with pytest.raises(ValidationError, match="font_size_px"):
        _text_mark(placement=WatermarkPlacement())
    assert _text_mark(placement=WatermarkPlacement(), font_size_px=40).placement is not None
    with pytest.raises(ValidationError, match="font_size_px"):
        _wm_item(font_size_px=None)
    # A free library watermark keeps a rect and needs no font size.
    assert _wm_item(font_size_px=None, placement=FreePlacement(rect=RECT)).placement.mode == "free"


def test_placement_bounds():
    with pytest.raises(ValidationError):
        WatermarkPlacement(margin_x_pct=51)
    with pytest.raises(ValidationError):
        WatermarkPlacement(width_pct=0.5)
    assert WatermarkPlacement() == WatermarkPlacement(
        mode="anchor", anchor="bottom_right", margin_x_pct=3, margin_y_pct=3, width_pct=15
    )


def test_library_item_file_fields_are_all_or_nothing():
    with pytest.raises(ValidationError, match="image"):
        _wm_item(kind="image", text=None, image_rel_path="library/watermarks/a.png")
    with pytest.raises(ValidationError, match="font"):
        _style_item(font_rel_path="library/styles/a.ttf")


# --- rows --------------------------------------------------------------------------------


def test_recap_script_style_stays_plain_text():
    script = RecapScript(
        id=new_id(),
        recap_item_id=new_id(),
        version=1,
        language="vi",
        style="recap",
        text="Original",
        created_at=T0,
    )
    row = encode(script)
    assert row["style"] == "recap" and "style_json" not in row


def test_style_item_round_trips_style_as_json(app_db):
    item = _style_item()
    with app_db.transaction() as tx:
        insert_style_item(tx, item)
    conn = app_db.connection()
    raw = conn.execute(
        "SELECT style_json FROM subtitle_style_library WHERE id=?", (item.id,)
    ).fetchone()[0]
    assert json.loads(raw)["font_size_px"] == 60
    assert get_style_item(conn, item.id) == item


# --- repositories ------------------------------------------------------------------------


def test_watermark_repo_round_trip_update_and_delete(app_db):
    item = _wm_item()
    with app_db.transaction() as tx:
        insert_watermark_item(tx, item)
    conn = app_db.connection()
    assert get_watermark_item(conn, item.id) == item
    assert list_watermark_items(conn) == [item]
    raw = conn.execute(
        "SELECT placement_json FROM watermark_library WHERE id=?", (item.id,)
    ).fetchone()[0]
    assert json.loads(raw)["anchor"] == "bottom_right"
    with app_db.transaction() as tx:
        updated = update_watermark_item(
            tx, item.model_copy(update={"name": "Logo 2"}), expected_revision=1
        )
    assert updated.revision == 2 and get_watermark_item(conn, item.id) == updated
    with pytest.raises(RevisionConflict), app_db.transaction() as tx:
        update_watermark_item(tx, item, expected_revision=1)
    with app_db.transaction() as tx:
        assert delete_watermark_item(tx, item.id) == updated
    assert get_watermark_item(conn, item.id) is None
    with pytest.raises(NotFound), app_db.transaction() as tx:
        delete_watermark_item(tx, item.id)


def test_style_repo_update_and_delete(app_db):
    item = _style_item()
    with app_db.transaction() as tx:
        insert_style_item(tx, item)
    with app_db.transaction() as tx:
        updated = update_style_item(tx, item.model_copy(update={"name": "Đỏ"}), expected_revision=1)
    assert updated.revision == 2 and list_style_items(app_db.connection()) == [updated]
    with pytest.raises(RevisionConflict), app_db.transaction() as tx:
        update_style_item(tx, item, expected_revision=1)
    with app_db.transaction() as tx:
        delete_style_item(tx, item.id)
    assert get_style_item(app_db.connection(), item.id) is None


def test_find_same_content(app_db):
    item = _wm_item(font_rel_path="library/watermarks/f.ttf", font_sha256=SHA, font_size_bytes=3)
    style = _style_item(font_rel_path="library/styles/f.ttf", font_sha256=SHA, font_size_bytes=3)
    with app_db.transaction() as tx:
        insert_watermark_item(tx, item)
        insert_style_item(tx, style)
    conn = app_db.connection()
    twin = _wm_item(
        name="Other", font_rel_path="library/watermarks/g.ttf", font_sha256=SHA, font_size_bytes=3
    )
    assert find_same_content(conn, twin) == item
    assert find_same_content(conn, twin.model_copy(update={"opacity": 0.5})) is None
    assert find_same_content(conn, item) is None  # never itself
    style_twin = _style_item(
        name="Other", font_rel_path="library/styles/g.ttf", font_sha256=SHA, font_size_bytes=3
    )
    assert find_same_style(conn, style_twin) == style
    assert find_same_style(conn, _style_item(name="Plain")) is None


def test_presets_using_items_and_library_refs(app_db, make_preset):
    item, style = _wm_item(), _style_item()
    with app_db.transaction() as tx:
        insert_watermark_item(tx, item)
        insert_style_item(tx, style)
    slot = WatermarkSlot(slot_id=new_id(), source="library", library_id=item.id)
    using = make_preset(name="Uses both", watermark_slots=[slot], subtitle_style_id=style.id)
    make_preset(name="Legacy")
    conn = app_db.connection()
    assert [p.id for p in presets_using_watermark(conn, item.id)] == [using.id]
    assert [p.id for p in presets_using_style(conn, style.id)] == [using.id]
    assert get_preset(conn, using.id).watermark_slots == [slot]
    validate_library_refs(conn, using)
    unknown = PresetValue(
        watermark_slots=[WatermarkSlot(slot_id=new_id(), source="library", library_id=new_id())],
        subtitle_style_id=new_id(),
    )
    with pytest.raises(ValidationFailed) as caught:
        validate_library_refs(conn, unknown)
    assert set(caught.value.field_errors) == {
        "body.watermark_slots.0.library_id",
        "body.subtitle_style_id",
    }


def test_library_item_in_use_error():
    error = LibraryItemInUse(presets=["A", "B"])
    assert error.code == ErrorCode.LIBRARY_ITEM_IN_USE
    assert error.status_code == 409 and error.details == {"presets": ["A", "B"]}


# --- files -------------------------------------------------------------------------------


def test_unique_library_name_stays_within_the_name_limit():
    from frameflow.services.library_files import NAME_MAX, unique_library_name

    base = "x" * NAME_MAX
    taken = {base, base[: NAME_MAX - 4] + " (2)"}
    name = unique_library_name(base, lambda n: n in taken)
    assert len(name) == NAME_MAX and name.endswith(" (3)")
    assert unique_library_name("Free", lambda n: False) == "Free"


def test_copy_into_library_checks_the_hash_and_leaves_nothing_on_failure(app_data_dir, tmp_path):
    from frameflow.errors import ArtifactMissing
    from frameflow.services.library_files import copy_into_library

    src = tmp_path / "a.PNG"
    src.write_bytes(b"data")
    stored = copy_into_library(
        app_data_dir, src, "watermarks", "item", sha256=sha256_bytes(b"data")
    )
    assert stored.path.read_bytes() == b"data" and stored.path.suffix == ".png"
    assert stored.rel_path == f"library/watermarks/{stored.path.name}"
    folder = app_data_dir / "library/watermarks"
    with pytest.raises(ArtifactMissing):
        copy_into_library(app_data_dir, src, "watermarks", "item", sha256="b" * 64)
    assert [p.name for p in folder.iterdir()] == [stored.path.name]


def test_safe_library_file(app_data_dir, tmp_path):
    for root, folder in LIBRARY_ROOTS.items():
        (app_data_dir / folder).mkdir(parents=True)
        rel = f"{folder}/x.bin"
        assert safe_library_file(app_data_dir, rel, root) == (app_data_dir / rel).resolve()
    assert safe_library_file(app_data_dir, "library/styles/x.ttf", "watermarks") is None
    assert safe_library_file(app_data_dir, "library/watermarks/../styles/x", "watermarks") is None
    assert safe_library_file(app_data_dir, "../outside.png", "watermarks") is None
    assert safe_library_file(app_data_dir, "/etc/passwd", "watermarks") is None
    assert safe_library_file(app_data_dir, "presets/x.png", "watermarks") is None
    outside = tmp_path / "outside"
    outside.mkdir()
    (app_data_dir / "library/watermarks/link").symlink_to(outside, target_is_directory=True)
    assert safe_library_file(app_data_dir, "library/watermarks/link/x.png", "watermarks") is None


# --- API ---------------------------------------------------------------------------------


def test_from_source_paths_reach_their_own_handlers(api_client, project_headers):
    # The handlers check the source first: an unknown video is a domain 404. A /presets/{id} or
    # /…-library/{id} route would give 405, and an unknown path a bare 404 without the envelope.
    for path in (
        "/presets/from-source",
        "/watermark-library/from-source",
        "/subtitle-style-library/from-source",
    ):
        body = {"source_id": new_id(), "name": "N"}
        if path == "/presets/from-source":
            body["preset"] = PresetValue().model_dump(mode="json")
        elif path.startswith("/watermark"):
            body["watermark"] = _text_mark().model_dump(mode="json")
        else:
            body["style"] = SubtitleStyle().model_dump(mode="json")
        response = api_client.post(path, json=body, headers=project_headers)
        assert response.status_code == 404, (path, response.text)
        assert response.json()["code"] == "NOT_FOUND", (path, response.text)
        assert response.json()["message"] == "Video not found", (path, response.text)


def test_preset_routes_validate_library_refs(api_client):
    value = PresetValue(subtitle_style_id=new_id()).model_dump(mode="json")
    response = api_client.post("/presets", json=value)
    assert response.status_code == 422, response.text
    assert "body.subtitle_style_id" in response.json()["field_errors"]


def test_save_requests_accept_only_known_style_fields():
    from frameflow.api.schemas.editor import EditorSaveRequest
    from frameflow.api.schemas.setup import SetupPut

    spec = RenderSpecValue()
    setup = SetupPut(
        expected_editor_revision=1, render_spec=spec, library_style_fields=["font_size_px"]
    )
    assert setup.library_style_fields == ["font_size_px"]
    assert SetupPut(expected_editor_revision=1, render_spec=spec).library_style_fields == []
    editor = EditorSaveRequest(
        expected_editor_revision=1,
        expected_active_extraction_id=None,
        render_spec=spec,
        library_style_fields=["alignment", "font_artifact_id"],
    )
    assert editor.library_style_fields == ["alignment", "font_artifact_id"]
    with pytest.raises(ValidationError, match="Unknown subtitle style fields"):
        SetupPut(expected_editor_revision=1, render_spec=spec, library_style_fields=["nope"])
