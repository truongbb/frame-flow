"""Library style ownership and the missing-asset message (design 7.6, 7.7; plan unit C)."""

from __future__ import annotations

import json

import pytest
from frameflow.ai import runs, tools
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.library import OWNERSHIP_RELEASE_FIELDS
from frameflow.domain.render import (
    RenderSpec,
    RenderSpecValue,
    Watermark,
    carry_user_ownership,
)
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import ValidationFailed
from frameflow.services.editor.save import validate_render_spec_assets

pytest_plugins = ("tests.engine.ai.test_runs",)

RECT = NormalizedRect(x=0.1, y=0.1, width=0.2, height=0.1)


def _with_style(spec: RenderSpecValue, **style) -> RenderSpecValue:
    return spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(update=style)})


# --- carry_user_ownership with library_style_fields -----------------------------------------


def test_a_field_applied_from_the_library_is_not_owned_after_save():
    stored = RenderSpecValue()
    incoming = _with_style(stored, outline_px=5.0, primary_color="#FF0000FF")
    saved = carry_user_ownership(stored, incoming, ["outline_px", "primary_color"])
    assert saved.user_style_fields == []
    # The values themselves are saved as sent.
    assert saved.subtitle_style.outline_px == 5.0


def test_a_field_the_user_changed_outside_the_list_is_owned():
    stored = RenderSpecValue()
    incoming = _with_style(stored, outline_px=5.0, font_size_px=60)
    saved = carry_user_ownership(stored, incoming, ["outline_px"])
    assert saved.user_style_fields == ["font_size_px"]


def test_a_field_owned_before_and_set_again_by_the_library_is_released():
    first = carry_user_ownership(RenderSpecValue(), _with_style(RenderSpecValue(), outline_px=5.0))
    assert first.user_style_fields == ["outline_px"]
    # Library overwrite with a different value, and with the same value: both release the field.
    for value in (2.0, 5.0):
        saved = carry_user_ownership(first, _with_style(first, outline_px=value), ["outline_px"])
        assert saved.user_style_fields == []


def test_release_leaves_other_owned_fields_alone():
    first = carry_user_ownership(
        RenderSpecValue(), _with_style(RenderSpecValue(), outline_px=5.0, shadow_px=2.0)
    )
    saved = carry_user_ownership(first, _with_style(first, outline_px=1.0), ["outline_px"])
    assert saved.user_style_fields == ["shadow_px"]


def test_the_font_and_position_fields_can_be_released_too():
    stored = RenderSpecValue()
    incoming = _with_style(stored, font_artifact_id=new_id(), alignment=8, margin_left_px=10)
    saved = carry_user_ownership(
        stored, incoming, ["font_artifact_id", "alignment", "margin_left_px"]
    )
    assert saved.user_style_fields == []
    assert set(OWNERSHIP_RELEASE_FIELDS) >= {"font_artifact_id", "alignment", "margin_left_px"}


def test_an_empty_list_behaves_as_before():
    stored = RenderSpecValue()
    incoming = _with_style(stored, outline_px=5.0)
    assert carry_user_ownership(stored, incoming, ()).user_style_fields == ["outline_px"]
    assert carry_user_ownership(stored, incoming).user_style_fields == ["outline_px"]


def test_a_name_that_is_not_a_style_field_is_ignored():
    stored = RenderSpecValue()
    saved = carry_user_ownership(
        stored, _with_style(stored, outline_px=5.0), ["not_a_field", "shadow_px"]
    )
    assert saved.user_style_fields == ["outline_px"]


def test_the_box_ownership_is_not_touched_by_the_list():
    box = RenderSpecValue(subtitle_box=NormalizedRect(x=0.1, y=0.8, width=0.8, height=0.12))
    saved = carry_user_ownership(RenderSpecValue(), box, ["outline_px"])
    assert saved.subtitle_box_user_set is True


# --- a missing library copy: a clear message, on every asset kind ---------------------------


def _image_watermark(artifact_id: str) -> Watermark:
    return Watermark(id=new_id(), kind="image", image_artifact_id=artifact_id, rect=RECT)


def test_a_missing_watermark_image_names_the_watermark_and_asks_to_add_it_again(app_db, project):
    spec = RenderSpecValue(watermarks=[_image_watermark(new_id())])
    with pytest.raises(ValidationFailed) as e:
        validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    message = e.value.field_errors["render_spec.watermarks[0].image_artifact_id"][0]
    assert "Watermark 1" in message and "add it again" in message.lower()
    assert "Watermark 1" in str(e.value) and "add it again" in str(e.value).lower()


def test_a_missing_watermark_font_names_the_watermark_and_asks_to_add_it_again(app_db, project):
    spec = RenderSpecValue(
        watermarks=[
            Watermark(id=new_id(), kind="text", text="hi", rect=RECT, font_artifact_id=new_id())
        ]
    )
    with pytest.raises(ValidationFailed) as e:
        validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    message = e.value.field_errors["render_spec.watermarks[0].font_artifact_id"][0]
    assert "Watermark 1" in message and "font" in message.lower()
    assert "add it again" in message.lower()


def test_a_missing_style_font_names_the_style_font_and_asks_to_add_it_again(app_db, project):
    spec = _with_style(RenderSpecValue(), font_artifact_id=new_id())
    with pytest.raises(ValidationFailed) as e:
        validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    message = e.value.field_errors["render_spec.subtitle_style.font_artifact_id"][0]
    assert "subtitle style font" in message.lower() and "add it again" in message.lower()
    assert "subtitle style font" in str(e.value).lower()


def test_a_wrong_kind_artifact_keeps_the_old_message(app_db, project, make_artifact):
    music = make_artifact(kind="music", rel_path="assets/m.m4a", content=b"m")
    spec = RenderSpecValue(watermarks=[_image_watermark(music.id)])
    with pytest.raises(ValidationFailed) as e:
        validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)
    assert e.value.field_errors["render_spec.watermarks[0].image_artifact_id"] == [
        "Watermark artifact is missing or not ready"
    ]
    assert str(e.value) == "Invalid render assets"


def test_ready_assets_pass(app_db, project, make_artifact):
    image = make_artifact(kind="watermark", rel_path="assets/w.png", content=b"w")
    font = make_artifact(kind="font", rel_path="assets/f.ttf", content=b"f")
    spec = _with_style(
        RenderSpecValue(watermarks=[_image_watermark(image.id)]), font_artifact_id=font.id
    )
    validate_render_spec_assets(app_db.connection(), project_id=project.id, spec=spec)


# --- the AI never sets or clears the ownership list -----------------------------------------


def test_an_ai_write_leaves_user_style_fields_unchanged(run_context, source_with_active_set):
    ctx, create = run_context
    src, _ = source_with_active_set
    # The user owns outline_px; the library set shadow_px (so it is not owned).
    stored = carry_user_ownership(
        None, _with_style(RenderSpecValue(), outline_px=6.0, shadow_px=2.0), ["shadow_px"]
    )
    assert stored.user_style_fields == ["outline_px"]
    with ctx.db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=src.id,
                revision=get_source_video(tx.conn, src.id).editor_revision,
                value=stored,
                updated_at=tx.now_iso,
            ),
        )
    create(src)
    run = dict(runs.claim(ctx.db), command_id="own")
    forged = _with_style(stored, shadow_px=0.0, font_size_px=52).model_copy(
        update={"user_style_fields": ["shadow_px", "font_size_px"]}
    )
    payload = {"render_spec": json.loads(forged.model_dump_json()), "reason": "Try to release"}
    # The tool takes no ownership list: the argument schema refuses it.
    refused = tools.dispatch_tool(
        ctx, run, "update_render_spec", {**payload, "library_style_fields": ["outline_px"]}
    )
    assert refused["status"] == "error", refused
    assert get_render_spec(ctx.db.connection(), src.id).value.user_style_fields == ["outline_px"]
    result = tools.dispatch_tool(ctx, run, "update_render_spec", payload)
    assert result["status"] == "ok", result
    spec = get_render_spec(ctx.db.connection(), src.id).value
    assert spec.user_style_fields == ["outline_px"]
    assert spec.subtitle_style.outline_px == 6.0 and spec.subtitle_style.font_size_px == 52
