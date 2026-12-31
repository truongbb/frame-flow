"""Character name cards: classified by the AI, translated, styled apart and never voiced."""

import json
from types import SimpleNamespace

import pytest
from frameflow.ai import content, runs, tools
from frameflow.ai.caption_regions import set_caption_regions
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.extractions import get_extraction, update_extraction_result
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import insert_segments, list_active_segments
from frameflow.domain.render import (
    NAME_CAPTION_COLOR,
    RenderSpec,
    RenderSpecValue,
    SubtitleRegion,
    SubtitleStyle,
    name_caption_style,
)
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import ValidationFailed
from frameflow.media.render.geometry import resolve_render_geometry
from frameflow.media.render.subtitles import place_subtitles

pytest_plugins = ("tests.engine.ai.test_runs",)

NAME_A = {"x": 0.1, "y": 0.3, "width": 0.06, "height": 0.25}
BRAND = {"x": 0.12, "y": 0.62, "width": 0.2, "height": 0.05}
NAME_B = {"x": 0.7, "y": 0.3, "width": 0.06, "height": 0.25}


def _cue(start, end, text, rect):
    return {"start_ms": start, "end_ms": end, "text": text, "confidence": 0.9, "flags": [], "rect": rect, "glyph_height": 0.05}


# One OCR track that read two name cards and a drink brand (as in a real short drama).
TRACK = {
    "id": "track_12",
    "rect": {"x": 0.1, "y": 0.3, "width": 0.66, "height": 0.37},
    "cues": [
        _cue(0, 1000, "王志欣 八岁", NAME_A),
        _cue(1000, 2000, "鲜橙多", BRAND),
        _cue(2000, 3000, "德德 八岁", NAME_B),
    ],
    "classification": "unknown",
}


# Three name cards shown one after another in the same place.
SAME_PLACE = {
    "id": "track_5",
    "rect": NAME_A,
    "cues": [_cue(0, 1000, "王志欣", NAME_A), _cue(1000, 2000, "德德", NAME_A), _cue(2000, 3000, "奶奶", NAME_A)],
    "classification": "unknown",
}


def _refresh(ctx, run):
    """The run as the next AI turn sees it, with its frame evidence still current."""
    revision = ctx.db.connection().execute(
        "SELECT expected_editor_revision FROM ai_runs WHERE id=?", (run["id"],)).fetchone()[0]
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_evidence SET editor_revision=?", (revision,))
    return dict(run, expected_editor_revision=revision)


def _add_segment(ctx, src, start, end, region_id, *, voice=True, locked=False, text="王志欣 八岁", translated="Tên do người dùng sửa"):
    with ctx.db.transaction() as tx:
        seg = Segment(
            id=new_id(), extraction_id=src.active_extraction_id, source_video_id=src.id, ordinal=50 + start // 1000,
            start_ms=start, end_ms=end, source_text=text, translated_text=translated,
            content_hash=segment_content_hash(text, translated, start, end, voice), voice_enabled=voice,
            region_id=region_id, updated_at=tx.now_iso, user_edited_at=tx.now_iso if locked else None,
        )
        insert_segments(tx, [seg])
    return seg


def _active(ctx, src):
    return {s.id: s for s in list_active_segments(ctx.db.connection(), src.active_extraction_id)}


@pytest.fixture
def name_run(run_context, source_with_active_set, make_artifact):
    ctx, create = run_context
    src, _ = source_with_active_set
    with ctx.db.transaction() as tx:
        ext = get_extraction(tx.conn, src.active_extraction_id)
        update_extraction_result(
            tx, ext.id, status=ext.status, result_artifact_id=ext.result_artifact_id,
            error_code=ext.error_code, confidence_summary={"caption_tracks": [TRACK, SAME_PLACE]},
            warnings=ext.warnings, model_name=ext.model_name, model_version=ext.model_version,
        )
    create(src)
    run = runs.claim(ctx.db)
    frame = make_artifact(kind="snapshot", rel_path="ai/frame.jpg", content=b"jpg", source_video_id=src.id)
    evidence_id = new_id()
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_evidence VALUES(?,?,?,?,?,?,?,?,?)",
            (evidence_id, run["id"], run["expected_editor_revision"], 0, frame.id, "frame", src.id,
             json.dumps({"created_turn": run["turn_count"] - 1}), tx.now_iso),
        )
    return ctx, dict(run, command_id="regions"), src, evidence_id


def _name_entry(**extra):
    return {
        "track_id": "track_12",
        "kind": "name",
        "cues": [{"start_ms": 0, "end_ms": 1000}, {"start_ms": 2000, "end_ms": 3000}],
        "translations": [
            {"start_ms": 0, "end_ms": 1000, "text": "Vương Chí Hân, 8 tuổi"},
            {"start_ms": 2000, "end_ms": 3000, "text": "Đức Đức, 8 tuổi"},
        ],
        **extra,
    }


def test_name_cards_are_translated_styled_and_never_voiced(name_run):
    ctx, run, src, evidence = name_run
    result = set_caption_regions(ctx, run, regions=[_name_entry(voice=True)], evidence_ids=[evidence], reason="name cards")
    # Two cards in two places: one region each, so each translation sits over its own card.
    assert result["regions"] == {"track_12": ["track_12", "track_12~2"]}
    spec = get_render_spec(ctx.db.connection(), src.id).value
    regions = {r.id: r for r in spec.subtitle_regions}
    assert {r.kind for r in regions.values()} == {"label"}
    assert all(not r.voice for r in regions.values())
    assert regions["track_12"].rect.model_dump() == pytest.approx(NAME_A)
    style = regions["track_12"].style
    assert style is not None and style.primary_color == NAME_CAPTION_COLOR and style.font_weight == 700
    # Only the name cards are covered: the brand keeps its own picture.
    masks = {m.id: m for m in spec.masks}
    covered = [k for r in regions.values() for k in masks[r.mask_id].keyframes]
    assert sorted((k.start_ms, k.end_ms) for k in covered) == [(0, 1000), (2000, 3000)]
    names = [s for s in list_active_segments(ctx.db.connection(), src.active_extraction_id) if s.region_id]
    assert sorted((s.region_id, s.translated_text, s.voice_enabled) for s in names) == [
        ("track_12", "Vương Chí Hân, 8 tuổi", False),
        ("track_12~2", "Đức Đức, 8 tuổi", False),
    ]
    assert all(s.source_text != "鲜橙多" for s in names)


def test_name_cards_need_a_translation_and_known_cues(name_run):
    ctx, run, _, evidence = name_run
    with pytest.raises(ValidationFailed) as missing:
        set_caption_regions(ctx, run, regions=[_name_entry(translations=[])], evidence_ids=[evidence], reason="x")
    assert missing.value.details["untranslated_count"] == 2
    with pytest.raises(ValidationFailed, match="no cue"):
        set_caption_regions(ctx, run, regions=[_name_entry(cues=[{"start_ms": 5, "end_ms": 6}])], evidence_ids=[evidence], reason="x")
    with pytest.raises(ValidationFailed, match="dialogue, name or scene"):
        set_caption_regions(ctx, run, regions=[{"track_id": "track_12", "kind": "poster"}], evidence_ids=[evidence], reason="x")


def test_scene_reclassification_removes_every_name_region(name_run):
    ctx, run, src, evidence = name_run
    set_caption_regions(ctx, run, regions=[_name_entry()], evidence_ids=[evidence], reason="names")
    run = dict(run, expected_editor_revision=ctx.db.connection().execute(
        "SELECT expected_editor_revision FROM ai_runs WHERE id=?", (run["id"],)).fetchone()[0])
    tx_rev = run["expected_editor_revision"]
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_evidence SET editor_revision=?", (tx_rev,))
    set_caption_regions(ctx, run, regions=[{"track_id": "track_12", "kind": "scene"}], evidence_ids=[evidence], reason="signage")
    spec = get_render_spec(ctx.db.connection(), src.id).value
    assert spec.subtitle_regions == []
    assert not [s for s in list_active_segments(ctx.db.connection(), src.active_extraction_id) if s.region_id]


def test_legacy_label_kind_and_tool_schema():
    region = SubtitleRegion.model_validate({"id": "a", "kind": "label", "rect": NAME_A, "voice": True})
    assert region.voice is False
    definition = next(d for d in tools.tool_definitions() if d["name"] == "set_caption_regions")
    item = definition["parameters"]["properties"]["regions"]["items"]
    assert item["properties"]["kind"]["enum"] == ["dialogue", "name", "scene"]
    assert "cues" in item["properties"]


def test_speech_plan_leaves_name_cards_out(run_context, source_with_active_set):
    ctx, create = run_context
    src, cue = source_with_active_set
    with ctx.db.transaction() as tx:
        # A name cue whose own flag says voiced (e.g. edited by hand): the region still wins.
        name = Segment(
            id=new_id(), extraction_id=src.active_extraction_id, source_video_id=src.id, ordinal=1,
            start_ms=2000, end_ms=3000, source_text="王志欣", translated_text="Vương Chí Hân",
            content_hash=segment_content_hash("王志欣", "Vương Chí Hân", 2000, 3000, True),
            region_id="track_12", updated_at=tx.now_iso,
        )
        insert_segments(tx, [name])
        revision = cas_editor_revision(tx, src.id, expected_editor_revision=src.editor_revision, expected_active_extraction_id=src.active_extraction_id)
        upsert_render_spec(tx, RenderSpec(id=new_id(), source_video_id=src.id, revision=revision, updated_at=tx.now_iso, value=RenderSpecValue(
            subtitle_regions=[SubtitleRegion(id="track_12", kind="label", rect=NormalizedRect.model_validate(NAME_A))],
        )))
    src = src.model_copy(update={"editor_revision": revision})
    create(src)
    run = runs.claim(ctx.db)
    spoken = {"id": "u1", "segment_ids": [cue.id], "spoken_text": "Xin chào", "start_ms": 0, "end_ms": 1000, "voice_enabled": True}
    with pytest.raises(ValidationFailed, match="never voiced"):
        content.save_speech_plan(ctx, run, [spoken, {**spoken, "id": "u2", "segment_ids": [name.id], "start_ms": 2000, "end_ms": 3000}], "speech-1")
    # Coverage does not ask for the name cue.
    assert content.save_speech_plan(ctx, run, [spoken], "speech-2")["revision"] == 1


def test_render_draws_name_cards_in_their_own_style():
    vertical = NormalizedRect(x=0.475, y=0.3, width=0.05, height=0.3)
    spec = RenderSpecValue(
        subtitle_box=NormalizedRect(x=0.05, y=0.8, width=0.9, height=0.1),
        subtitle_regions=[SubtitleRegion(id="track_12", kind="label", rect=vertical, style=name_caption_style(SubtitleStyle()))],
    )
    cues = [
        SimpleNamespace(start_ms=0, end_ms=1000, translated_text="Con chào bà", region_id=None),
        SimpleNamespace(start_ms=0, end_ms=1000, translated_text="Vương Chí Hân, 8 tuổi", region_id="track_12"),
    ]
    ass = place_subtitles(cues, spec, resolve_render_geometry(1000, 1000, spec.transform))
    region_style = next(line for line in ass.splitlines() if line.startswith("Style: Region_0,"))
    assert "&H0000D4FF" in region_style  # #FFD400 as ASS BGR
    assert "Con chào bà" in ass and "Vương Chí Hân, 8 tuổi" in ass
    # The vertical card's Vietnamese is drawn horizontally, centred on the card.
    assert r"\pos(500," in ass


def test_a_user_edited_cue_confirmed_as_a_name_is_no_longer_voiced(name_run):
    ctx, run, src, evidence = name_run
    edited = _add_segment(ctx, src, 0, 1000, "track_12", voice=True, locked=True)
    entry = _name_entry(translations=[{"start_ms": 2000, "end_ms": 3000, "text": "Đức Đức, 8 tuổi"}])
    set_caption_regions(ctx, run, regions=[entry], evidence_ids=[evidence], reason="names")
    row = _active(ctx, src)[edited.id]
    assert (row.region_id, row.voice_enabled, row.source_text, row.translated_text) == (
        "track_12", False, edited.source_text, edited.translated_text)


def test_editor_cannot_turn_voice_on_for_a_name_cue(name_run):
    from frameflow.api.schemas.editor import PatchCommand
    from frameflow.services.editor.commands import apply_segment_commands
    from frameflow.services.editor.save import persist_segment_changes

    ctx, run, src, evidence = name_run
    set_caption_regions(ctx, run, regions=[_name_entry()], evidence_ids=[evidence], reason="names")
    name = next(s for s in _active(ctx, src).values() if s.region_id == "track_12")
    with ctx.db.transaction() as tx:
        active = list_active_segments(tx.conn, src.active_extraction_id)
        result = apply_segment_commands(
            active, [PatchCommand(op="patch", id=name.id, voice_enabled=True)],
            extraction_id=src.active_extraction_id, source_video_id=src.id, duration_ms=src.duration_ms, now_iso=tx.now_iso,
        )
        with pytest.raises(ValidationFailed) as refused:
            persist_segment_changes(tx, src, active, result)
    assert f"segments[{name.id}].voice_enabled" in refused.value.field_errors


def test_voicing_skips_name_cues_whatever_their_flag(name_run):
    from frameflow.db.repositories.render_specs import voice_view
    from frameflow.db.repositories.sources import get_source_video
    from frameflow.media.localization.voice_deps import check_voice_dependencies
    from frameflow.services.ai_voice import final_voice_ready

    ctx, run, src, evidence = name_run
    set_caption_regions(ctx, run, regions=[_name_entry()], evidence_ids=[evidence], reason="names")
    # A name cue left voice-enabled by older data.
    legacy = _add_segment(ctx, src, 3000, 4000, "track_12~2", voice=True, locked=True)
    conn = ctx.db.connection()
    view = {s.id: s for s in voice_view(conn, src.id, list(_active(ctx, src).values()))}
    assert view[legacy.id].voice_enabled is False
    report = check_voice_dependencies(conn, src.id)
    assert legacy.id not in report.missing_segment_ids
    main = next(s for s in _active(ctx, src).values() if s.region_id is None)
    from frameflow.db.repositories.segments import update_segment

    with ctx.db.transaction() as tx:
        update_segment(tx, main.model_copy(update={"voice_enabled": False, "content_hash": segment_content_hash(
            main.source_text, main.translated_text, main.start_ms, main.end_ms, False)}))
    # Nothing left to voice but the legacy name cue: the export does not wait for its voice.
    assert final_voice_ready(conn, get_source_video(conn, src.id)) is True


def test_reselecting_cues_keeps_time_order(name_run):
    from frameflow.domain.segment import validate_active_segments

    ctx, run, src, evidence = name_run
    texts = {0: "Vương Chí Hân", 1000: "Đức Đức", 2000: "Bà nội"}
    def entry(starts):
        return {"track_id": "track_5", "kind": "name", "cues": [{"start_ms": t, "end_ms": t + 1000} for t in starts],
                "translations": [{"start_ms": t, "end_ms": t + 1000, "text": texts[t]} for t in starts]}
    set_caption_regions(ctx, run, regions=[entry([0, 2000])], evidence_ids=[evidence], reason="names")
    set_caption_regions(ctx, _refresh(ctx, run), regions=[entry([0, 1000, 2000])], evidence_ids=[evidence], reason="all")
    rows = list_active_segments(ctx.db.connection(), src.active_extraction_id)
    validate_active_segments(rows, src.duration_ms)
    named = [s for s in rows if s.region_id == "track_5"]
    assert [s.start_ms for s in named] == [0, 1000, 2000]


def test_places_keep_their_regions_and_user_cues_keep_theirs(name_run):
    ctx, run, src, evidence = name_run
    set_caption_regions(ctx, run, regions=[_name_entry()], evidence_ids=[evidence], reason="names")
    spec = get_render_spec(ctx.db.connection(), src.id).value
    b_style = next(r for r in spec.subtitle_regions if r.id == "track_12~2").style
    a_cue = next(s for s in _active(ctx, src).values() if s.region_id == "track_12")
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE segments SET user_edited_at=? WHERE id=?", (tx.now_iso, a_cue.id))
    # Card B alone now: it keeps its own region rather than being renumbered onto A's.
    only_b = _name_entry(cues=[{"start_ms": 2000, "end_ms": 3000}])
    result = set_caption_regions(ctx, _refresh(ctx, run), regions=[only_b], evidence_ids=[evidence], reason="B")
    assert result["regions"] == {"track_12": ["track_12~2"]}
    spec = get_render_spec(ctx.db.connection(), src.id).value
    regions = {r.id: r for r in spec.subtitle_regions}
    assert regions["track_12~2"].style == b_style
    # A's user-edited cue is still shown, so its region stays.
    assert "track_12" in regions and _active(ctx, src)[a_cue.id].region_id == "track_12"
