"""A new AI run, or a timing-only subtitle edit, must not synthesize unchanged voice again."""

import pytest
from frameflow.ai import content, media_bridge, runs
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.errors import DependenciesStale, NotFound
from jobs_fakes import FakeJobContext

pytest_plugins = ("tests.engine.ai.test_runs", "tests.engine.localization.conftest")


@pytest.fixture(autouse=True)
def _voice_reference_is_saved(monkeypatch):
    monkeypatch.setattr(media_bridge, "_ai_auto_voice_refusal", lambda *a, **k: None)


class _RenderReached(Exception):
    def __init__(self, ai_voice):
        self.ai_voice = ai_voice


@pytest.fixture
def render_probe(monkeypatch):
    """Stop enqueue_render right where it builds the snapshot, handing back the voice it chose."""
    from frameflow.api.routes import render as render_routes
    from frameflow.services import render as render_service

    def build(*_args, **kwargs):
        raise _RenderReached(kwargs["ai_voice"])

    monkeypatch.setattr(render_routes, "renderer", lambda ctx: {})
    monkeypatch.setattr(render_service, "prepare_render_inputs", lambda db, project: None)
    monkeypatch.setattr(render_service, "build_snapshot_body", build)

    def reach(ctx, run):
        run["command_id"] = f"render-{run['id']}"
        with pytest.raises(_RenderReached) as reached:
            media_bridge.enqueue_render(ctx, run)
        return reached.value.ai_voice

    return reach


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


def _synthesize(ctx, run, finish_like_worker, command_id):
    run["command_id"] = command_id
    result = media_bridge.synthesize(ctx, run)
    jctx = FakeJobContext.start(ctx.db, result["job_id"], app_data_dir=ctx.settings.app_data_dir)
    payload = get_job_input(ctx.db.connection(), jctx.job.id)
    outcome = media_bridge.handle_ai_tts(ctx, jctx, payload)
    finish_like_worker(jctx.job.id, outcome)
    return outcome


def _next_run(ctx, create, previous):
    """The previous run ends; a retry starts a new one on the same video."""
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_runs SET state='completed' WHERE id=?", (previous["id"],))
    source = get_source_video(ctx.db.connection(), previous["source_id"])
    create(source)
    run = runs.claim(ctx.db)
    assert run is not None and run["id"] != previous["id"]
    return run


@pytest.fixture
def first_run(
    run_context, localized_source, configured_providers, localization_runtime, finish_like_worker
):
    """Run 1 translates, plans and voices two lines; the video's cues are returned too."""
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
    speech = _speech(cues, ["một", "hai"])
    content.save_speech_plan(ctx, run, speech, "plan-1")
    outcome = _synthesize(ctx, run, finish_like_worker, "synth-1")
    assert outcome.output_artifact_id
    return ctx, create, source, cues, speech, run, outcome


def _retry(ctx, create, run):
    again = _next_run(ctx, create, run)
    again["expected_editor_revision"] = get_source_video(
        ctx.db.connection(), run["source_id"]
    ).editor_revision
    return again


def test_new_run_reuses_raw_voice_of_identical_utterances(first_run, finish_like_worker, fake_tts):
    ctx, create, _source, _cues, speech, run, _outcome = first_run
    assert len(fake_tts.calls) == 2
    again = _retry(ctx, create, run)
    saved = content.save_speech_plan(ctx, again, speech, "plan-again")
    assert saved["revision"] == 1  # nothing changed, so the plan keeps its revision
    outcome = _synthesize(ctx, again, finish_like_worker, "synth-again")
    assert outcome.output_artifact_id
    assert len(fake_tts.calls) == 2  # zero TTS provider calls for the second run


def test_new_run_renders_with_the_voice_an_earlier_run_made(first_run, render_probe, fake_tts):
    ctx, create, _source, _cues, _speech_plan, run, outcome = first_run
    again = _retry(ctx, create, run)
    track, candidates = render_probe(ctx, again)
    assert track.id == outcome.output_artifact_id
    assert len(candidates) == 2
    assert len(fake_tts.calls) == 2


def test_timing_only_edit_with_identical_plan_keeps_the_voice(first_run, render_probe, fake_tts):
    ctx, create, _source, cues, speech, run, outcome = first_run
    again = _retry(ctx, create, run)
    edited = content.apply_segment_changes(
        ctx,
        again,
        [{"op": "patch", "id": cues[0].id, "end_ms": 550}],
        "Retime",
        [],
        "retime",
    )
    again["expected_editor_revision"] = edited["applied_revision"]
    assert edited["applied_revision"] > run["expected_editor_revision"]
    assert content.get_speech_plan(ctx, again)["stale"] is True

    saved = content.save_speech_plan(ctx, again, speech, "plan-same")
    assert saved["revision"] == 1
    assert content.get_speech_plan(ctx, again)["stale"] is False
    track, _candidates = render_probe(ctx, again)  # no DependenciesStale
    assert track.id == outcome.output_artifact_id
    assert len(fake_tts.calls) == 2


def test_changed_spoken_text_still_needs_new_voice(
    first_run, render_probe, fake_tts, finish_like_worker
):
    ctx, create, _source, cues, speech, run, outcome = first_run
    again = _retry(ctx, create, run)
    edited = content.apply_segment_changes(
        ctx,
        again,
        [{"op": "patch", "id": cues[0].id, "translated_text": "Một nữa"}],
        "Edit",
        [],
        "edit",
    )
    again["expected_editor_revision"] = edited["applied_revision"]
    changed = [dict(u) for u in speech]
    changed[0]["spoken_text"] = "một nữa"
    saved = content.save_speech_plan(ctx, again, changed, "plan-changed")
    assert saved["revision"] == 2
    again["command_id"] = "render-early"
    with pytest.raises(DependenciesStale):
        media_bridge.enqueue_render(ctx, again)
    result = _synthesize(ctx, again, finish_like_worker, "synth-changed")
    assert result.output_artifact_id and result.output_artifact_id != outcome.output_artifact_id
    # Only the changed utterance is spoken; the other one's raw audio is reused.
    assert len(fake_tts.calls) == 3
    assert fake_tts.calls[-1].request.text == "một nữa"
    track, _ = render_probe(ctx, again)
    assert track.id == result.output_artifact_id


def test_changed_voice_settings_do_not_reuse_the_old_voice(first_run, render_probe, fake_tts):
    ctx, create, source, cues, speech, run, _outcome = first_run
    again = _retry(ctx, create, run)
    edited = content.apply_segment_changes(
        ctx,
        again,
        [{"op": "patch", "id": cues[0].id, "end_ms": 550}],
        "Retime",
        [],
        "retime",
    )
    again["expected_editor_revision"] = edited["applied_revision"]
    current = get_source_video(ctx.db.connection(), source.id).localization_settings
    other = current.model_copy(
        update={"voice": current.voice.model_copy(update={"voice_id": "another-voice"})}
    )
    with ctx.db.transaction() as tx:
        set_localization_settings(tx, source.id, other)

    saved = content.save_speech_plan(ctx, again, speech, "plan-same")
    assert saved["revision"] == 2  # not carried: the new voice must be synthesized
    again["command_id"] = "render-early"
    with pytest.raises(DependenciesStale):
        media_bridge.enqueue_render(ctx, again)
    assert len(fake_tts.calls) == 2


def test_new_run_keeps_the_audio_reviews_of_the_reused_voice(first_run, fake_tts):
    import json

    from frameflow.ai import tools

    ctx, create, _source, _cues, _speech_plan, run, _outcome = first_run
    first_candidates = media_bridge.candidate_views(ctx, run)
    assert len(first_candidates) == 2
    with ctx.db.transaction() as tx:
        for c in first_candidates:
            tx.conn.execute(
                "INSERT INTO ai_quality_reports VALUES (?,?,?,?,?,?,?,?)",
                (f"r-{c['id']}", run["id"], run["expected_editor_revision"], 1, "audio",
                 c["id"], json.dumps({"status": "pass", "scope": "audio"}), "2026-12-31T00:00:00Z"),
            )
    again = _retry(ctx, create, run)
    views = media_bridge.candidate_views(ctx, again)
    assert [v["id"] for v in views] == [c["id"] for c in first_candidates]
    issues = {i["type"] for i in tools.readiness(ctx, again)["issues"]}
    assert "voice_needs_repair" not in issues and "audio_review_required" not in issues
    assert len(fake_tts.calls) == 2


def test_a_changed_voice_does_not_borrow_the_earlier_candidates(first_run, fake_tts):
    ctx, create, _source, _cues, _speech_plan, run, _outcome = first_run
    again = _retry(ctx, create, run)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_voice_tracks SET voice_engine='other-engine'")
    assert media_bridge.candidate_views(ctx, again) == []


def test_a_run_can_listen_to_and_review_the_reused_voice(first_run, ffmpeg_tools):
    from frameflow.ai import tools

    ctx, create, _source, _cues, _speech_plan, run, _outcome = first_run
    again = _retry(ctx, create, run)
    candidate = media_bridge.candidate_views(ctx, again)[0]
    assert candidate["id"] not in {
        r["id"]
        for r in ctx.db.connection()
        .execute("SELECT id FROM ai_audio_candidates WHERE run_id=?", (again["id"],))
        .fetchall()
    }
    heard = media_bridge.audio_excerpt(
        ctx, again, candidate_id=candidate["id"], start_ms=0, end_ms=candidate["duration_ms"]
    )
    assert heard["status"] == "ok"
    # The reused artifact itself is also reachable by artifact id for this run.
    assert media_bridge.audio_excerpt(
        ctx, again, artifact_id=candidate["artifact_id"], start_ms=0, end_ms=500
    )["status"] == "ok"
    again["turn_count"] += 1
    review = tools.record_review(
        ctx,
        again,
        scope="audio",
        subject_id=candidate["id"],
        evidence_ids=[heard["evidence_id"]],
        outcome="pass",
        summary="Clear and natural.",
        findings=[],
    )
    assert review["status"] == "ok"
    with pytest.raises(NotFound):
        media_bridge.audio_excerpt(ctx, again, candidate_id="not-a-candidate")


def test_a_voice_step_restart_makes_a_fresh_voice(first_run, render_probe, finish_like_worker, fake_tts):
    from frameflow.ai import tools

    ctx, create, _source, _cues, speech, run, outcome = first_run
    again = _retry(ctx, create, run)
    assert media_bridge.reused_voice_track(ctx, again) is not None
    again["checkpoint"] = {**again["checkpoint"], "start_from": "voice"}
    assert media_bridge.reused_voice_track(ctx, again) is None
    assert media_bridge.candidate_views(ctx, again) == []
    assert ("audio", media_bridge.candidate_views(ctx, run)[0]["id"]) not in tools._latest_reports(
        ctx, again
    )
    again["command_id"] = "render-early"
    with pytest.raises(DependenciesStale):
        media_bridge.enqueue_render(ctx, again)
    saved = content.save_speech_plan(ctx, again, speech, "plan-again")
    assert saved["revision"] == 1
    result = _synthesize(ctx, again, finish_like_worker, "synth-fresh")
    assert result.output_artifact_id and result.output_artifact_id != outcome.output_artifact_id
    assert len(fake_tts.calls) == 4  # no cross-run raw cache: both lines are spoken again


def test_a_run_can_listen_to_the_videos_frozen_reference_voice(first_run, make_artifact):
    ctx, _create, source, _cues, _speech, run, _outcome = first_run
    reference = make_artifact(kind="voice_reference", rel_path="voices/ref.wav", content=b"RIFF0000WAVE")
    current = get_source_video(ctx.db.connection(), source.id).localization_settings
    frozen = current.model_copy(update={"voice": current.voice.model_copy(update={
        "reference_artifact_id": reference.id, "reference_sha256": reference.sha256,
        "reference_text": "xin chào",
    })})
    with ctx.db.transaction() as tx:
        set_localization_settings(tx, source.id, frozen)
    _project, _source, path, artifact = media_bridge._media_file(ctx, run, reference.id)
    assert artifact is not None and artifact.id == reference.id and path.name == "ref.wav"
