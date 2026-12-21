import httpx
import pytest
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.localization import find_ready_artifact, get_provider_config
from frameflow.db.repositories.segments import get_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.db.repositories.voice import list_voice_artifacts
from frameflow.db.repositories.voice_tracks import get_voice_track, mark_voice_track_stale
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.domain.preset import FittingOptions
from frameflow.domain.provider import SpendLimit
from frameflow.domain.voice_track import voice_track_config_hash
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.service import retry_job, transition_job
from frameflow.media.localization import tts_handler
from frameflow.media.localization.fitting import raw_tts_key
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.media.localization.wav import read_wav_info
from frameflow.providers.errors import ProviderHttpError, ProviderResponseInvalid

from localization.helpers import (
    active,
    new_tts_job,
    patch_segment,
    patch_translated_text,
    provider_rows,
    set_translations,
)


def raw_key_for(db, seg, text):
    src = get_source_video(db.connection(), seg.source_video_id)
    cfg = get_provider_config(db.connection(), src.localization_settings.voice.provider)
    return raw_tts_key(text=text, config=cfg, voice=src.localization_settings.voice)


def report(db, src):
    return check_voice_dependencies(db.connection(), src.id)


@pytest.fixture
def two_cues(app_db, localized_source, configured_providers):
    src, segs = localized_source([(1000, 3000, "一"), (5000, 7000, "二")], duration_ms=8000)
    set_translations(app_db, segs, ["một hai ba", "bốn năm"])  # 600 ms and 400 ms raw
    return src, segs


def test_generates_fitted_voices_and_track(app_db, two_cues, fake_tts, run_job, project_root):
    src, segs = two_cues
    out = run_job(new_tts_job(app_db, src, refs=None).id)
    rep = report(app_db, src)
    assert out.state == "completed" and out.output_artifact_id == rep.voice_track.id and rep.ready
    assert {v.status for v in rep.voice_artifacts.values()} == {"ready"}
    assert read_wav_info(project_root / rep.voice_track.path).frames == 8000 * 48
    assert [r.operation for r in provider_rows(app_db)] == ["tts", "tts"]
    ref = get_voice_track(app_db.connection(), src.id)
    assert ref.artifact_id == rep.voice_track.id and ref.stale is False
    assert rep.voice_track.producer_config_hash == voice_track_config_hash(
        active(app_db, src), list(rep.voice_artifacts.values())
    )
    va = rep.voice_artifacts[segs[0].id]
    assert va.fit["kind"] == "pad" and va.duration_ms == 2000 and va.overflow_ms == 0


def test_retry_starts_progress_from_verified_completed_audio(
    app_db, two_cues, fake_tts, run_job
):
    src, _ = two_cues
    job = new_tts_job(app_db, src)
    fake_tts.script(raise_always=ProviderHttpError(500), fail_on_call=2)
    with pytest.raises(ProviderHttpError):
        run_job(job.id)
    with app_db.transaction() as tx:
        transition_job(tx, job.id, "failed", attempt_state=JobAttemptState.failed,
                       error_code="PROVIDER_REQUEST_FAILED")
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    fake_tts.script()
    contexts = []
    out = run_job(job.id, before=contexts.append)
    assert out.state == "completed"
    assert len(fake_tts.calls) == 3  # completed first cue was not synthesized again
    fraction, message = contexts[0].progress_calls[0]
    assert fraction == pytest.approx(0.45)
    assert "1 / 2" in message


def test_timing_edit_reuses_raw_tts_and_refits_only(app_db, two_cues, fake_tts, run_job):
    src, segs = two_cues
    run_job(new_tts_job(app_db, src).id)
    first_track = report(app_db, src).voice_track.id
    patch_segment(app_db, segs[0].id, end_ms=2500)
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, src.id)
    assert report(app_db, src).voice_track is None
    out = run_job(new_tts_job(app_db, src, refs=[]).id)
    assert out.state == "completed" and len(fake_tts.calls) == 2
    rep = report(app_db, src)
    assert rep.ready and rep.voice_track.id != first_track
    ref = get_voice_track(app_db.connection(), src.id)
    assert ref.artifact_id == rep.voice_track.id and ref.stale is False
    assert rep.voice_artifacts[segs[0].id].duration_ms == 1500


def test_stale_voice_track_ref_is_not_reported(app_db, two_cues, run_job):
    src, _ = two_cues
    run_job(new_tts_job(app_db, src).id)
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, src.id)
    rep = report(app_db, src)
    assert rep.voice_track is None and not rep.ready and not rep.missing_segment_ids


def test_track_hash_mismatch_is_not_reported_even_if_ref_fresh(app_db, two_cues, run_job):
    src, segs = two_cues
    run_job(new_tts_job(app_db, src).id)
    patch_segment(app_db, segs[1].id, start_ms=5100)
    rep = report(app_db, src)
    assert rep.voice_track is None and not rep.ready


def test_reassembly_with_unchanged_inputs_reuses_track_and_rerecords_it(
    app_db, two_cues, fake_tts, run_job
):
    src, _ = two_cues
    run_job(new_tts_job(app_db, src).id)
    track = report(app_db, src).voice_track.id
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, src.id)
    assert run_job(new_tts_job(app_db, src, refs=[]).id).output_artifact_id == track
    ref = get_voice_track(app_db.connection(), src.id)
    assert ref.artifact_id == track and ref.stale is False and len(fake_tts.calls) == 2


def test_text_change_requires_new_synthesis(app_db, two_cues, fake_tts, run_job):
    src, segs = two_cues
    run_job(new_tts_job(app_db, src).id)
    patch_translated_text(app_db, segs[0].id, "khác hẳn")
    out = run_job(new_tts_job(app_db, src, refs=[]).id)
    assert out.state == "waiting_review" and out.error_code == "DEPENDENCIES_STALE"
    assert report(app_db, src).missing_segment_ids == [segs[0].id]
    assert len(fake_tts.calls) == 2


def test_partial_or_empty_scope_with_missing_outside_audio_waits_without_undefined_track(
    app_db, two_cues, fake_tts, run_job
):
    src, _segs = two_cues
    out = run_job(new_tts_job(app_db, src, refs=[]).id)
    assert out.state == "waiting_review" and out.error_code == "DEPENDENCIES_STALE"
    assert out.output_artifact_id is None and fake_tts.calls == []
    from localization.helpers import refs

    out = run_job(new_tts_job(app_db, src, refs=refs(active(app_db, src)[:1])).id)
    assert out.error_code == "DEPENDENCIES_STALE" and len(fake_tts.calls) == 1
    assert get_voice_track(app_db.connection(), src.id) is None


def test_voice_disabled_segment_is_silence_and_not_required(
    app_db, localized_source, configured_providers, fake_tts, run_job, project_root
):
    src, segs = localized_source([(1000, 3000, "一"), (5000, 7000, "二")], duration_ms=8000)
    set_translations(app_db, segs, ["một", "hai"])
    patch_segment(app_db, segs[1].id, voice_enabled=False)
    out = run_job(new_tts_job(app_db, src).id)
    rep = report(app_db, src)
    assert out.state == "completed" and rep.ready and list(rep.voice_artifacts) == [segs[0].id]
    assert len(fake_tts.calls) == 1
    frames = read_wav_info(project_root / rep.voice_track.path).frames
    assert frames == 8000 * 48


def test_overflow_after_shortening_blocks_render(
    app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job
):
    src, segs = localized_source(
        [(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=True)
    )
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
    fake_translator.script(shorten_text="a b c d e f g h")
    out = run_job(new_tts_job(app_db, src, refs=None).id)
    seg = get_segment(app_db.connection(), segs[0].id)
    rep = report(app_db, src)
    assert out.state == "waiting_review" and out.error_code == "TTS_OVERFLOW"
    assert seg.review_status == "needs_review" and seg.translated_text == "a b c d e f g h i j"
    assert rep.overflow_segment_ids == [segs[0].id] and rep.voice_track is None and not rep.ready
    assert [r.operation for r in provider_rows(app_db)].count("translate_shorten") == 1
    [failed] = list_voice_artifacts(app_db.connection(), [segs[0].id])
    assert failed.status == "failed" and failed.overflow_ms > 0 and failed.fit["kind"] == "overflow"


def test_shortened_text_that_fits_is_attached_as_needs_review(
    app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job
):
    src, segs = localized_source(
        [(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=True)
    )
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
    patch_segment(app_db, segs[0].id, translated_text="a b c d e f g h i j")
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE segments SET user_edited_at=? WHERE id=?", (tx.now_iso, segs[0].id))
    fake_translator.script(shorten_text="a b c d e")
    out = run_job(new_tts_job(app_db, src).id)
    seg = get_segment(app_db.connection(), segs[0].id)
    assert out.state == "completed"
    assert seg.translated_text == "a b c d e" and seg.review_status == "needs_review"
    assert seg.translation_status == "complete" and seg.user_edited_at is not None
    assert report(app_db, src).ready


def test_shortening_paths_differ_from_original_and_keep_original_raw_bytes(
    app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job, project_root
):
    src, segs = localized_source([(1000, 2000, "一"), (2300, 4000, "二")])
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
    fake_translator.script(shorten_text="a b c d e")
    run_job(new_tts_job(app_db, src).id)
    conn = app_db.connection()
    original = find_ready_artifact(
        conn,
        src.project_id,
        producer_step="tts_raw",
        producer_config_hash=raw_key_for(app_db, segs[0], "a b c d e f g h i j"),
    )
    short = find_ready_artifact(
        conn,
        src.project_id,
        producer_step="tts_raw",
        producer_config_hash=raw_key_for(app_db, segs[0], "a b c d e"),
    )
    assert original.path != short.path
    from frameflow.domain.hashing import sha256_file

    assert sha256_file(project_root / original.path) == original.sha256


def test_auto_shorten_disabled_reports_overflow_without_translation_call(
    app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job
):
    src, segs = localized_source(
        [(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=False)
    )
    set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
    out = run_job(new_tts_job(app_db, src).id)
    assert out.error_code == "TTS_OVERFLOW" and fake_translator.calls == []


def test_gap_borrow_used_when_next_cue_is_far(
    app_db, localized_source, configured_providers, fake_tts, run_job
):
    src, segs = localized_source([(1000, 2000, "一"), (5000, 6000, "二")])
    set_translations(app_db, segs, ["a b c d e f g", "k"])  # 1400 ms raw into a 1000 ms slot
    assert run_job(new_tts_job(app_db, src).id).state == "completed"
    va = report(app_db, src).voice_artifacts[segs[0].id]
    assert va.fit["kind"] == "borrow" and va.duration_ms == va.fit["voice_end_ms"] - 1000
    assert va.fit["voice_end_ms"] <= 5000 - 150


def test_voice_for_segment_edited_mid_flight_is_not_recorded(
    app_db, localized_source, configured_providers, fake_tts, run_job
):
    src, segs = localized_source([(1000, 3000, "一")])
    set_translations(app_db, segs, ["xin chào"])
    fake_tts.script(
        side_effect=lambda: patch_translated_text(app_db, segs[0].id, "chào bạn"),
        side_effect_once=True,
    )
    run_job(new_tts_job(app_db, src, refs=None).id)
    rep = report(app_db, src)
    assert rep.missing_segment_ids == [segs[0].id]
    assert list_voice_artifacts(app_db.connection(), [segs[0].id]) == []
    assert (
        find_ready_artifact(
            app_db.connection(),
            src.project_id,
            producer_step="tts_raw",
            producer_config_hash=raw_key_for(app_db, segs[0], "xin chào"),
        )
        is not None
    )


def test_editor_change_during_assembly_cannot_refresh_track_pointer(
    app_db, two_cues, run_job, monkeypatch
):
    src, segs = two_cues
    real = tts_handler.assemble_voice_track

    def edit_then_assemble(*a, **k):
        real(*a, **k)
        patch_segment(app_db, segs[1].id, start_ms=5200)

    monkeypatch.setattr(tts_handler, "assemble_voice_track", edit_then_assemble)
    out = run_job(new_tts_job(app_db, src).id)
    assert out.error_code == "DEPENDENCIES_STALE"
    assert get_voice_track(app_db.connection(), src.id) is None


def test_retry_after_track_promotion_reuses_completed_outcome(app_db, two_cues, fake_tts, run_job):
    src, _ = two_cues
    job = new_tts_job(app_db, src)

    def crash_at_end(ctx):
        real = ctx.progress

        def progress(fraction, message):
            if fraction == 1.0:
                raise SystemExit("killed")
            real(fraction, message)

        ctx.progress = progress

    with pytest.raises(SystemExit):
        run_job(job.id, before=crash_at_end)
    track = get_voice_track(app_db.connection(), src.id).artifact_id
    revision = get_source_video(app_db.connection(), src.id).editor_revision
    with app_db.transaction() as tx:
        transition_job(
            tx,
            job.id,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code="SIDECAR_INTERRUPTED",
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert run_job(job.id) == HandlerOutcome("completed", output_artifact_id=track)
    assert len(fake_tts.calls) == 2
    assert get_source_video(app_db.connection(), src.id).editor_revision == revision


def test_tts_outcome_unknown_waits_for_review_and_does_not_continue(
    app_db, two_cues, fake_tts, run_job
):
    src, _ = two_cues
    fake_tts.script(raise_once=httpx.ReadTimeout("t"))
    out = run_job(new_tts_job(app_db, src).id)
    assert out == HandlerOutcome("waiting_review", "PROVIDER_OUTCOME_UNKNOWN")
    assert len(fake_tts.calls) == 1 and provider_rows(app_db)[0].status == "outcome_unknown"


def test_tts_spend_cap_waits_for_review(app_db, two_cues, fake_tts, run_job):
    src, _ = two_cues
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="tts-test",
                billing_unit="1k_chars",
                unit_price=1.0,
                daily_cap=0.0,
                updated_at=tx.now_iso,
            ),
        )
    assert run_job(new_tts_job(app_db, src).id) == HandlerOutcome(
        "waiting_review", "SPEND_CAP_REACHED"
    )
    assert fake_tts.calls == [] and provider_rows(app_db) == []


def test_invalid_audio_marks_request_failed(app_db, two_cues, fake_tts, run_job):
    src, _ = two_cues
    fake_tts.script(garbage=True)
    with pytest.raises(ProviderResponseInvalid) as e:
        run_job(new_tts_job(app_db, src).id)
    assert e.value.code == "TTS_AUDIO_INVALID" and provider_rows(app_db)[0].status == "failed"


def test_missing_raw_file_is_marked_stale_and_regenerated(
    app_db, two_cues, fake_tts, run_job, project_root
):
    src, segs = two_cues
    run_job(new_tts_job(app_db, src).id)
    key = raw_key_for(app_db, segs[0], "một hai ba")
    raw = find_ready_artifact(
        app_db.connection(), src.project_id, producer_step="tts_raw", producer_config_hash=key
    )
    (project_root / raw.path).unlink()
    assert run_job(new_tts_job(app_db, src).id).state == "completed"
    from frameflow.db.repositories.artifacts import get_artifact

    assert get_artifact(app_db.connection(), raw.id).status == "stale"
    assert len(fake_tts.calls) == 3


def test_retry_writes_new_attempt_directory_without_overwriting(
    app_db, two_cues, fake_tts, run_job, project_root
):
    src, _ = two_cues
    fake_tts.script(
        raise_always=ProviderResponseInvalid("TTS_AUDIO_INVALID", reason="x"), fail_on_call=2
    )
    job = new_tts_job(app_db, src)
    with pytest.raises(ProviderResponseInvalid):
        run_job(job.id)
    attempt1 = project_root / "work" / job.id / "attempt-1"
    before = {p: p.read_bytes() for p in attempt1.rglob("*") if p.is_file()}
    assert before
    with app_db.transaction() as tx:
        transition_job(
            tx,
            job.id,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code="TTS_AUDIO_INVALID",
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    fake_tts.script()
    assert run_job(job.id).state == "completed"
    assert {p: p.read_bytes() for p in attempt1.rglob("*") if p.is_file()} == before
    assert (project_root / "work" / job.id / "attempt-2" / "voice-track.wav").exists()
    assert get_job(app_db.connection(), job.id).attempts == 2
