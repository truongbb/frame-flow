"""Real database/media bridges; fake inference to avoid keys and model downloads."""

from contextlib import contextmanager

import pytest
from frameflow.ai import content, media_bridge, runs, tools
from frameflow.ai.quality import analyze_wav
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.segments import list_active_segments
from frameflow.domain.preset import FittingOptions
from frameflow.errors import AttemptFenceRejected, NotFound, ValidationFailed
from frameflow.jobs.recovery import recover_on_startup
from frameflow.jobs.service import cancel_job
from frameflow.media.localization import wav
from jobs_fakes import FakeJobContext
from localization.fakes import canonical_wav

pytest_plugins = ("tests.engine.ai.test_runs", "tests.engine.localization.conftest")


@pytest.fixture(autouse=True)
def _voice_reference_is_saved(request, monkeypatch):
    """The audio flows below assume the video has its reference voice; the gate has its own test."""
    if request.node.name != "test_synthesis_requires_a_library_voice":
        monkeypatch.setattr(media_bridge, "_ai_auto_voice_refusal", lambda *a, **k: None)


def _speech(cues, text):
    return [
        {
            "id": f"u-{i}",
            "segment_ids": [s.id],
            "spoken_text": t,
            "start_ms": s.start_ms,
            "end_ms": s.end_ms,
            "voice_enabled": True,
        }
        for i, (s, t) in enumerate(zip(cues, text, strict=True))
    ]


def _complete_media(ctx, run, result, finish_like_worker):
    jctx = FakeJobContext.start(ctx.db, result["job_id"], app_data_dir=ctx.settings.app_data_dir)
    payload = get_job_input(ctx.db.connection(), jctx.job.id)
    outcome = media_bridge.handle_ai_tts(ctx, jctx, payload)
    finish_like_worker(jctx.job.id, outcome)
    return outcome


def test_spoken_text_repair_keeps_subtitles_and_reuses_unchanged_raw_audio(
    run_context,
    localized_source,
    configured_providers,
    localization_runtime,
    fake_tts,
    finish_like_worker,
    monkeypatch,
):
    ctx, create = run_context
    source, cues = localized_source(
        [(0, 400, "长句"), (1000, 1400, "短句")],
        duration_ms=3000,
        fitting=FittingOptions(max_speed=1.0, allow_gap_borrow=False),
    )
    create(source)
    run = runs.claim(ctx.db)
    applied = content.apply_segment_changes(
        ctx,
        run,
        [
            {"op": "patch", "id": s.id, "translated_text": t}
            for s, t in zip(cues, ["Phụ đề đầy đủ", "Phụ đề hai"], strict=True)
        ],
        "Translate",
        [],
        "translate",
    )
    run["expected_editor_revision"] = applied["applied_revision"]
    speech = _speech(cues, ["một hai ba bốn năm", "ngắn"])
    content.save_speech_plan(ctx, run, speech, "plan-1")
    run["command_id"] = "synth-1"
    first = media_bridge.synthesize(ctx, run)
    assert first["status"] == "waiting_job"
    assert media_bridge.synthesize(ctx, run)["job_id"] == first["job_id"]
    # The app stops just after the first candidate is saved, before the second starts.
    job_ctx = FakeJobContext.start(ctx.db, first["job_id"], app_data_dir=ctx.settings.app_data_dir)
    payload = get_job_input(ctx.db.connection(), job_ctx.job.id)

    def after_candidate(_fraction, _message):
        raise RuntimeError("interrupted after the first candidate")

    with monkeypatch.context() as patch:
        patch.setattr(job_ctx, "progress", after_candidate)
        with pytest.raises(RuntimeError, match="interrupted after the first candidate"):
            media_bridge.handle_ai_tts(ctx, job_ctx, payload)

    saved = media_bridge.candidate_views(ctx, run)
    assert len(saved) == 1
    assert recover_on_startup(ctx.db).requeued_job_ids == [first["job_id"]]
    assert media_bridge.synthesize(ctx, run) == first
    _complete_media(ctx, run, first, finish_like_worker)
    result = media_bridge.synthesize(ctx, run)
    assert result["status"] == "ok"
    assert len(result["candidates"]) == 2
    assert result["candidates"][0] == saved[0]
    assert {r["status"] for r in result["candidates"]} == {"ready", "needs_repair"}
    assert len(fake_tts.calls) == 2
    assert fake_tts.calls[0].request.text == "một hai ba bốn năm"
    speech[0]["spoken_text"] = "gọn"
    content.save_speech_plan(ctx, run, speech, "plan-2")
    run["command_id"] = "synth-2"
    second = media_bridge.synthesize(ctx, run, [speech[0]["id"]])
    outcome = _complete_media(ctx, run, second, finish_like_worker)
    assert outcome.output_artifact_id
    assert len(fake_tts.calls) == 3  # unchanged utterance's raw audio reused
    assert all(c["status"] == "ready" for c in media_bridge.candidate_views(ctx, run))
    assert [
        s.translated_text
        for s in list_active_segments(ctx.db.connection(), source.active_extraction_id)
    ] == ["Phụ đề đầy đủ", "Phụ đề hai"]
    gate = tools.check_completion(ctx, run)
    assert gate["status"] == "incomplete"
    assert any(i["type"] == "audio_review_required" for i in gate["issues"])


def test_voice_track_fence_is_inside_final_write_transaction(
    run_context,
    localized_source,
    configured_providers,
    localization_runtime,
    fake_tts,
    monkeypatch,
):
    """A cancellation cannot land between the last fence and voice-track publication."""
    ctx, create = run_context
    source, cues = localized_source(
        [(0, 700, "短句")], duration_ms=2000, fitting=FittingOptions(max_speed=1.0)
    )
    create(source)
    run = runs.claim(ctx.db)
    applied = content.apply_segment_changes(
        ctx, run, [{"op": "patch", "id": cues[0].id, "translated_text": "short"}],
        "Translate", [], "translate",
    )
    run["expected_editor_revision"] = applied["applied_revision"]
    content.save_speech_plan(ctx, run, _speech(cues, ["short"]), "plan-1")
    run["command_id"] = "synth-fence"
    operation = media_bridge.synthesize(ctx, run)
    assert operation["status"] == "waiting_job"

    job_id = operation["job_id"]
    job_ctx = FakeJobContext.start(ctx.db, job_id, app_data_dir=ctx.settings.app_data_dir)
    payload = get_job_input(ctx.db.connection(), job_id)
    assembled = False
    original_assemble = wav.assemble_voice_track
    original_transaction = ctx.db.transaction

    def assemble(*args, **kwargs):
        nonlocal assembled
        original_assemble(*args, **kwargs)
        assembled = True

    @contextmanager
    def cancel_before_publish(*args, **kwargs):
        if assembled:
            with original_transaction() as tx:
                cancel_job(tx, job_id)
        with original_transaction(*args, **kwargs) as tx:
            yield tx

    monkeypatch.setattr(wav, "assemble_voice_track", assemble)
    monkeypatch.setattr(ctx.db, "transaction", cancel_before_publish)
    with pytest.raises(AttemptFenceRejected):
        media_bridge.handle_ai_tts(ctx, job_ctx, payload)

    assert assembled
    conn = ctx.db.connection()
    assert conn.execute(
        "SELECT artifact_id FROM ai_voice_tracks WHERE run_id=?", (run["id"],)
    ).fetchone() is None
    assert conn.execute(
        "SELECT 1 FROM artifacts WHERE producer_step='ai_voice_track' AND source_video_id=?",
        (source.id,),
    ).fetchone() is None


@pytest.mark.parametrize(
    ("texts", "spoken_together", "kept"),
    [
        (["Xin chào", "Xin chào "], True, True),  # one subtitle read twice, voiced once
        (["Xin chào", "Xin chào "], False, False),  # voiced twice: still heard twice
        (["Xin chào", "các bạn"], True, False),  # two subtitles: what is said changes
    ],
)
def test_merging_repeats_keeps_the_ai_voice(
    run_context,
    localized_source,
    configured_providers,
    localization_runtime,
    fake_tts,
    finish_like_worker,
    texts,
    spoken_together,
    kept,
):
    from frameflow.api.schemas.editor import EditorSaveRequest
    from frameflow.db.repositories.projects import get_project
    from frameflow.db.repositories.sources import get_source_video
    from frameflow.services.ai_voice import final_voice_ready
    from frameflow.services.editor.save import save_editor_draft
    from frameflow.services.editor.state import load_editor_state

    ctx, create = run_context
    source, cues = localized_source(
        [(0, 700, "日常"), (700, 1400, "目常"), (2000, 2400, "二")], duration_ms=3000
    )
    create(source)
    run = runs.claim(ctx.db)
    applied = content.apply_segment_changes(
        ctx,
        run,
        [
            {"op": "patch", "id": s.id, "translated_text": t}
            for s, t in zip(cues, [*texts, "Hai"], strict=True)
        ],
        "Translate",
        [],
        "translate",
    )
    run["expected_editor_revision"] = applied["applied_revision"]
    said = [[cues[0], cues[1]], [cues[2]]] if spoken_together else [[c] for c in cues]
    content.save_speech_plan(
        ctx,
        run,
        [
            {
                "id": f"u-{i}",
                "segment_ids": [c.id for c in group],
                "spoken_text": f"câu {i}",
                "start_ms": group[0].start_ms,
                "end_ms": group[-1].end_ms,
                "voice_enabled": True,
            }
            for i, group in enumerate(said)
        ],
        "plan-1",
    )
    run["command_id"] = "synth-1"
    outcome = _complete_media(ctx, run, media_bridge.synthesize(ctx, run), finish_like_worker)
    conn = ctx.db.connection()
    project = get_project(conn, run["project_id"])
    state = load_editor_state(conn, project=project, source_id=source.id)
    assert state.dependencies.voice_track.state == "current"

    # The Editor's "merge repeats": the fuller reading, one translation, approved in the same save.
    merge = {
        "op": "merge",
        "ids": [cues[0].id, cues[1].id],
        "draft_id": "draft:1",
        "source_text": "日常",
        "translated_text": "Xin chào",
    }
    approve = {"op": "patch", "id": "draft:1", "review_status": "approved"}
    after = save_editor_draft(
        ctx.db,
        project=project,
        source_id=source.id,
        request=EditorSaveRequest(
            expected_editor_revision=state.editor_revision,
            expected_active_extraction_id=state.active_extraction_id,
            commands=[merge, approve],
            render_spec=state.render_spec,
        ),
    ).state
    assert len(after.segments) == 2
    assert final_voice_ready(conn, get_source_video(conn, source.id)) is kept
    if kept:
        assert after.dependencies.voice_track.artifact_id == outcome.output_artifact_id
        assert after.dependencies.voice_missing == []
        assert all(s.voice.artifact_id for s in after.segments)
    else:
        assert after.dependencies.voice_track.state != "current"
        assert {s.id for s in after.segments} == set(after.dependencies.voice_missing)


def test_editor_shows_current_ai_voice_track_until_content_changes(
    run_context,
    localized_source,
    configured_providers,
    localization_runtime,
    fake_tts,
    finish_like_worker,
):
    from frameflow.db.repositories.projects import get_project
    from frameflow.services.editor.preview import build_preview_manifest
    from frameflow.services.editor.state import load_editor_state

    ctx, create = run_context
    source, cues = localized_source([(0, 400, "一"), (1000, 1400, "二")], duration_ms=3000)
    create(source)
    run = runs.claim(ctx.db)
    applied = content.apply_segment_changes(
        ctx,
        run,
        [
            {"op": "patch", "id": s.id, "translated_text": t}
            for s, t in zip(cues, ["Một", "Hai"], strict=True)
        ],
        "Translate",
        [],
        "translate",
    )
    run["expected_editor_revision"] = applied["applied_revision"]
    # One utterance voices both cues, as the AI merges short lines.
    content.save_speech_plan(
        ctx,
        run,
        [
            {
                "id": "u-0",
                "segment_ids": [cues[0].id, cues[1].id],
                "spoken_text": "một hai",
                "start_ms": 0,
                "end_ms": 1400,
                "voice_enabled": True,
            }
        ],
        "plan-1",
    )
    run["command_id"] = "synth-1"
    outcome = _complete_media(ctx, run, media_bridge.synthesize(ctx, run), finish_like_worker)
    assert outcome.output_artifact_id

    conn = ctx.db.connection()
    project = get_project(conn, run["project_id"])
    state = load_editor_state(conn, project=project, source_id=source.id)
    assert state.dependencies.voice_track.state == "current"
    assert state.dependencies.voice_track.artifact_id == outcome.output_artifact_id
    assert state.dependencies.voice_missing == []
    assert [s.voice.state for s in state.segments] == ["ready", "ready"]
    assert all(s.voice.artifact_id for s in state.segments)
    assert state.segments[0].voice.artifact_id == state.segments[1].voice.artifact_id
    assert state.segments[0].voice.artifact_id != outcome.output_artifact_id
    manifest = build_preview_manifest(conn, project=project, source_id=source.id)
    assert manifest.voice_track.artifact_id == outcome.output_artifact_id

    # Saving only layout in the Editor (masks, style) keeps the AI voice current.
    from frameflow.api.schemas.editor import EditorSaveRequest
    from frameflow.services.editor.save import save_editor_draft

    spec = state.render_spec.model_copy(
        update={
            "subtitle_style": state.render_spec.subtitle_style.model_copy(
                update={"font_size_px": 50}
            )
        }
    )
    saved = save_editor_draft(
        ctx.db,
        project=project,
        source_id=source.id,
        request=EditorSaveRequest(
            expected_editor_revision=state.editor_revision,
            expected_active_extraction_id=state.active_extraction_id,
            render_spec=spec,
        ),
    )
    state = load_editor_state(conn, project=project, source_id=source.id)
    assert state.editor_revision > run["expected_editor_revision"]
    assert state.dependencies.voice_track.state == "current"
    assert state.dependencies.voice_track.artifact_id == outcome.output_artifact_id
    del saved
    # Confirming already-approved stale translations keeps the text and AI audio.
    conn.execute(
        "UPDATE segments SET translation_status='stale', review_status='approved' "
        "WHERE extraction_id=?", (state.active_extraction_id,),
    )
    confirmed = save_editor_draft(
        ctx.db,
        project=project,
        source_id=source.id,
        request=EditorSaveRequest(
            expected_editor_revision=state.editor_revision,
            expected_active_extraction_id=state.active_extraction_id,
            commands=[{"op": "patch", "id": cue.id, "review_status": "approved"} for cue in cues],
            render_spec=spec,
        ),
    )
    state = confirmed.state
    assert all(s.translation_status == "complete" for s in state.segments)
    assert state.dependencies.voice_track.artifact_id == outcome.output_artifact_id
    assert all(s.voice.artifact_id for s in state.segments)
    conn.execute("UPDATE segments SET review_status='edited' WHERE extraction_id=?", (state.active_extraction_id,))
    # The editor is locked while a run works; this test saved anyway, so re-pin the run.
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET expected_editor_revision=? WHERE id=?",
            (state.editor_revision, run["id"]),
        )

    # A later subtitle edit makes the AI track stale: never shown as current voice.
    run["expected_editor_revision"] = state.editor_revision
    content.apply_segment_changes(
        ctx,
        run,
        [{"op": "patch", "id": cues[0].id, "translated_text": "Một nữa"}],
        "Edit",
        [],
        "edit",
    )
    state = load_editor_state(conn, project=project, source_id=source.id)
    assert state.dependencies.voice_track.state != "current"
    assert state.dependencies.voice_track.artifact_id is None


def test_audio_checks_distinguish_silence_clipping_and_naturalness(tmp_path):
    wav = tmp_path / "audio.wav"
    wav.write_bytes(canonical_wav(100, 0))
    assert analyze_wav(wav)["status"] == "fail"
    wav.write_bytes(canonical_wav(100, 32767))
    assert analyze_wav(wav)["issues"][0]["type"] == "clipping"
    wav.write_bytes(canonical_wav(100, 1000))
    report = analyze_wav(wav)
    assert report["status"] == "pass"
    assert report["audio_listened"] is False and report["naturalness"] == "unverified"


def test_frames_real_ffmpeg_and_evidence_review_fence(
    run_context, render_ready_source, ffmpeg_tools
):
    ctx, create = run_context
    source = render_ready_source.source
    create(source)
    run = runs.claim(ctx.db)
    result = media_bridge.get_frames(ctx, run, [0, 500])
    assert len(result["media"]) == 2
    assert all(m["type"] == "image" and m["data_base64"] for m in result["media"])
    eid = result["frames"][0]["evidence_id"]
    with pytest.raises(ValidationFailed, match="model turn"):
        tools.record_review(
            ctx,
            run,
            scope="source",
            evidence_ids=[eid],
            outcome="pass",
            summary="The visible subtitles were read.",
            findings=[],
        )
    run["turn_count"] += 1
    accepted = tools.record_review(
        ctx,
        run,
        scope="source",
        evidence_ids=[eid],
        outcome="pass",
        summary="Sampled source frames reviewed.",
        findings=[],
    )
    assert accepted["status"] == "ok"
    # Fixes already applied may be listed in a pass; an open finding still blocks it.
    fixed = [{"detail": "Corrected OCR typo 目常 -> 日常", "status": "resolved"}]
    resolved = tools.record_review(
        ctx,
        run,
        scope="source",
        evidence_ids=[eid],
        outcome="pass",
        summary="Corrections verified.",
        findings=fixed,
    )
    assert resolved["status"] == "ok"
    assert resolved["issues"] == []
    with pytest.raises(ValidationFailed, match="resolved"):
        tools.record_review(
            ctx,
            run,
            scope="source",
            evidence_ids=[eid],
            outcome="pass",
            summary="Still a typo.",
            findings=[*fixed, {"detail": "Line 3 still wrong"}],
        )
    with pytest.raises(ValidationFailed):
        tools.record_review(
            ctx,
            run,
            scope="audio",
            subject_id="invented",
            evidence_ids=[eid],
            outcome="pass",
            summary="Cannot prove listening.",
            findings=[],
        )


def test_review_after_subtitle_edit_explains_how_to_refresh_evidence(
    run_context, render_ready_source, ffmpeg_tools
):
    ctx, create = run_context
    source = render_ready_source.source
    create(source)
    run = runs.claim(ctx.db)
    prior = media_bridge.get_frames(ctx, run, [0])["frames"][0]["evidence_id"]
    cue = list_active_segments(ctx.db.connection(), source.active_extraction_id)[0]
    applied = content.apply_segment_changes(
        ctx,
        run,
        [{"op": "patch", "id": cue.id, "translated_text": "Bản dịch đã sửa"}],
        "Correct the translation",
        [],
        "fix-translation",
    )
    run["expected_editor_revision"] = applied["applied_revision"]
    run["turn_count"] += 1
    with pytest.raises(ValidationFailed, match="get_frames"):
        tools.record_review(
            ctx,
            run,
            scope="translation",
            evidence_ids=[prior],
            outcome="pass",
            summary="Review corrected translation",
            findings=[],
        )
    fresh = media_bridge.get_frames(ctx, run, [0])["frames"][0]["evidence_id"]
    run["turn_count"] += 1
    result = tools.record_review(
        ctx,
        run,
        scope="translation",
        evidence_ids=[fresh],
        outcome="pass",
        summary="Rechecked current subtitles",
        findings=[],
    )
    assert result["status"] == "ok"


def test_tools_refuse_extra_scope_arguments(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    create(source)
    run = runs.claim(ctx.db)
    assert (
        tools.dispatch_tool(ctx, run, "get_source_context", {"project_id": "other"})["status"]
        == "error"
    )
    assert tools.dispatch_tool(ctx, run, "execute_sql", {})["status"] == "error"


def _library_voice(app_db, app_data_dir, seconds=5.0):
    import wave
    from pathlib import Path

    from frameflow.db.repositories.voices import insert_voice
    from frameflow.domain.hashing import sha256_file
    from frameflow.domain.types import new_id
    from frameflow.domain.voice import Voice

    voice_id = new_id()
    rel = f"voices/{voice_id}.wav"
    path = Path(app_data_dir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(24000)
        f.writeframes(b"\x00\x00" * int(seconds * 24000))
    with app_db.transaction() as tx:
        insert_voice(
            tx,
            Voice(
                id=voice_id,
                name="Library",
                rel_path=rel,
                sha256=sha256_file(path),
                size_bytes=path.stat().st_size,
                transcript="xin chào",
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
    return voice_id


def test_synthesis_requires_a_library_voice(
    run_context, localized_source, configured_providers, app_db, app_data_dir
):
    """I3: TTS never runs with the preset provider; it needs a library F5 voice."""
    ctx, create = run_context
    source, cues = localized_source([(0, 400, "长句")], duration_ms=3000)
    assert source.localization_settings.voice.provider != "f5"
    create(source)
    run = dict(runs.claim(ctx.db), command_id="plan")
    content.save_speech_plan(ctx, run, _speech(cues, ["một hai ba"]), "plan-1")

    def synth(command_id):
        return tools.dispatch_tool(
            ctx, dict(run, command_id=command_id), "synthesize_utterances", {}
        )

    def tts_jobs():
        return (
            ctx.db.connection().execute("SELECT COUNT(*) FROM jobs WHERE kind='tts'").fetchone()[0]
        )

    # Empty library: the run pauses with the single "add a voice" issue.
    empty = synth("s-1")
    assert empty["status"] == "waiting_review"
    assert [i["type"] for i in empty["issues"]] == ["voice_library_empty"]
    # A library exists but the video still has the preset voice: a tool error, no TTS job.
    asset_id = _library_voice(app_db, app_data_dir)
    refused = synth("s-2")
    assert refused["status"] == "error"
    assert refused["issues"][0]["type"] == "voice_reference_required"
    assert "select_voice_reference" in refused["issues"][0]["detail"]
    assert tts_jobs() == 0
    # After select_voice_reference the refusal is gone (F5 + the library clip).
    selected = tools.dispatch_tool(
        ctx, dict(run, command_id="pick"), "select_voice_reference", {"asset_id": asset_id}
    )
    assert selected["status"] == "ok"
    run["expected_editor_revision"] = selected["applied_revision"]
    content.save_speech_plan(ctx, run, _speech(cues, ["một hai ba"]), "plan-2")
    after = synth("s-3")
    assert all(i.get("type") != "voice_reference_required" for i in after.get("issues", []))
    assert after["status"] == "waiting_job" or "not configured" in after["issues"][0]["detail"]


def test_a_source_id_given_as_artifact_id_means_the_original_video(
    run_context, render_ready_source, ffmpeg_tools
):
    ctx, create = run_context
    source = render_ready_source.source
    create(source)
    run = runs.claim(ctx.db)
    result = media_bridge.get_frames(ctx, run, [0], artifact_id=source.id)
    assert len(result["media"]) == 1
    with pytest.raises(NotFound, match="Omit artifact_id"):
        media_bridge.get_frames(ctx, run, [0], artifact_id="00000000-0000-4000-8000-000000000000")
