import httpx
import pytest
from frameflow.db.repositories.jobs import get_job, list_job_attempts
from frameflow.db.repositories.localization import get_translation_cache, replace_provider_configs
from frameflow.db.repositories.provider_requests import (
    recover_provider_requests_on_startup,
    spend_usage,
)
from frameflow.db.repositories.segments import get_segment
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.db.repositories.voice import insert_voice_artifact, list_voice_artifacts
from frameflow.db.repositories.voice_tracks import get_voice_track, record_voice_track
from frameflow.domain.artifact import VoiceArtifact
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.domain.provider import SpendLimit
from frameflow.domain.time import local_day_start_utc
from frameflow.domain.types import new_id
from frameflow.errors import AcknowledgementRequired, AttemptFenceRejected, DatabaseBusy
from frameflow.jobs.handlers import HandlerOutcome, JobCancelled
from frameflow.jobs.service import retry_job, transition_job
from frameflow.media.localization import translate_handler
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderResponseInvalid,
    ProviderUnreachable,
)

from localization.conftest import provider_configs
from localization.helpers import (
    active,
    cancel,
    force_waiting_review,
    new_translate_job,
    patch_segment,
    patch_source_text,
    provider_rows,
    refs,
)


def usage(db, clock, provider="llm-test"):
    return spend_usage(db.connection(), provider, local_day_start_utc(clock.now()))


def cues(n, start=0):
    return [(start + i * 1000, start + i * 1000 + 900, f"句{i}") for i in range(n)]


def test_translates_and_attaches_all_pending(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _segs = localized_source([(0, 2000, "你好"), (2500, 4000, "谢谢")])
    job = new_translate_job(app_db, src, refs=None)
    assert run_job(job.id) == HandlerOutcome("completed")
    assert [s.translated_text for s in active(app_db, src)] == ["VI:你好", "VI:谢谢"]
    assert {s.translation_status for s in active(app_db, src)} == {"complete"}
    assert [r.status for r in provider_rows(app_db)] == ["succeeded"]
    assert get_source_video(app_db.connection(), src.id).editor_revision == src.editor_revision + 2
    assert fake_translator.calls[0].idempotency_key is None
    assert fake_translator.secrets == ["sk-test-llm-key"]


def test_second_job_hits_cache_without_provider_call(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source([(0, 2000, "你好"), (2500, 4000, "谢谢")])
    assert run_job(new_translate_job(app_db, src, refs=refs(segs[:1])).id).state == "completed"
    current = active(app_db, src)
    assert run_job(new_translate_job(app_db, src, refs=refs(current[:1])).id).state == "completed"
    assert len(fake_translator.calls) == 1
    assert active(app_db, src)[0].translated_text == "VI:你好"


def test_context_change_misses_cache(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source([(0, 2000, "你好"), (2500, 4000, "谢谢")])
    run_job(new_translate_job(app_db, src, refs=refs(segs[1:])).id)
    patch_source_text(app_db, segs[0].id, "您好")
    run_job(new_translate_job(app_db, src, refs=refs(active(app_db, src)[1:])).id)
    assert len(fake_translator.calls) == 2


def test_auto_scope_skips_context_stale_and_complete(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source(cues(4))
    patch_segment(app_db, segs[0].id, translation_status="complete", translated_text="giữ")
    patch_segment(app_db, segs[1].id, translation_status="context_stale", translated_text="cũ")
    patch_segment(app_db, segs[3].id, translation_status="stale")
    assert run_job(new_translate_job(app_db, src).id).state == "completed"
    texts = [s.translated_text for s in active(app_db, src)]
    assert texts == ["giữ", "cũ", "VI:句2", "VI:句3"]
    assert [i.segment_id for c in fake_translator.calls for i in c.request.items] == [
        segs[2].id,
        segs[3].id,
    ]


def test_reordered_response_rejects_chunk_and_attaches_nothing(
    app_db, localized_source, configured_providers, fake_translator, run_job, frozen_clock
):
    src, _segs = localized_source([(0, 1000, "一"), (1500, 2500, "二"), (3000, 4000, "三")])
    fake_translator.script(reorder=True)
    with pytest.raises(ProviderResponseInvalid):
        run_job(new_translate_job(app_db, src, refs=None).id)
    assert all(s.translated_text is None for s in active(app_db, src))
    assert {s.translation_status for s in active(app_db, src)} == {"failed"}
    assert provider_rows(app_db)[0].status == "failed" and usage(app_db, frozen_clock) > 0
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash()) == {}


def test_partial_success_keeps_first_chunk_and_fails_second(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _segs = localized_source(cues(35))
    fake_translator.script(raise_always=ProviderHttpError(500), fail_on_call=2)
    with pytest.raises(ProviderHttpError):
        run_job(new_translate_job(app_db, src).id)
    now = active(app_db, src)
    assert {s.translation_status for s in now[:30]} == {"complete"}
    assert {s.translation_status for s in now[30:]} == {"failed"}
    assert [r.status for r in provider_rows(app_db)] == ["succeeded", "failed"]


def test_retry_auto_scope_retries_original_failed_chunk_not_empty_selection(
    app_db, localized_source, configured_providers, fake_translator, run_job, finish_like_worker
):
    src, _segs = localized_source(cues(35))
    fake_translator.script(raise_always=ProviderHttpError(500), fail_on_call=2)
    job = new_translate_job(app_db, src)
    with pytest.raises(ProviderHttpError):
        run_job(job.id)
    finish_like_worker(job.id, HandlerOutcome("failed", "PROVIDER_REQUEST_FAILED"))
    revision = get_source_video(app_db.connection(), src.id).editor_revision
    fake_translator.script()
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert run_job(job.id) == HandlerOutcome("completed")
    assert len(fake_translator.calls) == 3
    assert [len(c.request.items) for c in fake_translator.calls] == [30, 5, 5]
    assert {s.translation_status for s in active(app_db, src)} == {"complete"}
    # Only the 5 retried segments were attached again.
    assert get_source_video(app_db.connection(), src.id).editor_revision == revision + 5


def test_crash_after_chunk_promotion_reuses_result_without_revision_bump_or_paid_call(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _segs = localized_source(cues(2))
    job = new_translate_job(app_db, src)

    def crash_at_end(ctx):
        real = ctx.progress

        def progress(fraction, message):
            if fraction == 1.0:
                raise SystemExit("killed")
            real(fraction, message)

        ctx.progress = progress

    with pytest.raises(SystemExit):
        run_job(job.id, before=crash_at_end)
    revision = get_source_video(app_db.connection(), src.id).editor_revision
    with app_db.transaction() as tx:  # worker recovery after the crash
        transition_job(
            tx,
            job.id,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code="SIDECAR_INTERRUPTED",
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert run_job(job.id) == HandlerOutcome("completed")
    assert len(fake_translator.calls) == 1
    assert get_source_video(app_db.connection(), src.id).editor_revision == revision


def test_rate_limit_fails_job_with_rate_limited_and_keeps_reservation(
    app_db, localized_source, configured_providers, fake_translator, run_job, frozen_clock
):
    src, _ = localized_source(cues(1))
    fake_translator.script(raise_always=ProviderHttpError(429, retry_after_s=1.0))
    with pytest.raises(ProviderHttpError) as e:
        run_job(new_translate_job(app_db, src).id)
    assert e.value.code == "PROVIDER_RATE_LIMITED"
    assert provider_rows(app_db)[0].status == "failed" and usage(app_db, frozen_clock) > 0


def test_connect_failure_fails_job_unreachable_and_releases_reservation(
    app_db, localized_source, configured_providers, fake_translator, run_job, frozen_clock
):
    src, _ = localized_source(cues(1))
    fake_translator.script(raise_always=httpx.ConnectError("dns"))
    with pytest.raises(ProviderUnreachable):
        run_job(new_translate_job(app_db, src).id)
    assert provider_rows(app_db)[0].status == "not_sent" and usage(app_db, frozen_clock) == 0
    assert active(app_db, src)[0].translation_status == "failed"


def test_spend_cap_reached_returns_waiting_review_and_sends_nothing(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _ = localized_source(cues(1))
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="llm-test",
                billing_unit="1k_tokens",
                unit_price=1.0,
                daily_cap=0.001,
                updated_at=tx.now_iso,
            ),
        )
    assert run_job(new_translate_job(app_db, src).id) == HandlerOutcome(
        "waiting_review", "SPEND_CAP_REACHED"
    )
    assert fake_translator.calls == [] and provider_rows(app_db) == []


def test_translation_for_segment_edited_mid_flight_is_cache_only(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source([(0, 2000, "你好")])
    fake_translator.script(side_effect=lambda: patch_source_text(app_db, segs[0].id, "您好"))
    assert run_job(new_translate_job(app_db, src, refs=None).id).state == "waiting_review"
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text is None and seg.source_text == "您好"
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash()) == {
        segs[0].id: "VI:你好"
    }


def test_neighbor_or_glossary_edit_during_request_keeps_result_cache_only(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source(cues(3))
    fake_translator.script(side_effect=lambda: patch_source_text(app_db, segs[0].id, "改"))
    out = run_job(new_translate_job(app_db, src, refs=refs(segs[1:2])).id)
    assert out.state == "waiting_review" and out.error_code == "DEPENDENCIES_STALE"
    seg = get_segment(app_db.connection(), segs[1].id)
    assert seg.translated_text is None and seg.translation_status == "pending"
    assert get_translation_cache(app_db.connection(), fake_translator.calls[0].request_hash())


def test_late_result_from_cancelled_attempt_kept_only_in_cache(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, segs = localized_source([(0, 2000, "你好")])
    job = new_translate_job(app_db, src, refs=None)
    fake_translator.script(side_effect=lambda: cancel(app_db, job.id))
    with pytest.raises(AttemptFenceRejected):
        run_job(job.id)
    assert get_segment(app_db.connection(), segs[0].id).translated_text is None
    assert provider_rows(app_db)[0].status == "succeeded"
    fake_translator.script()
    job2 = new_translate_job(app_db, src, refs=None)
    assert run_job(job2.id).state == "completed"
    assert len(fake_translator.calls) == 1
    assert get_segment(app_db.connection(), segs[0].id).translated_text == "VI:你好"


def test_response_received_then_crash_before_commit_is_outcome_unknown_and_not_resent(
    app_db, localized_source, configured_providers, fake_translator, run_job, monkeypatch
):
    src, _ = localized_source([(0, 2000, "你好")])
    job = new_translate_job(app_db, src, refs=None)

    def killed(*a, **k):
        raise SystemExit("killed")

    monkeypatch.setattr(translate_handler, "record_provider_success", killed)
    with pytest.raises(SystemExit):
        run_job(job.id)
    with app_db.transaction() as tx:
        rec = recover_provider_requests_on_startup(tx)
    assert len(rec.outcome_unknown_ids) == 1 and len(fake_translator.calls) == 1
    force_waiting_review(app_db, job.id, "PROVIDER_OUTCOME_UNKNOWN")
    with pytest.raises(AcknowledgementRequired), app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert len(fake_translator.calls) == 1


def test_outcome_unknown_returns_waiting_review(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _ = localized_source(cues(1))
    fake_translator.script(raise_always=httpx.ReadTimeout("t"))
    out = run_job(new_translate_job(app_db, src).id)
    assert out == HandlerOutcome("waiting_review", "PROVIDER_OUTCOME_UNKNOWN")
    assert provider_rows(app_db)[0].status == "outcome_unknown"


@pytest.mark.parametrize("exc", [OSError("disk full"), JobCancelled(), DatabaseBusy()])
def test_post_response_disk_normalization_cancel_and_databasebusy_become_unknown(
    app_db, localized_source, configured_providers, fake_translator, run_job, monkeypatch, exc
):
    src, _ = localized_source(cues(1))

    def fail(*a, **k):
        raise exc

    monkeypatch.setattr(translate_handler, "_write_response", fail)
    out = run_job(new_translate_job(app_db, src).id)
    assert out == HandlerOutcome("waiting_review", "PROVIDER_OUTCOME_UNKNOWN")
    assert provider_rows(app_db)[0].status == "outcome_unknown"
    assert active(app_db, src)[0].translated_text is None


def test_two_identical_prequeued_jobs_second_blocked_after_first_unknown(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _ = localized_source(cues(1))
    first = new_translate_job(app_db, src)
    second = new_translate_job(app_db, src)
    fake_translator.script(raise_once=httpx.ReadTimeout("t"))
    assert run_job(first.id).error_code == "PROVIDER_OUTCOME_UNKNOWN"
    assert run_job(second.id) == HandlerOutcome("waiting_review", "PROVIDER_OUTCOME_UNKNOWN")
    assert len(fake_translator.calls) == 1
    assert sorted(r.status for r in provider_rows(app_db)) == ["not_sent", "outcome_unknown"]


def test_acknowledged_retry_sends_again_reusing_idempotency_key(
    app_db, localized_source, configured_providers, fake_translator, run_job, finish_like_worker
):
    src, _ = localized_source(cues(1))
    fake_translator.supports_idempotency_key = True
    fake_translator.script(raise_once=httpx.ReadTimeout("t"))
    job = new_translate_job(app_db, src)
    finish_like_worker(job.id, run_job(job.id))
    assert list_job_attempts(app_db.connection(), job.id)[0].state == "outcome_unknown"
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=True)
    assert run_job(job.id).state == "completed"
    keys = [c.idempotency_key for c in fake_translator.calls]
    assert len(keys) == 2 and keys[0] == keys[1] is not None
    assert [r.status for r in provider_rows(app_db)] == ["outcome_unknown", "succeeded"]


def test_translation_attachment_stales_voice_and_track_atomically(
    app_db, localized_source, configured_providers, fake_translator, run_job, make_artifact
):
    src, segs = localized_source(cues(1))
    art = make_artifact(kind="voice", rel_path="voice/a.wav", content=b"a", source_video_id=src.id)
    track = make_artifact(
        kind="voice_track", rel_path="voice/t.wav", content=b"t", source_video_id=src.id
    )
    with app_db.transaction() as tx:
        insert_voice_artifact(
            tx,
            VoiceArtifact(
                id=new_id(),
                segment_id=segs[0].id,
                artifact_id=art.id,
                provider="tts-test",
                model="m",
                voice="v",
                input_hash="a" * 64,
                config_hash="b" * 64,
                path=art.path,
                duration_ms=1,
                status="ready",
                created_at=tx.now_iso,
            ),
        )
        record_voice_track(tx, src.id, track.id)
    assert run_job(new_translate_job(app_db, src).id).state == "completed"
    assert [v.status for v in list_voice_artifacts(app_db.connection(), [segs[0].id])] == ["stale"]
    assert get_voice_track(app_db.connection(), src.id).stale is True


def test_retry_provider_or_model_change_blocks_before_adapter_send(
    app_db, localized_source, configured_providers, fake_translator, run_job, finish_like_worker
):
    src, _ = localized_source(cues(35))
    fake_translator.script(raise_always=ProviderHttpError(500), fail_on_call=2)
    job = new_translate_job(app_db, src)
    with pytest.raises(ProviderHttpError):
        run_job(job.id)
    finish_like_worker(job.id, HandlerOutcome("failed", "PROVIDER_REQUEST_FAILED"))
    with app_db.transaction() as tx:
        configs = provider_configs(tx.now_iso)
        configs[0] = configs[0].model_copy(update={"model": "m2"})
        replace_provider_configs(tx, configs)
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    fake_translator.script()
    rows_before = len(provider_rows(app_db))
    out = run_job(job.id)
    assert out.state == "waiting_review" and out.error_code == "DEPENDENCIES_STALE"
    assert len(fake_translator.calls) == 2 and len(provider_rows(app_db)) == rows_before


def test_profile_changes_after_adapter_build_before_sent_are_not_sent(
    app_db,
    localized_source,
    configured_providers,
    fake_translator,
    run_job,
    monkeypatch,
    frozen_clock,
):
    src, _ = localized_source(cues(1))
    real = translate_handler.build_translator_for_config

    def build_then_edit(config):
        adapter = real(config)
        with app_db.transaction() as tx:
            s = get_source_video(tx.conn, src.id)
            settings = s.localization_settings
            profile = settings.translation_profile.model_copy(update={"glossary": {"无关": "x"}})
            set_localization_settings(
                tx, src.id, settings.model_copy(update={"translation_profile": profile})
            )
        return adapter

    monkeypatch.setattr(translate_handler, "build_translator_for_config", build_then_edit)
    out = run_job(new_translate_job(app_db, src).id)
    assert out.state == "waiting_review" and out.error_code == "DEPENDENCIES_STALE"
    assert fake_translator.calls == [] and [r.status for r in provider_rows(app_db)] == ["not_sent"]
    assert usage(app_db, frozen_clock) == 0


def test_create_translate_job_hash_covers_refs(app_db, localized_source):
    src, segs = localized_source(cues(2))
    a = new_translate_job(app_db, src, refs=refs(segs[:1]))
    b = new_translate_job(app_db, src, refs=refs(segs[1:]))
    c = new_translate_job(app_db, src)
    assert len({a.input_snapshot_hash, b.input_snapshot_hash, c.input_snapshot_hash}) == 3
    assert get_job(app_db.connection(), a.id).state == "created"


def test_cancel_token_checked_between_chunks(
    app_db, localized_source, configured_providers, fake_translator, run_job
):
    src, _ = localized_source(cues(35))

    def arm(ctx):
        fake_translator.script(side_effect=ctx.cancel.cancel, side_effect_once=True)

    with pytest.raises(JobCancelled):
        run_job(new_translate_job(app_db, src).id, before=arm)
    assert len(fake_translator.calls) == 1
