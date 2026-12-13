import json

import pytest
from frameflow.db.migrate import SCHEMA_VERSION
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import list_job_attempts
from frameflow.db.repositories.localization import (
    delete_spend_limit,
    find_outcome_unknown_job,
    find_ready_artifact,
    find_voice_artifact,
    get_localization_promotion,
    get_or_create_localization_run,
    get_provider_config,
    get_translation_cache,
    list_provider_configs,
    list_unresolved_requests_for_source,
    put_localization_promotion,
    put_translation_cache,
    replace_provider_configs,
    segment_is_current,
)
from frameflow.db.repositories.provider_requests import (
    acknowledge_provider_requests,
    mark_provider_request_outcome_unknown,
    mark_provider_request_sent,
    reserve_provider_request,
)
from frameflow.db.repositories.segments import tombstone_segments, update_segment
from frameflow.db.repositories.sources import set_active_extraction
from frameflow.db.repositories.spend_limits import get_spend_limit, put_spend_limit
from frameflow.db.repositories.voice import insert_voice_artifact, list_voice_artifacts
from frameflow.db.rows import update
from frameflow.domain.artifact import VoiceArtifact
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.localization import LocalizationJobInput, ProviderConfig
from frameflow.domain.preset import PresetValue, TranslationProfile
from frameflow.domain.provider import SpendLimit
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.types import new_id
from frameflow.errors import ErrorCode, StaleResult
from frameflow.jobs.service import cancel_job, start_attempt, transition_job
from pydantic import ValidationError


def test_migration_creates_localization_tables(app_db):
    names = {r[0] for r in app_db.connection().execute("SELECT name FROM sqlite_master")}
    assert {
        "provider_settings",
        "translation_cache",
        "source_voice_tracks",
        "artifacts_producer",
        "voice_artifacts_keys",
        "localization_runs",
        "localization_promotions",
    } <= names
    assert "localization_job_inputs" not in names
    assert app_db.connection().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_new_error_codes_exist():
    for c in [
        "PROVIDER_NOT_CONFIGURED",
        "PROVIDER_UNREACHABLE",
        "PROVIDER_RATE_LIMITED",
        "PROVIDER_AUTH_FAILED",
        "PROVIDER_REQUEST_FAILED",
        "TRANSLATION_RESPONSE_INVALID",
        "TTS_AUDIO_INVALID",
        "TTS_OVERFLOW",
    ]:
        assert ErrorCode(c) == c


def test_translation_profile_speaking_rate_defaults_and_bounds():
    p = TranslationProfile(provider="llm-test", model="m", prompt_revision=1, glossary={})
    assert p.speaking_rate_sps == 4.5
    with pytest.raises(ValidationError):
        TranslationProfile(
            provider="x", model="m", prompt_revision=1, glossary={}, speaking_rate_sps=1.5
        )
    with pytest.raises(ValidationError):
        TranslationProfile(
            provider="x", model="m", prompt_revision=1, glossary={}, speaking_rate_sps=8.5
        )


def test_frozen_preset_without_speaking_rate_still_parses(make_preset):
    preset = make_preset()
    frozen = preset.model_dump(mode="json")
    del frozen["translation_profile"]["speaking_rate_sps"]
    value = PresetValue.model_validate_json(
        json.dumps({k: v for k, v in frozen.items() if k in PresetValue.model_fields})
    )
    assert value.translation_profile.speaking_rate_sps == 4.5


def _voice(seg_id, artifact_id, *, status="ready", overflow_ms=0, fit=None, now, ih="a", ch="b"):
    return VoiceArtifact(
        id=new_id(),
        segment_id=seg_id,
        artifact_id=artifact_id,
        provider="tts-test",
        model="default",
        voice="vi-test-1",
        input_hash=ih * 64,
        config_hash=ch * 64,
        path="voice/x.wav",
        duration_ms=1000,
        status=status,
        created_at=now,
        overflow_ms=overflow_ms,
        fit=fit,
    )


def test_voice_artifact_overflow_round_trips(app_db, localized_source, make_artifact):
    src, segs = localized_source([(0, 1000, "一")])
    art = make_artifact(kind="voice", rel_path="voice/x.wav", content=b"x", source_video_id=src.id)
    with app_db.transaction() as tx:
        v = insert_voice_artifact(
            tx,
            _voice(
                segs[0].id,
                art.id,
                status="failed",
                overflow_ms=67,
                fit={"kind": "overflow", "speed": 1.2},
                now=tx.now_iso,
            ),
        )
    [got] = list_voice_artifacts(app_db.connection(), [segs[0].id])
    assert got == v and got.overflow_ms == 67 and got.fit == {"kind": "overflow", "speed": 1.2}
    assert (
        find_voice_artifact(
            app_db.connection(), segment_id=segs[0].id, input_hash="a" * 64, config_hash="b" * 64
        )
        == v
    )


def _cfg(pid, now, role="translation", adapter="fake_llm", **kw):
    return ProviderConfig(
        provider_id=pid, role=role, adapter=adapter, model=None, updated_at=now, **kw
    )


def test_replace_provider_configs_returns_removed_ids(app_db):
    with app_db.transaction() as tx:
        assert replace_provider_configs(tx, [_cfg("a", tx.now_iso), _cfg("b", tx.now_iso)]) == []
    with app_db.transaction() as tx:
        removed = replace_provider_configs(tx, [_cfg("b", tx.now_iso, options={"effort": "low"})])
    assert removed == ["a"]
    conn = app_db.connection()
    assert get_provider_config(conn, "a") is None
    assert [c.provider_id for c in list_provider_configs(conn)] == ["b"]
    assert get_provider_config(conn, "b").options == {"effort": "low"}


def test_provider_id_must_be_lowercase_alnum(app_db):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError), app_db.transaction() as tx:
        replace_provider_configs(tx, [_cfg("Bad", tx.now_iso)])


def test_delete_spend_limit(app_db):
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="a", billing_unit="u", unit_price=1.0, daily_cap=1.0, updated_at=tx.now_iso
            ),
        )
    with app_db.transaction() as tx:
        delete_spend_limit(tx, "a")
    assert get_spend_limit(app_db.connection(), "a") is None


def test_translation_cache_round_trip_and_idempotent_put(app_db):
    sid = new_id()
    with app_db.transaction() as tx:
        put_translation_cache(
            tx, "h" * 64, {sid: "Xin chào"}, provider_request_id=None, artifact_id=None
        )
    with app_db.transaction() as tx:
        put_translation_cache(
            tx, "h" * 64, {sid: "khác"}, provider_request_id=None, artifact_id=None
        )
    assert get_translation_cache(app_db.connection(), "h" * 64) == {sid: "Xin chào"}
    assert get_translation_cache(app_db.connection(), "x" * 64) == {}


def test_localization_job_input_round_trips_through_jobs_input_json(app_db, make_job):
    job = make_job(kind="translate")
    inp = LocalizationJobInput(
        kind="translate", source_video_id=job.source_video_id, scope="auto", segment_refs=[]
    )
    with app_db.transaction() as tx:
        set_job_input(tx, job.id, inp.model_dump(mode="json"))
    assert LocalizationJobInput.model_validate(get_job_input(app_db.connection(), job.id)) == inp


def test_auto_scope_input_rejects_refs():
    with pytest.raises(ValidationError):
        LocalizationJobInput(
            kind="tts",
            source_video_id=new_id(),
            scope="auto",
            segment_refs=[{"segment_id": new_id(), "content_hash": "a" * 64}],
        )


def test_find_ready_artifact_ignores_stale_and_other_projects(app_db, make_artifact, make_project):
    other = make_project()
    key = sha256_json({"k": 1})

    def art(path, proj=None, step="tts_raw"):
        a = make_artifact(kind="voice", rel_path=path, content=path.encode(), project_override=proj)
        with app_db.transaction() as tx:
            update(
                tx,
                "artifacts",
                a.model_copy(update={"producer_step": step, "producer_config_hash": key}),
            )
        return a

    first = art("voice/a.wav")
    art("voice/o.wav", other)
    art("voice/s.wav", step="tts_fit")
    conn = app_db.connection()
    assert (
        find_ready_artifact(
            conn, first.project_id, producer_step="tts_raw", producer_config_hash=key
        ).id
        == first.id
    )
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE artifacts SET status='stale' WHERE id=?", (first.id,))
    assert (
        find_ready_artifact(
            conn, first.project_id, producer_step="tts_raw", producer_config_hash=key
        )
        is None
    )


def test_segment_is_current_false_for_tombstoned_inactive_or_changed_hash(app_db, localized_source):
    src, segs = localized_source([(0, 1000, "一"), (1000, 2000, "二"), (2000, 3000, "三")])
    conn = app_db.connection()
    assert segment_is_current(conn, segs[0].id, segs[0].content_hash)
    assert not segment_is_current(conn, segs[0].id, "f" * 64)
    with app_db.transaction() as tx:
        tombstone_segments(tx, [segs[1].id])
        changed = segs[2].model_copy(
            update={
                "source_text": "改",
                "content_hash": segment_content_hash("改", None, 2000, 3000, True),
            }
        )
        update_segment(tx, changed)
    assert not segment_is_current(conn, segs[1].id, segs[1].content_hash)
    assert not segment_is_current(conn, segs[2].id, segs[2].content_hash)
    with app_db.transaction() as tx:
        set_active_extraction(tx, src.id, None)
    assert not segment_is_current(conn, segs[0].id, segs[0].content_hash)
    assert not segment_is_current(conn, new_id(), segs[0].content_hash)


def test_find_outcome_unknown_job_joins_unacknowledged_sent_unknown_in_any_job_state(
    app_db, make_job, configured_providers
):
    job = make_job(kind="translate", state="queued")
    assert (
        find_outcome_unknown_job(app_db.connection(), job.source_video_id, JobKind.translate)
        is None
    )
    with app_db.transaction() as tx:
        _, attempt = start_attempt(tx, job.id)
        req = reserve_provider_request(
            tx,
            job_attempt_id=attempt.id,
            segment_id=None,
            provider="llm-test",
            operation="translate",
            request_hash="c" * 64,
            idempotency_key=None,
            reserved_cost=1.0,
        )
        mark_provider_request_sent(tx, req.id)
        mark_provider_request_outcome_unknown(tx, req.id)
        cancel_job(tx, job.id)
    conn = app_db.connection()
    found = find_outcome_unknown_job(conn, job.source_video_id, JobKind.translate)
    assert found is not None and found.id == job.id and found.state == "cancelled"
    assert find_outcome_unknown_job(conn, job.source_video_id, JobKind.tts) is None
    assert [
        p.id
        for p in list_unresolved_requests_for_source(conn, job.source_video_id, JobKind.translate)
    ] == [req.id]
    with app_db.transaction() as tx:
        acknowledge_provider_requests(tx, [req.id])
    assert find_outcome_unknown_job(conn, job.source_video_id, JobKind.translate) is None
    assert list_job_attempts(conn, job.id)[0].state == "cancelled"
    _ = transition_job  # imported for parity with other repository tests


def test_localization_run_is_insert_once(app_db, make_job):
    job = make_job(kind="translate")
    with app_db.transaction() as tx:
        first = get_or_create_localization_run(tx, job_id=job.id, resolved={"targets": ["a"]})
    with app_db.transaction() as tx:
        second = get_or_create_localization_run(tx, job_id=job.id, resolved={"targets": ["b"]})
    assert first == second == {"targets": ["a"]}


def test_localization_promotion_insert_once_identical_reuse(app_db, make_job):
    job = make_job(kind="translate")
    with app_db.transaction() as tx:
        put_localization_promotion(tx, job_id=job.id, result_key="k", outcome={"attached": ["a"]})
    with app_db.transaction() as tx:
        put_localization_promotion(tx, job_id=job.id, result_key="k", outcome={"attached": ["a"]})
    with pytest.raises(StaleResult), app_db.transaction() as tx:
        put_localization_promotion(tx, job_id=job.id, result_key="k", outcome={"attached": ["b"]})
    assert get_localization_promotion(app_db.connection(), job_id=job.id, result_key="k") == {
        "attached": ["a"]
    }
    assert get_localization_promotion(app_db.connection(), job_id=job.id, result_key="z") is None
