"""What the user set by hand survives an AI re-run: cues, subtitle style, subtitle box, region."""

import json

import pytest
from frameflow.ai import content, runs, tools
from frameflow.ai import setup_tools as setup
from frameflow.api.schemas.editor import EditorSaveRequest
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import list_active_segments, list_user_edited_segment_ids
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import (
    RenderSpec,
    RenderSpecValue,
    SubtitleStyle,
    carry_user_ownership,
)
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import InvalidStateTransition
from frameflow.services.editor.save import save_editor_draft

pytest_plugins = ("tests.engine.ai.test_runs",)

BOX = {"x": 0.1, "y": 0.8, "width": 0.8, "height": 0.12}
MOVED = {"x": 0.1, "y": 0.6, "width": 0.8, "height": 0.12}


# --- the ownership markers (domain) ------------------------------------------------------


def _with_style(spec: RenderSpecValue, **style) -> RenderSpecValue:
    return spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(update=style)})


def test_a_user_save_marks_the_changed_style_fields_and_box():
    stored = RenderSpecValue()
    saved = carry_user_ownership(
        stored,
        _with_style(stored, outline_px=5.0, font_size_px=60).model_copy(
            update={"subtitle_box": NormalizedRect(**BOX)}
        ),
    )
    assert sorted(saved.user_style_fields) == ["font_size_px", "outline_px"]
    assert saved.subtitle_box_user_set is True


def test_unchanged_fields_stay_unowned_and_owned_fields_stay_owned():
    stored = carry_user_ownership(RenderSpecValue(), _with_style(RenderSpecValue(), outline_px=5.0))
    # A later save that only changes another field keeps the earlier one owned.
    saved = carry_user_ownership(stored, _with_style(stored, shadow_px=2.0))
    assert sorted(saved.user_style_fields) == ["outline_px", "shadow_px"]
    # A save that changes nothing adds nothing and a box nobody touched is not the user's.
    same = carry_user_ownership(saved, saved)
    assert same == saved and same.subtitle_box_user_set is False


def test_client_cannot_forge_or_clear_the_markers():
    stored = carry_user_ownership(RenderSpecValue(), _with_style(RenderSpecValue(), outline_px=5.0))
    forged = stored.model_copy(update={"user_style_fields": [], "subtitle_box_user_set": True})
    saved = carry_user_ownership(stored, forged)
    assert saved.user_style_fields == ["outline_px"]
    assert saved.subtitle_box_user_set is False  # no box, so nothing to own


def test_removing_the_box_releases_it_and_a_moved_box_stays_owned():
    boxed = carry_user_ownership(
        RenderSpecValue(), RenderSpecValue(subtitle_box=NormalizedRect(**BOX))
    )
    assert boxed.subtitle_box_user_set is True
    moved = carry_user_ownership(boxed, boxed.model_copy(update={"subtitle_box": NormalizedRect(**MOVED)}))
    assert moved.subtitle_box_user_set is True
    assert carry_user_ownership(moved, moved.model_copy(update={"subtitle_box": None})).subtitle_box_user_set is False


def test_unknown_style_field_names_are_rejected():
    with pytest.raises(ValueError):
        RenderSpecValue(user_style_fields=["not_a_field"])
    assert set(RenderSpecValue(user_style_fields=["outline_px"]).user_style_fields) <= set(
        SubtitleStyle.model_fields
    )


# --- rule 1: user-edited cues ------------------------------------------------------------


def _editor_save(ctx, project, src, *, commands=(), render_spec=None):
    current = get_source_video(ctx.db.connection(), src.id)
    stored = get_render_spec(ctx.db.connection(), src.id)
    save_editor_draft(
        ctx.db,
        project=project,
        source_id=src.id,
        request=EditorSaveRequest(
            expected_editor_revision=current.editor_revision,
            expected_active_extraction_id=current.active_extraction_id,
            commands=list(commands),
            render_spec=render_spec or (stored.value if stored else RenderSpecValue()),
        ),
    )
    return get_source_video(ctx.db.connection(), src.id)


def _cues(ctx, src):
    return list_active_segments(
        ctx.db.connection(), get_source_video(ctx.db.connection(), src.id).active_extraction_id
    )


def _add_ai_cue(ctx, run, text="B"):
    applied = content.apply_segment_changes(
        ctx,
        run,
        [
            {
                "op": "create",
                "draft_id": "draft:b",
                "start_ms": 1000,
                "end_ms": 1900,
                "source_text": text,
            }
        ],
        "Add a cue",
        [],
        "seed",
    )
    run["expected_editor_revision"] = applied["applied_revision"]


def test_ai_written_cues_are_not_the_users(run_context, source_with_active_set, project):
    ctx, create = run_context
    src, cue = source_with_active_set
    create(src)
    run = runs.claim(ctx.db)
    _add_ai_cue(ctx, run)
    content.apply_segment_changes(
        ctx,
        run,
        [{"op": "patch", "id": cue.id, "translated_text": "Xin chào"}],
        "Translate",
        [],
        "translate",
    )
    cues = _cues(ctx, src)
    assert len(cues) == 2
    for row in cues:
        assert row.review_status != "edited" and row.user_edited_at is None
    # So a later extraction does not wait for the user's approval because of the AI's own text.
    extraction_id = get_source_video(ctx.db.connection(), src.id).active_extraction_id
    assert list_user_edited_segment_ids(ctx.db.connection(), extraction_id) == []
    # A hand edit is what makes a cue the user's.
    _editor_save(
        ctx,
        project,
        src,
        commands=[{"op": "patch", "id": cue.id, "translated_text": "Chào bạn"}],
    )
    edited = next(r for r in _cues(ctx, src) if r.id == cue.id)
    assert edited.review_status == "edited" and edited.user_edited_at is not None
    assert list_user_edited_segment_ids(ctx.db.connection(), extraction_id) == [cue.id]


def test_ai_cannot_split_merge_or_delete_a_user_edited_cue(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    src, cue = source_with_active_set
    first = create(src)
    run = runs.claim(ctx.db)
    _add_ai_cue(ctx, run)
    other = next(r for r in _cues(ctx, src) if r.id != cue.id)
    runs.cancel_run(ctx, project.id, first.id)
    _editor_save(
        ctx, project, src, commands=[{"op": "patch", "id": cue.id, "source_text": "Tay sửa"}]
    )
    create(get_source_video(ctx.db.connection(), src.id))
    run = runs.claim(ctx.db)
    side = (
        {"draft_id": "draft:l", "source_text": "a", "translated_text": None},
        {"draft_id": "draft:r", "source_text": "b", "translated_text": None},
    )
    attempts = {
        "split": {"op": "split", "id": cue.id, "at_ms": 500, "left": side[0], "right": side[1]},
        "merge": {
            "op": "merge",
            "ids": [cue.id, other.id],
            "draft_id": "draft:m",
            "source_text": "ab",
            "translated_text": None,
        },
        "delete": {"op": "delete", "id": cue.id},
        "patch": {"op": "patch", "id": cue.id, "source_text": "AI"},
    }
    for name, command in attempts.items():
        with pytest.raises(InvalidStateTransition, match="edited by the user"):
            content.apply_segment_changes(ctx, run, [command], "Try", [], f"try-{name}")
    texts = {r.id: r.source_text for r in _cues(ctx, src)}
    assert texts[cue.id] == "Tay sửa" and len(texts) == 2


# --- rule 2: style and box ---------------------------------------------------------------


def _store(ctx, src, value):
    with ctx.db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=src.id,
                revision=get_source_video(tx.conn, src.id).editor_revision,
                value=value,
                updated_at=tx.now_iso,
            ),
        )


def test_editor_save_records_the_style_and_box_the_user_changed(
    run_context, source_with_active_set, project
):
    ctx, _ = run_context
    src, _cue = source_with_active_set
    changed = _with_style(RenderSpecValue(), outline_px=6.0).model_copy(
        update={"subtitle_box": NormalizedRect(**BOX)}
    )
    _editor_save(ctx, project, src, render_spec=changed)
    saved = get_render_spec(ctx.db.connection(), src.id).value
    assert saved.user_style_fields == ["outline_px"]
    assert saved.subtitle_box_user_set is True
    # Saving again with a client that forgot the markers does not lose them.
    again = saved.model_copy(update={"user_style_fields": [], "subtitle_box_user_set": False})
    _editor_save(ctx, project, src, render_spec=_with_style(again, shadow_px=1.0))
    saved = get_render_spec(ctx.db.connection(), src.id).value
    assert sorted(saved.user_style_fields) == ["outline_px", "shadow_px"]
    assert saved.subtitle_box_user_set is True


def test_set_subtitle_layout_keeps_user_style_fields_and_box(run_context, source_with_active_set):
    ctx, create = run_context
    src, _ = source_with_active_set
    mine = carry_user_ownership(
        None,
        _with_style(RenderSpecValue(), outline_px=6.0).model_copy(
            update={"subtitle_box": NormalizedRect(**BOX)}
        ),
    )
    _store(ctx, src, mine)
    create(src)
    run = dict(runs.claim(ctx.db), command_id="layout")
    result = tools.dispatch_tool(
        ctx,
        run,
        "set_subtitle_layout",
        {
            "subtitle_box": MOVED,
            "masks": [],
            "style": {"outline_px": 1.0, "font_size_px": 40},
            "reason": "Nicer",
        },
    )
    assert result["status"] == "ok", result
    assert sorted(result["kept_user_settings"]) == ["subtitle_box", "subtitle_style.outline_px"]
    spec = get_render_spec(ctx.db.connection(), src.id).value
    assert spec.subtitle_style.outline_px == 6.0  # the user's
    assert spec.subtitle_style.font_size_px == 40  # the AI's change to another field applies
    assert spec.subtitle_box.model_dump() == BOX
    assert spec.user_style_fields == ["outline_px"] and spec.subtitle_box_user_set is True


def test_update_render_spec_cannot_clear_or_forge_ownership(run_context, source_with_active_set):
    ctx, create = run_context
    src, _ = source_with_active_set
    mine = _with_style(RenderSpecValue(), alignment=8).model_copy(
        update={"user_style_fields": ["alignment"]}
    )
    _store(ctx, src, mine)
    create(src)
    run = dict(runs.claim(ctx.db), command_id="render")
    proposed = _with_style(mine, alignment=2, font_size_px=52).model_copy(
        update={"user_style_fields": [], "subtitle_box_user_set": True}
    )
    result = tools.dispatch_tool(
        ctx,
        run,
        "update_render_spec",
        {"render_spec": json.loads(proposed.model_dump_json()), "reason": "Fix the preview"},
    )
    assert result["status"] == "ok", result
    spec = get_render_spec(ctx.db.connection(), src.id).value
    assert (spec.subtitle_style.alignment, spec.subtitle_style.font_size_px) == (8, 52)
    assert spec.user_style_fields == ["alignment"] and spec.subtitle_box_user_set is False


def test_source_context_lists_what_the_user_owns(run_context, source_with_active_set):
    ctx, create = run_context
    src, cue = source_with_active_set
    ctx.db.connection().execute("UPDATE segments SET user_edited_at=updated_at WHERE id=?", (cue.id,))
    _store(
        ctx,
        src,
        carry_user_ownership(None, _with_style(RenderSpecValue(), outline_px=6.0)),
    )
    create(src)
    run = runs.claim(ctx.db)
    owned = tools.source_context(ctx, run)["user_owned"]
    assert owned["locked_segment_ids"] == [cue.id]
    assert owned["subtitle_style_fields"] == ["outline_px"]
    assert owned["subtitle_box"] is False
    assert owned["subtitle_region_changed_since_extraction"] is False


# --- rule 3: the box moved after the subtitles were read ---------------------------------


def _ocr_extraction(ctx, src, region):
    ctx.db.connection().execute(
        "UPDATE extractions SET mode='ocr', region_json=? WHERE id=?",
        (json.dumps(region), src.active_extraction_id),
    )


def _boxed(ctx, src, box):
    _store(
        ctx,
        src,
        carry_user_ownership(None, RenderSpecValue(subtitle_box=NormalizedRect(**box))),
    )


def test_region_changed_only_for_a_user_box_that_differs_from_the_extraction(
    run_context, source_with_active_set
):
    ctx, _ = run_context
    src, _ = source_with_active_set
    conn = ctx.db.connection()

    def changed():
        row = get_render_spec(conn, src.id)
        return setup.subtitle_region_changed(
            conn, get_source_video(conn, src.id), row.value if row else None
        )

    assert changed() is False  # no render spec
    _ocr_extraction(ctx, src, BOX)
    _boxed(ctx, src, BOX)
    assert changed() is False  # the subtitles were read in this very box
    _boxed(ctx, src, MOVED)
    assert changed() is True  # the user moved it since
    # A box the user did not draw (the extraction put it there) never triggers a re-read.
    _store(ctx, src, RenderSpecValue(subtitle_box=NormalizedRect(**MOVED)))
    assert changed() is False
    # Speech-only extractions read no region.
    _boxed(ctx, src, MOVED)
    ctx.db.connection().execute("UPDATE extractions SET mode='asr', region_json=NULL")
    assert changed() is False


def test_finish_run_is_refused_until_the_ai_re_extracts_the_new_region(
    run_context, source_with_active_set
):
    ctx, create = run_context
    src, _ = source_with_active_set
    _ocr_extraction(ctx, src, BOX)
    _boxed(ctx, src, MOVED)
    create(src)
    run = dict(runs.claim(ctx.db), command_id="gate")
    assert tools.source_context(ctx, run)["user_owned"]["subtitle_region_changed_since_extraction"]
    report = tools.dispatch_tool(ctx, run, "get_quality_report", {})["report"]
    assert "subtitle_region_changed" in [i["type"] for i in report["issues"]]
    assert report["status"] != "pass"
    # Once the run has asked for the extraction, the gate no longer repeats it (a pending
    # approval of the new set must not trap the run).
    ctx.db.connection().execute(
        "INSERT INTO ai_media_operations VALUES(?,?,?,?,?,?,?)",
        (new_id(), run["id"], "x", "run_extraction", None, "{}", None),
    )
    report = tools.dispatch_tool(ctx, run, "get_quality_report", {})["report"]
    assert "subtitle_region_changed" not in [i["type"] for i in report["issues"]]


def test_run_extraction_reads_the_users_box_not_a_stale_region(
    run_context, source_with_active_set, monkeypatch
):
    ctx, create = run_context
    src, _ = source_with_active_set
    _ocr_extraction(ctx, src, BOX)
    _boxed(ctx, src, MOVED)
    create(src)
    run = dict(runs.claim(ctx.db), command_id="extract")
    seen = {}

    def fake_prepare(conn, source, config, registry):
        seen["region"] = config.region
        raise RuntimeError("stop before queueing")

    monkeypatch.setattr("frameflow.media.extraction.service.prepare_extract_input", fake_prepare)
    monkeypatch.setattr("frameflow.api.routes.tools.get_model_registry", lambda ctx: None)
    with pytest.raises(RuntimeError):
        # The model proposes another region and an older one is saved: the user's box wins.
        setup.run_extraction(ctx, run, mode="ocr", region=BOX)
    assert seen["region"].model_dump() == MOVED


def test_an_extraction_keeps_the_box_the_user_drew(run_context, source_with_active_set):
    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import expand_subtitle_cover

    ctx, _ = run_context
    src, _ = source_with_active_set
    detected = (
        MaskKeyframe(
            start_ms=0, end_ms=1000, rect=NormalizedRect(x=0.2, y=0.1, width=0.5, height=0.06)
        ),
    )
    _boxed(ctx, src, BOX)
    with ctx.db.transaction() as tx:
        expand_subtitle_cover(tx, src.id, None, detected)
    kept = get_render_spec(ctx.db.connection(), src.id).value
    assert kept.subtitle_box.model_dump() == BOX and kept.subtitle_box_user_set is True
    # Without the user's box the detected main caption region becomes the box, as before.
    _store(ctx, src, RenderSpecValue())
    with ctx.db.transaction() as tx:
        expand_subtitle_cover(tx, src.id, None, detected)
    placed = get_render_spec(ctx.db.connection(), src.id).value
    assert placed.subtitle_box is not None and placed.subtitle_box.model_dump() != BOX
    assert placed.subtitle_box_user_set is False


def test_voice_restart_is_refused_when_the_subtitle_box_moved_after_extraction(
    run_context, source_with_active_set
):
    from frameflow.errors import DependenciesStale
    from frameflow.services.source_start import _require_translation

    ctx, _ = run_context
    src, _ = source_with_active_set
    conn = ctx.db.connection()
    _ocr_extraction(ctx, src, BOX)
    _boxed(ctx, src, MOVED)
    with pytest.raises(DependenciesStale, match="Vùng phụ đề đã đổi"):
        _require_translation(conn, get_source_video(conn, src.id))
    _boxed(ctx, src, BOX)  # the box matches the extraction again: that check no longer fires
    try:
        _require_translation(conn, get_source_video(conn, src.id))
    except DependenciesStale as exc:
        assert "Vùng phụ đề" not in str(exc)
