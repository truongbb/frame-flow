import json

"""AI setup tools: extraction, separation, voice library and layout."""

import wave
from pathlib import Path

import pytest
from frameflow.ai import runs, setup_tools, tools
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import update_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.voices import insert_voice
from frameflow.domain.enums import MusicMode, ReviewStatus
from frameflow.domain.hashing import sha256_file
from frameflow.domain.render import (
    RenderSpec,
    RenderSpecValue,
    followed_captions,
    normalize_subtitle_box_masks,
)
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.domain.voice import Voice
from frameflow.media.extraction.cover import (
    apply_cover_scope,
    expand_subtitle_cover,
    main_region_keyframes,
    stored_keyframes,
)
from frameflow.media.voice_reference import reference_duration_ms

pytest_plugins = ("tests.engine.ai.test_runs",)

BASE = {
    "get_source_context",
    "get_frames",
    "get_audio_excerpt",
    "apply_segment_changes",
    "save_speech_plan",
    "synthesize_utterances",
    "analyze_audio",
    "record_review",
    "review_audio_candidates",
    "get_quality_report",
    "update_render_spec",
    "patch_render_spec",
    "update_speech_utterances",
    "render_preview",
    "inspect_preview",
    "request_review",
    "finish_run",
}
NEW = {
    "run_extraction",
    "run_separation",
    "list_voice_references",
    "select_voice_reference",
    "set_subtitle_layout",
    "set_caption_regions",
}
EMPTY_LIBRARY = [{"type": "voice_library_empty", "detail": "Add a 3–15 s voice to the voice library"}]


def _names():
    return {d["name"] for d in tools.tool_definitions()}


def test_tool_set(run_context, source_with_active_set):
    assert _names() == BASE | NEW
    assert "render_final" not in _names()  # the user exports the final video
    ctx, create = run_context
    create(source_with_active_set[0])
    run = runs.claim(ctx.db)
    for name in ("render_final", "set_workflow_mode"):
        result = tools.dispatch_tool(ctx, dict(run, command_id="c"), name, {})
        assert result["issues"][0]["type"] == "unknown_tool", name


def _wav(path: Path, seconds: float, rate: int = 24000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


@pytest.fixture
def voice_library(app_db, app_data_dir):
    def add(seconds, *, name="Voice", transcript="xin chào"):
        voice_id = new_id()
        rel = f"voices/{voice_id}.wav"
        path = _wav(Path(app_data_dir) / rel, seconds)
        with app_db.transaction() as tx:
            insert_voice(
                tx,
                Voice(
                    id=voice_id,
                    name=name,
                    rel_path=rel,
                    sha256=sha256_file(path),
                    size_bytes=path.stat().st_size,
                    transcript=transcript,
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )
        return voice_id

    return add


def _stored_revision(ctx, run):
    return (
        ctx.db.connection()
        .execute("SELECT expected_editor_revision FROM ai_runs WHERE id=?", (run["id"],))
        .fetchone()[0]
    )


def _auto_run(ctx, create, source, command_id="cmd-1"):
    create(source)
    run = runs.claim(ctx.db)
    return dict(run, command_id=command_id)


def test_reference_duration_reads_wav_header(tmp_path):
    assert reference_duration_ms(_wav(tmp_path / "a.wav", 4.5)) == 4500


def test_list_voice_references_filters_by_duration(
    run_context, source_with_active_set, voice_library
):
    ctx, create = run_context
    ok = voice_library(5, name="Warm", transcript="một hai ba")
    edge = voice_library(15.02, name="Edge", transcript="mười lăm giây")
    voice_library(16)
    voice_library(2)
    run = _auto_run(ctx, create, source_with_active_set[0])
    result = tools.dispatch_tool(ctx, run, "list_voice_references", {})
    # The library lists by name.
    assert result == {
        "status": "ok",
        "references": [
            {
                "asset_id": edge,
                "name": "Edge",
                "duration_ms": 15020,
                "transcript": "mười lăm giây",
            },
            {
                "asset_id": ok,
                "name": "Warm",
                "duration_ms": 5000,
                "transcript": "một hai ba",
            },
        ],
    }


def test_list_voice_references_skips_a_file_outside_the_voice_library(
    run_context, source_with_active_set, voice_library, app_db, app_data_dir
):
    """Selecting it would be refused, so it is not offered."""
    ctx, create = run_context
    ok = voice_library(5, name="Warm")
    outside = voice_library(5, name="Outside")
    _wav(Path(app_data_dir) / "logs" / "s.wav", 5)
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE voices SET rel_path='logs/s.wav' WHERE id=?", (outside,))
    run = _auto_run(ctx, create, source_with_active_set[0])
    result = tools.dispatch_tool(ctx, run, "list_voice_references", {})
    assert [v["asset_id"] for v in result["references"]] == [ok]


def test_empty_library_pauses_with_single_issue(run_context, source_with_active_set, voice_library):
    ctx, create = run_context
    run = _auto_run(ctx, create, source_with_active_set[0])
    listed = tools.dispatch_tool(ctx, run, "list_voice_references", {})
    assert listed == {"status": "waiting_review", "issues": EMPTY_LIBRARY}
    too_long = voice_library(16)
    selected = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": too_long})
    assert selected["status"] == "waiting_review" and selected["issues"] == EMPTY_LIBRARY


def test_select_voice_reference_sets_run_engine_and_bumps_revision(
    run_context, source_with_active_set, voice_library, project
):
    ctx, create = run_context
    asset_id = voice_library(5, transcript="một hai ba")
    source = source_with_active_set[0]
    run = _auto_run(ctx, create, source)
    result = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": asset_id})
    assert result["status"] == "ok"
    now = get_source_video(ctx.db.connection(), source.id)
    assert now.editor_revision == source.editor_revision + 1
    assert result["applied_revision"] == now.editor_revision
    assert run["expected_editor_revision"] == now.editor_revision
    assert _stored_revision(ctx, run) == now.editor_revision
    voice = now.localization_settings.voice
    assert voice.provider == "vizip" and voice.reference_asset_id is None
    assert voice.reference_text == "một hai ba"
    row = (
        ctx.db.connection()
        .execute(
            "SELECT path, sha256, kind FROM artifacts WHERE id=?", (voice.reference_artifact_id,)
        )
        .fetchone()
    )
    assert row["kind"] == "voice_reference" and row["sha256"] == voice.reference_sha256
    assert (Path(project.root_path) / row["path"]).is_file()
    # The run's expected revision is current, so later content tools keep working.
    assert tools.dispatch_tool(ctx, run, "get_source_context", {})["status"] == "ok"
    unknown = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": new_id()})
    assert unknown["status"] == "error"


def test_ai_auto_accepts_uploaded_source_reference_without_a_library(
    run_context, source_with_active_set, project
):
    from frameflow.ai.media_bridge import _ai_auto_voice_refusal
    from frameflow.domain.voice_engine import VoiceEngine
    from frameflow.media.localization.voice_engine import effective_localization_settings
    from frameflow.services.setup import set_source_voice_reference

    ctx, _ = run_context
    source, _ = source_with_active_set
    rel = "assets/uploaded-reference.wav"
    path = _wav(Path(project.root_path) / rel, 5)
    set_source_voice_reference(
        ctx.db,
        project_id=project.id,
        source_id=source.id,
        expected_editor_revision=source.editor_revision,
        reference=(new_id(), rel, sha256_file(path), "Giọng tôi đã chọn", path.stat().st_size),
    )
    source = get_source_video(ctx.db.connection(), source.id)
    settings = effective_localization_settings(
        ctx.db.connection(), source, engine=VoiceEngine.vieneu
    )
    assert _ai_auto_voice_refusal(ctx, source, settings=settings, engine=VoiceEngine.vieneu) is None


def test_ai_auto_does_not_replace_a_saved_reference(
    run_context, source_with_active_set, voice_library
):
    ctx, create = run_context
    chosen = voice_library(5, transcript="giọng đã chọn")
    other = voice_library(6, transcript="giọng khác")
    source, _ = source_with_active_set
    run = _auto_run(ctx, create, source)
    first = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": chosen})
    assert first["status"] == "ok"
    voice = get_source_video(ctx.db.connection(), source.id).localization_settings.voice
    result = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": other})
    assert result["status"] == "error"
    assert "Setup" in result["issues"][0]["detail"]
    assert get_source_video(ctx.db.connection(), source.id).localization_settings.voice == voice


def test_layout_tool_updates_render_spec(run_context, source_with_active_set):
    ctx, create = run_context
    source = source_with_active_set[0]
    with ctx.db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=1,
                value=RenderSpecValue(),
                updated_at=tx.now_iso,
            ),
        )
    create(source)
    run = dict(runs.claim(ctx.db), command_id="layout")
    box = {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15}
    cover = {"x": 0.1, "y": 0.05, "width": 0.8, "height": 0.1}
    result = tools.dispatch_tool(
        ctx,
        run,
        "set_subtitle_layout",
        {
            "subtitle_box": box,
            "masks": [{"rect": cover, "mode": "blur", "blur_radius": 12}],
            "style": {"font_size_px": 40, "alignment": 2},
            "reason": "Original subtitles sit at the top; place output at the bottom",
        },
    )
    assert result["status"] == "ok"
    row = get_render_spec(ctx.db.connection(), source.id)
    # Layout changes keep the editor revision (raw TTS stays valid); the spec row follows it.
    now = get_source_video(ctx.db.connection(), source.id)
    assert now.editor_revision == source.editor_revision == row.revision
    assert result["render_spec_revision"] == row.revision
    spec = row.value
    assert spec.subtitle_box.model_dump() == box
    assert spec.subtitle_style.font_size_px == 40
    assert spec.subtitle_style.font_family == "Noto Sans"  # merged, not replaced
    rects = {m.id: m.rect.model_dump() for m in spec.masks}
    assert rects[spec.subtitle_box_mask_id] == box
    assert cover in rects.values() and len(rects) == 2


def test_layout_tool_keeps_user_logo_masks(run_context, source_with_active_set):
    """C1: set_subtitle_layout never deletes user/preset masks; it only replaces the linked one."""
    ctx, create = run_context
    source = source_with_active_set[0]
    old_box = {"x": 0.1, "y": 0.7, "width": 0.8, "height": 0.1}
    logo = {"x": 0.85, "y": 0.02, "width": 0.12, "height": 0.08}
    linked_id, logo_id = new_id(), new_id()
    value = RenderSpecValue.model_validate(
        {
            "subtitle_box": old_box,
            "subtitle_box_mask_id": linked_id,
            "masks": [
                {"id": linked_id, "rect": old_box, "mode": "blur", "blur_radius": 20},
                {"id": logo_id, "rect": logo, "mode": "solid", "fill_rgba": "#000000FF"},
            ],
        }
    )
    with ctx.db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=1,
                value=value,
                updated_at=tx.now_iso,
            ),
        )
    create(source)
    run = dict(runs.claim(ctx.db), command_id="layout")
    box = {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15}
    cover = {"x": 0.1, "y": 0.05, "width": 0.8, "height": 0.1}
    args = {
        "subtitle_box": box,
        "masks": [{"rect": cover, "mode": "blur", "blur_radius": 12}],
        "style": {},
        "reason": "Cover the original subtitles",
    }
    assert tools.dispatch_tool(ctx, run, "set_subtitle_layout", args)["status"] == "ok"
    # A repeated call adds no duplicate cover.
    run = dict(run, command_id="layout-2")
    assert tools.dispatch_tool(ctx, run, "set_subtitle_layout", args)["status"] == "ok"
    spec = get_render_spec(ctx.db.connection(), source.id).value
    by_id = {m.id: m for m in spec.masks}
    assert by_id[logo_id].rect.model_dump() == logo and by_id[logo_id].mode == "solid"
    assert spec.subtitle_box_mask_id == linked_id
    assert by_id[linked_id].rect.model_dump() == box  # the linked mask follows the box
    assert [m.rect.model_dump() for m in spec.masks].count(cover) == 1
    assert len(spec.masks) == 3


def _edit(app_db, source, seg):
    with app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            source.id,
            expected_editor_revision=source.editor_revision,
            expected_active_extraction_id=source.active_extraction_id,
        )
        update_segment(
            tx,
            seg.model_copy(
                update={
                    "source_text": "改过的",
                    "review_status": ReviewStatus.edited,
                    "user_edited_at": tx.now_iso,
                    "content_hash": segment_content_hash("改过的", None, 0, 1000, True),
                }
            ),
        )
    return get_source_video(app_db.connection(), source.id)


@pytest.fixture
def downloaded_active(
    app_db, project, source_with_active_set, ffmpeg_tools, make_artifact, tmp_path
):
    from extraction_fixtures import register_source_file
    from media_fixtures import make_clip

    src, seg = source_with_active_set
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=3.0)
    return register_source_file(app_db, project, src, clip, make_artifact=make_artifact), seg


def _finish_extract(ctx, job_id, extract_setup, app_data_dir):
    from extraction_fixtures import apply_outcome_as_worker, make_handler_ctx
    from frameflow.media.extraction.backends import AsrCue

    job = get_job(ctx.db.connection(), job_id)
    jctx = make_handler_ctx(ctx.db, job, app_data_dir=app_data_dir)
    outcome = extract_setup.handler(cues=[AsrCue(0, 900, "新的", 0.9)])(jctx)
    apply_outcome_as_worker(ctx.db, job_id, outcome)


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("user_edited", [False, True])
def test_run_extraction_activates_only_without_user_edits(
    run_context, downloaded_active, extract_setup, app_data_dir, project, user_edited
):
    ctx, create = run_context
    ctx.model_registry = extract_setup.registry
    source, seg = downloaded_active
    if user_edited:
        source = _edit(ctx.db, source, seg)
    old_active = source.active_extraction_id
    run = _auto_run(ctx, create, source)
    first = tools.dispatch_tool(ctx, run, "run_extraction", {"mode": "asr"})
    assert first["status"] == "waiting_job"
    assert tools.dispatch_tool(ctx, run, "run_extraction", {"mode": "asr"}) == first
    job = get_job(ctx.db.connection(), first["job_id"])
    assert job.kind == "extract" and job.source_video_id == source.id
    _finish_extract(ctx, first["job_id"], extract_setup, app_data_dir)
    result = tools.dispatch_tool(ctx, run, "run_extraction", {"mode": "asr"})
    now = get_source_video(ctx.db.connection(), source.id)
    if user_edited:
        assert result["status"] == "waiting_review"
        assert [i["type"] for i in result["issues"]] == ["extraction_needs_approval"]
        assert now.active_extraction_id == old_active
        assert now.editor_revision == source.editor_revision
    else:
        assert result["status"] == "ok"
        assert result["extraction_id"] == now.active_extraction_id != old_active
        assert result["cue_count"] == 1
        assert now.editor_revision == source.editor_revision + 1
        assert run["expected_editor_revision"] == now.editor_revision
        assert _stored_revision(ctx, run) == now.editor_revision
        assert tools.dispatch_tool(ctx, run, "get_source_context", {})["status"] == "ok"


@pytest.mark.requires_ffmpeg
def test_run_separation_queues_one_job(run_context, downloaded_source):
    ctx, create = run_context
    run = _auto_run(ctx, create, downloaded_source)
    first = tools.dispatch_tool(ctx, run, "run_separation", {})
    assert first["status"] == "waiting_job"
    assert tools.dispatch_tool(ctx, run, "run_separation", {}) == first
    job = get_job(ctx.db.connection(), first["job_id"])
    assert job.kind == "separate" and job.source_video_id == downloaded_source.id


def _finish_separation(ctx, job_id, source_id):
    import json as _json

    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.jobs.service import start_attempt, transition_job

    with ctx.db.transaction() as tx:
        start_attempt(tx, job_id)
        transition_job(tx, job_id, JobState.completed, attempt_state=JobAttemptState.completed)
        tx.conn.execute(
            "UPDATE source_videos SET separation_artifact_ids_json=? WHERE id=?",
            (
                _json.dumps({"vocals_artifact_id": new_id(), "background_artifact_id": new_id()}),
                source_id,
            ),
        )


def _apply_preset_audio(ctx, make_preset, source, **audio):
    spec = RenderSpecValue()
    value = spec.model_copy(update={"audio": spec.audio.model_copy(update=audio)})
    preset = make_preset()
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE source_videos SET preset_id=?, preset_revision=? WHERE id=?",
            (preset.id, preset.revision, source.id),
        )
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(), source_video_id=source.id, revision=source.editor_revision,
                value=value, updated_at=tx.now_iso,
            ),
        )


def test_ai_keeps_the_original_sound_a_preset_chose(run_context, downloaded_source, make_preset):
    """The AI switched the mix to background_only: the original voice was gone and the user's
    "original volume" slider had nothing left to change."""
    ctx, create = run_context
    _apply_preset_audio(ctx, make_preset, downloaded_source, original_volume=0.7)
    run = _auto_run(ctx, create, downloaded_source)
    owned = tools.source_context(ctx, run)["user_owned"]
    assert owned["audio_mix"] is True
    result = tools.dispatch_tool(ctx, run, "run_separation", {"music_mode": "background_only"})
    assert (result["status"], result["skipped"], result["music_mode"]) == ("ok", True, "original")
    conn = ctx.db.connection()
    assert not [j for j in list_jobs(conn, source_video_id=downloaded_source.id) if j.kind == "separate"]
    audio = get_render_spec(conn, downloaded_source.id).value.audio
    assert (audio.music_mode, audio.original_volume) == ("original", 0.7)


def test_ai_keeps_the_background_mode_a_preset_chose(run_context, downloaded_source, make_preset):
    ctx, create = run_context
    _apply_preset_audio(
        ctx, make_preset, downloaded_source, music_mode=MusicMode.background_plus_vocals,
        vocals_volume=0.7,
    )
    run = _auto_run(ctx, create, downloaded_source)
    first = tools.dispatch_tool(ctx, run, "run_separation", {"music_mode": "background_only"})
    assert first["status"] == "waiting_job"
    _finish_separation(ctx, first["job_id"], downloaded_source.id)
    done = tools.dispatch_tool(ctx, run, "run_separation", {"music_mode": "background_only"})
    assert done["music_mode"] == "background_plus_vocals"
    audio = get_render_spec(ctx.db.connection(), downloaded_source.id).value.audio
    assert (audio.music_mode, audio.vocals_volume) == ("background_plus_vocals", 0.7)


@pytest.mark.parametrize(
    ("audio", "owned"),
    [({}, False), ({"original_volume": 0.5}, True), ({"music_mode": MusicMode.background_plus_vocals}, True)],
)
def test_a_changed_mix_is_the_users_without_a_preset(downloaded_source, audio, owned):
    spec = RenderSpecValue()
    spec = spec.model_copy(update={"audio": spec.audio.model_copy(update=audio)})
    assert setup_tools.audio_mix_is_users(downloaded_source, spec) is owned
    assert setup_tools.audio_mix_is_users(downloaded_source, None) is False


@pytest.mark.requires_ffmpeg
def test_ai_auto_separation_sets_music_mode_for_the_mix(run_context, downloaded_source):
    """I4: a ready separation is used by the mix (audio.music_mode)."""
    ctx, create = run_context
    run = _auto_run(ctx, create, downloaded_source)
    first = tools.dispatch_tool(
        ctx, run, "run_separation", {"music_mode": "background_plus_vocals"}
    )
    assert first["status"] == "waiting_job"
    assert get_render_spec(ctx.db.connection(), downloaded_source.id) is None  # not yet ready
    _finish_separation(ctx, first["job_id"], downloaded_source.id)
    done = tools.dispatch_tool(ctx, run, "run_separation", {"music_mode": "background_plus_vocals"})
    assert done["status"] == "ok" and done["music_mode"] == "background_plus_vocals"
    spec = get_render_spec(ctx.db.connection(), downloaded_source.id).value
    assert spec.audio.music_mode == "background_plus_vocals"
    assert spec.audio.vocals_volume == RenderSpecValue().audio.vocals_volume  # rest kept
    # A mix that is already chosen stays: the user may have picked it.
    run2 = dict(run, command_id="cmd-2")
    again = tools.dispatch_tool(ctx, run2, "run_separation", {})
    assert again["status"] == "waiting_job"
    _finish_separation(ctx, again["job_id"], downloaded_source.id)
    assert tools.dispatch_tool(ctx, run2, "run_separation", {})["music_mode"] == "background_plus_vocals"
    spec = get_render_spec(ctx.db.connection(), downloaded_source.id).value
    assert spec.audio.music_mode == "background_plus_vocals"


@pytest.mark.requires_ffmpeg
def test_coordinator_resumes_extraction_and_adopts_its_revision(
    run_context, downloaded_active, extract_setup, app_data_dir, project
):
    from frameflow.ai.contracts import AITurn

    from tests.engine.ai.test_runs import _coordinator, _drain

    ctx, create = run_context
    ctx.model_registry = extract_setup.registry
    source, _ = downloaded_active
    view = create(source)
    turns = []

    def generate(_ctx, _conn, messages, _tools, expected_revision, **_options):
        turns.append(messages[-1])
        if len(turns) == 1:
            call = {"id": "x1", "name": "run_extraction", "arguments": {"mode": "asr"}}
            return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    coordinator = _coordinator(ctx, generate, dispatch=tools.dispatch_tool)
    _drain(coordinator)
    state, job_id = (
        ctx.db.connection()
        .execute("SELECT state, job_id FROM ai_runs WHERE id=?", (view.id,))
        .fetchone()
    )
    assert state == "waiting_job" and job_id
    _finish_extract(ctx, job_id, extract_setup, app_data_dir)
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    now = get_source_video(ctx.db.connection(), source.id)
    assert final.state == "completed", (final.step, final.error_detail)
    assert _stored_revision(ctx, {"id": view.id}) == now.editor_revision
    assert '"cue_count": 1' in turns[-1]["content"]


def test_layout_tool_creates_render_spec_for_fresh_source(run_context, source_with_active_set):
    ctx, create = run_context
    source = source_with_active_set[0]
    assert get_render_spec(ctx.db.connection(), source.id) is None
    run = _auto_run(ctx, create, source, "layout-new")
    box = {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15}
    result = tools.dispatch_tool(
        ctx,
        run,
        "set_subtitle_layout",
        {"subtitle_box": box, "masks": [], "style": {"font_size_px": 36}, "reason": "Fresh"},
    )
    assert result["status"] == "ok"
    row = get_render_spec(ctx.db.connection(), source.id)
    now = get_source_video(ctx.db.connection(), source.id)
    assert row.revision == now.editor_revision == source.editor_revision
    assert row.value.subtitle_box.model_dump() == box
    assert row.value.subtitle_style.font_size_px == 36
    assert [m.id for m in row.value.masks] == [row.value.subtitle_box_mask_id]
    # A box sent as a bare list is refused with the field and the reason, so the next try can fix it.
    listed = row.value.model_dump(mode="json")
    listed["masks"][0]["rect"] = [0.05, 0.54, 0.9, 0.27]
    wrong = tools.dispatch_tool(
        ctx,
        dict(run, command_id="layout-list"),
        "update_render_spec",
        {"render_spec": listed, "reason": "Cover the captions"},
    )
    assert wrong["status"] == "error"
    assert "masks.0.rect: " in wrong["issues"][0]["detail"]
    # update_render_spec keeps requiring an existing setup.
    with ctx.db.transaction() as tx:
        tx.conn.execute("DELETE FROM render_specs WHERE source_video_id=?", (source.id,))
    refused = tools.dispatch_tool(
        ctx,
        dict(run, command_id="layout-2"),
        "update_render_spec",
        {"render_spec": row.value.model_dump(mode="json"), "reason": "x"},
    )
    assert refused["status"] == "error"


def test_ai_list_voice_references_reads_library(
    run_context, source_with_active_set, voice_library, make_preset
):
    """Every usable voice in the library is listed, whether or not a preset uses it."""
    ctx, create = run_context
    unused = voice_library(5, name="Nobody uses me", transcript="không preset nào dùng")
    make_preset(name="Some preset")
    run = _auto_run(ctx, create, source_with_active_set[0])
    result = tools.dispatch_tool(ctx, run, "list_voice_references", {})
    assert result["references"] == [
        {
            "asset_id": unused,
            "name": "Nobody uses me",
            "duration_ms": 5000,
            "transcript": "không preset nào dùng",
        }
    ]
    assert "preset_name" not in result["references"][0]


def test_ai_select_voice_reference_copies_from_library(
    run_context, source_with_active_set, voice_library, project
):
    ctx, create = run_context
    voice_id = voice_library(6, name="Library only", transcript="lời thoại trong kho")
    source = source_with_active_set[0]
    run = _auto_run(ctx, create, source)
    result = tools.dispatch_tool(ctx, run, "select_voice_reference", {"asset_id": voice_id})
    assert result["status"] == "ok" and result["asset_id"] == voice_id
    voice = get_source_video(ctx.db.connection(), source.id).localization_settings.voice
    assert voice.reference_text == "lời thoại trong kho" and voice.reference_asset_id is None
    row = (
        ctx.db.connection()
        .execute("SELECT path, sha256 FROM artifacts WHERE id=?", (voice.reference_artifact_id,))
        .fetchone()
    )
    copy = Path(project.root_path) / row["path"]
    assert copy.is_file() and sha256_file(copy) == row["sha256"] == voice.reference_sha256


def _spec_with_tracked_cover(ctx, source, *, logo=None):
    linked_id = new_id()
    masks = [
        {
            "id": linked_id,
            "rect": {"x": 0.05, "y": 0.4, "width": 0.9, "height": 0.5},
            "mode": "blur",
            "blur_radius": 20,
            "keyframes": [
                {
                    "start_ms": 0,
                    "end_ms": 1000,
                    "rect": {"x": 0.3, "y": 0.5, "width": 0.4, "height": 0.04},
                },
                {
                    "start_ms": 1000,
                    "end_ms": 2000,
                    "rect": {"x": 0.2, "y": 0.8, "width": 0.6, "height": 0.05},
                },
            ],
        }
    ]
    if logo:
        masks.append({"id": new_id(), "rect": logo, "mode": "solid", "fill_rgba": "#000000FF"})
    value = RenderSpecValue.model_validate(
        {
            "subtitle_box": {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15},
            "subtitle_box_mask_id": linked_id,
            "masks": masks,
        }
    )
    with ctx.db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=1,
                value=value,
                updated_at=tx.now_iso,
            ),
        )
    return linked_id


def test_ai_masks_replace_the_previous_ai_masks_instead_of_piling_up(
    run_context, source_with_active_set
):
    """Each run used to add its own full-width bands on top of the last run's."""
    ctx, create = run_context
    source = source_with_active_set[0]
    logo = {"x": 0.85, "y": 0.02, "width": 0.12, "height": 0.08}
    linked_id = _spec_with_tracked_cover(ctx, source, logo=logo)
    create(source)
    run = dict(runs.claim(ctx.db), command_id="layout-1")
    first = {
        "rect": {"x": 0.02, "y": 0.02, "width": 0.1, "height": 0.05},
        "mode": "blur",
        "blur_radius": 8,
    }
    second = {
        "rect": {"x": 0.02, "y": 0.9, "width": 0.1, "height": 0.05},
        "mode": "blur",
        "blur_radius": 8,
    }
    args = {
        "subtitle_box": {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15},
        "style": {},
        "reason": "logo",
    }
    assert (
        tools.dispatch_tool(ctx, run, "set_subtitle_layout", {**args, "masks": [first]})["status"]
        == "ok"
    )
    run = dict(run, command_id="layout-2")
    assert (
        tools.dispatch_tool(ctx, run, "set_subtitle_layout", {**args, "masks": [second]})["status"]
        == "ok"
    )
    spec = get_render_spec(ctx.db.connection(), source.id).value
    ai = [m for m in spec.masks if m.origin == "ai"]
    assert [m.rect.model_dump() for m in ai] == [second["rect"]]
    assert any(m.rect.model_dump() == logo and m.origin is None for m in spec.masks)
    linked = next(m for m in spec.masks if m.id == linked_id)
    assert len(linked.keyframes) == 2  # the per-caption cover is untouched


def test_ai_cannot_band_over_tracked_captions(run_context, source_with_active_set):
    ctx, create = run_context
    source = source_with_active_set[0]
    _spec_with_tracked_cover(ctx, source)
    create(source)
    run = dict(runs.claim(ctx.db), command_id="layout-1")
    band = {
        "rect": {"x": 0.05, "y": 0.78, "width": 0.9, "height": 0.1},
        "mode": "blur",
        "blur_radius": 24,
    }
    result = tools.dispatch_tool(
        ctx,
        run,
        "set_subtitle_layout",
        {
            "subtitle_box": {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15},
            "masks": [band],
            "style": {},
            "reason": "cover",
        },
    )
    assert result["status"] == "error"
    assert "main caption region" in result["issues"][0]["detail"]


def test_layout_keeps_the_detected_caption_region_over_the_ai_box(
    run_context, source_with_active_set, app_db
):
    """The region comes from where captions were detected, not from a box the AI picks."""
    ctx, create = run_context
    source = source_with_active_set[0]
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE extractions SET confidence_summary_json=? WHERE id=?",
            (
                json.dumps(
                    {
                        "subtitle_keyframes": [
                            {
                                "start_ms": 0,
                                "end_ms": 900,
                                "rect": {"x": 0.3, "y": 0.71, "width": 0.4, "height": 0.04},
                            }
                        ]
                    }
                ),
                source.active_extraction_id,
            ),
        )
    create(source)
    run = dict(runs.claim(ctx.db), command_id="layout-1")
    ai_box = {"x": 0.05, "y": 0.68, "width": 0.9, "height": 0.18}
    result = tools.dispatch_tool(
        ctx,
        run,
        "set_subtitle_layout",
        {"subtitle_box": ai_box, "masks": [], "style": {}, "reason": "layout"},
    )
    assert result["status"] == "ok"
    spec = get_render_spec(ctx.db.connection(), source.id).value
    box = spec.subtitle_box.model_dump()
    assert box != ai_box and box["height"] == pytest.approx(0.08)
    assert box["y"] < 0.71 and box["y"] + box["height"] > 0.75


def test_the_ai_cannot_change_which_captions_are_hidden(run_context, source_with_active_set):
    """The user's rule: hide the most frequent position, leave captions elsewhere alone."""
    ctx, create = run_context
    source = source_with_active_set[0]

    def frame(start, y):
        rect = {"x": 0.3, "y": y, "width": 0.4, "height": 0.04}
        return {"start_ms": start, "end_ms": start + 900, "rect": rect}

    frames = [frame(0, 0.7), frame(1000, 0.7), frame(2000, 0.7), frame(3000, 0.3), frame(4000, 0.3)]
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE extractions SET confidence_summary_json=? WHERE id=?",
            (json.dumps({"subtitle_keyframes": frames}), source.active_extraction_id),
        )
        expand_subtitle_cover(tx, source.id, None, stored_keyframes({"subtitle_keyframes": frames}))
    saved = get_render_spec(ctx.db.connection(), source.id).value
    cover = next(m for m in saved.masks if m.id == saved.subtitle_box_mask_id)
    assert [k.start_ms for k in cover.keyframes] == [0, 1000, 2000]
    run = _auto_run(ctx, create, source, "layout-1")
    count = 0

    def update(change):
        nonlocal count
        count += 1
        spec = saved.model_dump(mode="json")
        change(spec)
        return tools.dispatch_tool(
            ctx,
            dict(run, command_id=f"spec-{count}"),
            "update_render_spec",
            {"render_spec": spec, "reason": "Cover the captions"},
        )

    band = {"x": 0.05, "y": 0.27, "width": 0.9, "height": 0.1}
    mask = {"id": new_id(), "rect": band, "mode": "blur", "blur_radius": 20}
    for change in (
        lambda s: s["subtitle_box"].update(y=0.25, height=0.6),
        lambda s: s.update(subtitle_cover="follow"),
        lambda s: s["masks"].append(mask),
        # The export draws a mask at its keyframes, wherever its own rect is.
        lambda s: s["masks"].append(
            {**mask, "rect": {**band, "y": 0.0}, "keyframes": [{**f, "rect": band} for f in frames]}
        ),
    ):
        refused = update(change)
        assert refused["status"] == "error"
        assert "user's choice" in refused["issues"][0]["detail"]
    # Style and the cover's times: the style is applied, the times stay what was detected.
    applied = update(
        lambda s: (s["subtitle_style"].update(font_size_px=40), s["masks"][0].update(keyframes=[]))
    )
    assert applied["status"] == "ok"
    now = get_render_spec(ctx.db.connection(), source.id).value
    assert now.subtitle_style.font_size_px == 40
    assert (now.subtitle_box, now.masks) == (saved.subtitle_box, saved.masks)

    # The layout tool keeps a box the user moved as well.
    moved = {"x": 0.1, "y": 0.64, "width": 0.8, "height": 0.14}
    row = get_render_spec(ctx.db.connection(), source.id)
    value = normalize_subtitle_box_masks(
        now.model_copy(update={"subtitle_box": NormalizedRect(**moved)})
    )
    with ctx.db.transaction() as tx:
        upsert_render_spec(tx, row.model_copy(update={"value": value}))
    layout = {"subtitle_box": band, "masks": [], "style": {"font_size_px": 44}, "reason": "Bigger"}
    done = tools.dispatch_tool(ctx, dict(run, command_id="l"), "set_subtitle_layout", layout)
    assert done["status"] == "ok"
    kept = get_render_spec(ctx.db.connection(), source.id).value
    assert kept.subtitle_box == NormalizedRect(**moved)
    assert kept.subtitle_style.font_size_px == 44

    # The user's own choice "follow" keeps every caption's place; "main" drops them again.
    detected = stored_keyframes({"subtitle_keyframes": frames})
    everywhere = apply_cover_scope(saved.model_copy(update={"subtitle_cover": "follow"}), detected)
    assert everywhere.masks[0].keyframes == saved.masks[0].keyframes
    assert followed_captions(everywhere) == list(detected)
    assert apply_cover_scope(everywhere, detected) == everywhere
    # A caption a little off the main position but still in the box times the box too.
    near = [*frames, frame(5000, 0.72)]
    _, timed = main_region_keyframes(stored_keyframes({"subtitle_keyframes": near}))
    assert [k.start_ms for k in timed] == [0, 1000, 2000, 5000]
    back = apply_cover_scope(everywhere.model_copy(update={"subtitle_cover": "main"}), detected)
    assert back == saved
