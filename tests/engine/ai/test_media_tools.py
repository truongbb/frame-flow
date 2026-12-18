"""Real database/media bridges; fake inference to avoid keys and model downloads."""

import pytest
from frameflow.ai import content, media_bridge, runs, tools
from frameflow.ai.quality import analyze_wav
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.segments import list_active_segments
from frameflow.domain.preset import FittingOptions
from frameflow.errors import ValidationFailed
from jobs_fakes import FakeJobContext
from localization.fakes import canonical_wav

pytest_plugins = ("tests.engine.ai.test_runs", "tests.engine.localization.conftest")


def _speech(cues, text):
    return [{"id": f"u-{i}", "segment_ids": [s.id], "spoken_text": t,
             "start_ms": s.start_ms, "end_ms": s.end_ms, "voice_enabled": True}
            for i, (s, t) in enumerate(zip(cues, text, strict=True))]


def _complete_media(ctx, run, result, finish_like_worker):
    jctx = FakeJobContext.start(ctx.db, result["job_id"], app_data_dir=ctx.settings.app_data_dir)
    payload = get_job_input(ctx.db.connection(), jctx.job.id)
    outcome = media_bridge.handle_ai_tts(ctx, jctx, payload)
    finish_like_worker(jctx.job.id, outcome)
    return outcome


def test_spoken_text_repair_keeps_subtitles_and_reuses_unchanged_raw_audio(
    run_context, localized_source, configured_providers, localization_runtime,
    fake_tts, finish_like_worker,
):
    ctx, create = run_context
    source, cues = localized_source([(0, 400, "长句"), (1000, 1400, "短句")],
        duration_ms=3000, fitting=FittingOptions(max_speed=1.0, allow_gap_borrow=False))
    create(source)
    run = runs.claim(ctx.db)
    applied = content.apply_segment_changes(ctx, run, [
        {"op": "patch", "id": s.id, "translated_text": t}
        for s, t in zip(cues, ["Phụ đề đầy đủ", "Phụ đề hai"], strict=True)
    ], "Translate", [], "translate")
    run["expected_editor_revision"] = applied["applied_revision"]
    speech = _speech(cues, ["một hai ba bốn năm", "ngắn"])
    content.save_speech_plan(ctx, run, speech, "plan-1")
    run["command_id"] = "synth-1"
    first = media_bridge.synthesize(ctx, run)
    assert first["status"] == "waiting_job"
    assert media_bridge.synthesize(ctx, run)["job_id"] == first["job_id"]
    _complete_media(ctx, run, first, finish_like_worker)
    result = media_bridge.synthesize(ctx, run)
    assert result["status"] == "ok"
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
    assert [s.translated_text for s in list_active_segments(ctx.db.connection(), source.active_extraction_id)] == [
        "Phụ đề đầy đủ", "Phụ đề hai"]
    gate = tools.check_completion(ctx, run)
    assert gate["status"] == "incomplete"
    assert any(i["type"] == "audio_review_required" for i in gate["issues"])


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


def test_frames_real_ffmpeg_and_evidence_review_fence(run_context, render_ready_source, ffmpeg_tools):
    ctx, create = run_context
    source = render_ready_source.source
    create(source)
    run = runs.claim(ctx.db)
    result = media_bridge.get_frames(ctx, run, [0, 500])
    assert len(result["media"]) == 2
    assert all(m["type"] == "image" and m["data_base64"] for m in result["media"])
    eid = result["frames"][0]["evidence_id"]
    with pytest.raises(ValidationFailed, match="model turn"):
        tools.record_review(ctx, run, scope="source", evidence_ids=[eid], outcome="pass",
                            summary="The visible subtitles were read.", findings=[])
    run["turn_count"] += 1
    accepted = tools.record_review(ctx, run, scope="source", evidence_ids=[eid], outcome="pass",
                                   summary="Sampled source frames reviewed.", findings=[])
    assert accepted["status"] == "ok"
    with pytest.raises(ValidationFailed):
        tools.record_review(ctx, run, scope="audio", subject_id="invented", evidence_ids=[eid],
                            outcome="pass", summary="Cannot prove listening.", findings=[])


def test_tools_refuse_extra_scope_arguments(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    create(source)
    run = runs.claim(ctx.db)
    assert tools.dispatch_tool(ctx, run, "get_source_context", {"project_id": "other"})["status"] == "error"
    assert tools.dispatch_tool(ctx, run, "execute_sql", {})["status"] == "error"
