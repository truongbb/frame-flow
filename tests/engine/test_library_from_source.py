"""Saving a video draft's watermarks, subtitle style or whole preset into the libraries."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from conftest import png_bytes
from frameflow.db.repositories.presets import get_preset, list_presets
from frameflow.db.repositories.subtitle_style_library import list_style_items
from frameflow.db.repositories.watermark_library import get_watermark_item, list_watermark_items
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.library import STYLE_POSITION_FIELDS
from frameflow.domain.preset import default_preset_value
from frameflow.domain.render import SubtitleStyle, Watermark, WatermarkPlacement
from frameflow.domain.types import NormalizedRect, new_id

PNG = png_bytes((40, 20))
PNG2 = png_bytes((8, 8))
FONT = b"OTTO" + b"\0" * 32
RECT = NormalizedRect(x=0.1, y=0.2, width=0.3, height=0.1)


def _library_files(app_data_dir):
    files = []
    for folder in ("library/watermarks", "library/styles"):
        path = app_data_dir / folder
        if path.exists():
            files += sorted(p.name for p in path.iterdir())
    return files


def _image_artifact(make_artifact, content=PNG):
    return make_artifact(kind="watermark", rel_path=f"assets/{new_id()}.png", content=content)


def _font_artifact(make_artifact, content=FONT):
    return make_artifact(kind="font", rel_path=f"assets/{new_id()}.otf", content=content)


def _image_mark(artifact, **extra) -> Watermark:
    return Watermark(id=new_id(), kind="image", image_artifact_id=artifact.id, rect=RECT, **extra)


def _text_mark(text="Chữ", **extra) -> Watermark:
    return Watermark(id=new_id(), kind="text", text=text, rect=RECT, **extra)


def _dump(model) -> dict:
    return model.model_dump(mode="json")


# --- POST /watermark-library/from-source ----------------------------------------------------


def _from_source_wm(api_client, project_headers, source, mark, name="Logo"):
    return api_client.post(
        "/watermark-library/from-source",
        json={"source_id": source.id, "watermark": _dump(mark), "name": name},
        headers=project_headers,
    )


def test_watermark_from_source_copies_the_image(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db, project
):
    source = make_source_video()
    artifact = _image_artifact(make_artifact)
    mark = _image_mark(artifact, opacity=0.5)
    response = _from_source_wm(api_client, project_headers, source, mark)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Logo" and body["kind"] == "image" and body["opacity"] == 0.5
    assert body["image_sha256"] == sha256_bytes(PNG)
    assert body["placement"] == {"mode": "free", "rect": _dump(RECT)}
    [name] = _library_files(app_data_dir)
    row = get_watermark_item(app_db.connection(), body["id"])
    assert (app_data_dir / row.image_rel_path).read_bytes() == PNG and name in row.image_rel_path
    # the project artifact stays where it was
    assert (Path(project.root_path) / artifact.path).read_bytes() == PNG


def test_watermark_from_source_keeps_a_placement(
    api_client, project_headers, make_source_video, make_artifact
):
    source = make_source_video()
    placement = WatermarkPlacement(anchor="top_left", margin_x_pct=5, margin_y_pct=6, width_pct=20)
    mark = _image_mark(_image_artifact(make_artifact), placement=placement)
    body = _from_source_wm(api_client, project_headers, source, mark).json()
    assert body["placement"]["mode"] == "anchor" and body["placement"]["anchor"] == "top_left"
    assert body["placement"]["width_pct"] == 20


def test_watermark_from_source_text_with_its_own_font(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir
):
    source = make_source_video()
    mark = _text_mark(font_artifact_id=_font_artifact(make_artifact).id, font_size_px=44)
    body = _from_source_wm(api_client, project_headers, source, mark).json()
    assert body["kind"] == "text" and body["text"] == "Chữ" and body["font_size_px"] == 44
    assert body["font_sha256"] == sha256_bytes(FONT) and body["image_sha256"] is None
    assert len(_library_files(app_data_dir)) == 1


def test_watermark_from_source_reuses_the_same_content(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    first = _from_source_wm(
        api_client, project_headers, source, _image_mark(_image_artifact(make_artifact))
    ).json()
    # same bytes in another artifact, another id and name: the first item comes back
    again = _from_source_wm(
        api_client,
        project_headers,
        source,
        _image_mark(_image_artifact(make_artifact)),
        name="Other name",
    )
    assert again.status_code == 201 and again.json()["id"] == first["id"]
    assert len(list_watermark_items(app_db.connection())) == 1
    assert len(_library_files(app_data_dir)) == 1


def test_watermark_from_source_suffixes_a_clashing_name(
    api_client, project_headers, make_source_video, make_artifact
):
    source = make_source_video()
    names = []
    for content in (PNG, PNG2, png_bytes((6, 6))):
        mark = _image_mark(_image_artifact(make_artifact, content))
        names.append(_from_source_wm(api_client, project_headers, source, mark).json()["name"])
    assert names == ["Logo", "Logo (2)", "Logo (3)"]


def test_watermark_from_source_refuses_bad_artifacts(
    api_client,
    project_headers,
    make_source_video,
    make_artifact,
    make_project,
    app_data_dir,
    app_db,
):
    source = make_source_video()
    other = make_project()
    foreign = make_artifact(
        kind="watermark", rel_path="assets/x.png", content=PNG, project_override=other
    )
    wrong_kind = _font_artifact(make_artifact)
    for artifact_id in (new_id(), foreign.id, wrong_kind.id):
        mark = Watermark(id=new_id(), kind="image", image_artifact_id=artifact_id, rect=RECT)
        response = _from_source_wm(api_client, project_headers, source, mark)
        assert response.status_code == 422, response.text
    unknown_font = _text_mark(font_artifact_id=new_id())
    assert _from_source_wm(api_client, project_headers, source, unknown_font).status_code == 422
    assert list_watermark_items(app_db.connection()) == []
    assert _library_files(app_data_dir) == []


def test_watermark_from_source_unknown_source_and_changed_file(
    api_client, project_headers, make_source_video, make_artifact, project, app_data_dir
):
    artifact = _image_artifact(make_artifact)
    mark = _image_mark(artifact)

    unknown = SimpleNamespace(id=new_id())
    assert _from_source_wm(api_client, project_headers, unknown, mark).status_code == 404
    source = make_source_video()
    (Path(project.root_path) / artifact.path).write_bytes(PNG + b"changed")
    response = _from_source_wm(api_client, project_headers, source, mark)
    assert response.status_code == 404 and response.json()["code"] == "ARTIFACT_MISSING"
    assert _library_files(app_data_dir) == []


def test_from_source_needs_a_project_header(api_client, make_source_video):
    response = api_client.post(
        "/watermark-library/from-source",
        json={
            "source_id": make_source_video().id,
            "watermark": _dump(_text_mark()),
            "name": "N",
        },
    )
    assert response.status_code == 422


# --- POST /subtitle-style-library/from-source -----------------------------------------------


def _from_source_style(api_client, project_headers, source, style, name="Kiểu"):
    return api_client.post(
        "/subtitle-style-library/from-source",
        json={"source_id": source.id, "style": _dump(style), "name": name},
        headers=project_headers,
    )


def test_style_from_source_keeps_only_presentation_fields_and_copies_the_font(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir
):
    source = make_source_video()
    style = SubtitleStyle(
        font_artifact_id=_font_artifact(make_artifact).id,
        font_size_px=64,
        primary_color="#FF0000FF",
        alignment=8,
        margin_left_px=11,
        margin_vertical_px=99,
    )
    response = _from_source_style(api_client, project_headers, source, style)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["style"]["font_size_px"] == 64 and body["style"]["primary_color"] == "#FF0000FF"
    for name in (*STYLE_POSITION_FIELDS, "font_artifact_id"):
        assert name not in body["style"]
    assert body["font_sha256"] == sha256_bytes(FONT)
    assert len(_library_files(app_data_dir)) == 1


def test_style_from_source_reuses_the_same_content_and_suffixes_names(
    api_client, project_headers, make_source_video, make_artifact, app_db
):
    source = make_source_video()
    style = SubtitleStyle(font_size_px=64)
    first = _from_source_style(api_client, project_headers, source, style).json()
    # position fields do not count: the same presentation is the same style
    same = SubtitleStyle(font_size_px=64, alignment=8, margin_vertical_px=5)
    again = _from_source_style(api_client, project_headers, source, same, name="Khác")
    assert again.json()["id"] == first["id"]
    other = _from_source_style(api_client, project_headers, source, SubtitleStyle(font_size_px=70))
    assert other.json()["name"] == "Kiểu (2)"
    assert len(list_style_items(app_db.connection())) == 2


def test_style_from_source_refuses_an_unknown_font(
    api_client, project_headers, make_source_video, app_data_dir, app_db
):
    source = make_source_video()
    style = SubtitleStyle(font_artifact_id=new_id())
    response = _from_source_style(api_client, project_headers, source, style)
    assert response.status_code == 422
    assert list_style_items(app_db.connection()) == [] and _library_files(app_data_dir) == []


# --- POST /presets/from-source --------------------------------------------------------------


def _draft_preset(watermarks, *, style=None) -> dict:
    value = _dump(default_preset_value())
    value["render_spec_defaults"]["watermarks"] = [_dump(w) for w in watermarks]
    if style is not None:
        value["render_spec_defaults"]["subtitle_style"] = _dump(style)
    return value


def _preset_from_source(api_client, project_headers, source, preset, name="Preset mới"):
    return api_client.post(
        "/presets/from-source",
        json={"source_id": source.id, "preset": preset, "name": name},
        headers=project_headers,
    )


def test_preset_from_source_turns_every_watermark_into_a_slot_in_order(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    marks = [
        _text_mark("Một"),
        _image_mark(_image_artifact(make_artifact), enabled=False),
        _text_mark("Ba", font_artifact_id=_font_artifact(make_artifact).id, font_size_px=40),
        _text_mark("Bốn", opacity=0.4),
    ]
    response = _preset_from_source(api_client, project_headers, source, _draft_preset(marks))
    assert response.status_code == 201, response.text
    body = response.json()
    preset = body["preset"]
    assert preset["name"] == "Preset mới" and preset["revision"] == 1
    assert preset["render_spec_defaults"]["watermarks"] == []
    slots = preset["watermark_slots"]
    assert [s["source"] for s in slots] == ["inline", "library", "library", "inline"]
    assert [s["enabled"] for s in slots] == [True, False, True, True]
    assert slots[0]["inline"]["text"] == "Một" and slots[3]["inline"]["text"] == "Bốn"
    assert slots[1]["inline"] is None and slots[2]["inline"] is None
    assert len({s["slot_id"] for s in slots}) == 4
    created = body["created_library_items"]
    assert [c["kind"] for c in created] == ["watermark", "watermark"]
    assert [c["id"] for c in created] == [slots[1]["library_id"], slots[2]["library_id"]]
    assert [c["name"] for c in created] == [
        "Preset mới – watermark 2",
        "Preset mới – watermark 3",
    ]
    conn = app_db.connection()
    stored = get_preset(conn, preset["id"])
    assert stored is not None and stored.watermark_slots is not None
    items = {i.id: i for i in list_watermark_items(conn)}
    assert set(items) == {c["id"] for c in created}
    assert all(i.created_by_preset_id == preset["id"] for i in items.values())
    assert len(_library_files(app_data_dir)) == 2


def test_preset_from_source_custom_subtitle_font_becomes_a_library_style(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    style = SubtitleStyle(
        font_artifact_id=_font_artifact(make_artifact).id,
        font_size_px=70,
        alignment=8,
        margin_vertical_px=123,
    )
    response = _preset_from_source(
        api_client, project_headers, source, _draft_preset([], style=style)
    )
    assert response.status_code == 201, response.text
    body = response.json()
    preset = body["preset"]
    [created] = body["created_library_items"]
    assert created["kind"] == "subtitle_style" and created["name"] == "Preset mới – kiểu chữ"
    assert preset["subtitle_style_id"] == created["id"]
    inline = preset["render_spec_defaults"]["subtitle_style"]
    # the font moved to the library; the position stays with the preset
    assert inline["font_artifact_id"] is None
    assert inline["alignment"] == 8 and inline["margin_vertical_px"] == 123
    assert preset["watermark_slots"] == []
    [item] = list_style_items(app_db.connection())
    assert item.id == created["id"] and item.style.font_size_px == 70
    assert item.created_by_preset_id == preset["id"] and item.font_sha256 == sha256_bytes(FONT)
    assert len(_library_files(app_data_dir)) == 1


def test_preset_from_source_without_custom_files_creates_no_library_items(
    api_client, project_headers, make_source_video, app_db
):
    source = make_source_video()
    draft = _draft_preset([_text_mark("Chỉ chữ")])
    body = _preset_from_source(api_client, project_headers, source, draft).json()
    assert body["created_library_items"] == []
    assert [s["source"] for s in body["preset"]["watermark_slots"]] == ["inline"]
    assert body["preset"]["subtitle_style_id"] is None
    assert list_watermark_items(app_db.connection()) == []


def test_preset_from_source_reuses_items_with_the_same_content(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    mark = _image_mark(_image_artifact(make_artifact))
    first = _preset_from_source(
        api_client, project_headers, source, _draft_preset([mark]), name="A"
    ).json()
    again = _preset_from_source(
        api_client, project_headers, source, _draft_preset([mark]), name="B"
    ).json()
    assert len(first["created_library_items"]) == 1 and again["created_library_items"] == []
    assert (
        again["preset"]["watermark_slots"][0]["library_id"]
        == first["preset"]["watermark_slots"][0]["library_id"]
    )
    assert len(list_watermark_items(app_db.connection())) == 1
    assert len(_library_files(app_data_dir)) == 1


def test_preset_from_source_failure_leaves_no_rows_and_no_files(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    music = make_artifact(kind="music", rel_path="assets/m.mp3", content=b"mp3")
    draft = _draft_preset(
        [
            _image_mark(_image_artifact(make_artifact)),
            _image_mark(_image_artifact(make_artifact, PNG2)),
        ],
        style=SubtitleStyle(font_artifact_id=_font_artifact(make_artifact).id),
    )
    # the draft passes the artifact checks, then the preset refuses added music: after the copies
    draft["render_spec_defaults"]["audio"]["music_artifact_id"] = music.id
    before = list_presets(app_db.connection())
    response = _preset_from_source(api_client, project_headers, source, draft)
    assert response.status_code == 422, response.text
    assert "music" in str(response.json()["field_errors"])
    assert list_presets(app_db.connection()) == before
    assert list_watermark_items(app_db.connection()) == []
    assert list_style_items(app_db.connection()) == []
    assert _library_files(app_data_dir) == []


def test_preset_from_source_refuses_unknown_artifacts_and_sources(
    api_client, project_headers, make_source_video, make_artifact, app_data_dir, app_db
):
    source = make_source_video()
    bad = Watermark(id=new_id(), kind="image", image_artifact_id=new_id(), rect=RECT)
    response = _preset_from_source(api_client, project_headers, source, _draft_preset([bad]))
    assert response.status_code == 422
    good = _draft_preset([_text_mark()])

    unknown = SimpleNamespace(id=new_id())
    assert _preset_from_source(api_client, project_headers, unknown, good).status_code == 404
    assert [p for p in list_presets(app_db.connection()) if p.name == "Preset mới"] == []
    assert _library_files(app_data_dir) == []


def test_preset_from_source_keeps_a_preset_that_is_already_in_slot_form(
    api_client, project_headers, make_source_video, make_artifact
):
    source = make_source_video()
    created = _preset_from_source(
        api_client,
        project_headers,
        source,
        _draft_preset([_image_mark(_image_artifact(make_artifact))]),
    ).json()["preset"]
    value = {
        k: v for k, v in created.items()
        if k not in ("id", "revision", "created_at", "updated_at", "is_default")
    }
    again = _preset_from_source(api_client, project_headers, source, value, name="Bản sao").json()
    assert again["preset"]["watermark_slots"] == created["watermark_slots"]
    assert again["created_library_items"] == []
