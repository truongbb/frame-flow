"""Regression tests for the Codex review round-1 findings."""

import httpx
import pytest
from frameflow.db.repositories.localization import find_ready_artifact
from frameflow.db.repositories.segments import get_segment
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.domain.preset import FittingOptions
from frameflow.jobs.service import retry_job, transition_job
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.providers.errors import ProviderHttpError
from frameflow.providers.http import make_http_client

from localization.helpers import (
    new_translate_job,
    new_tts_job,
    patch_source_text,
    patch_translated_text,
    set_translations,
)


def _update_settings(db, src, **changes):
    with db.transaction() as tx:
        s = get_source_video(tx.conn, src.id).localization_settings
        values = {}
        if "translation_model" in changes:
            values["translation_profile"] = s.translation_profile.model_copy(
                update={"model": changes["translation_model"]}
            )
        if "voice_model" in changes:
            values["voice"] = s.voice.model_copy(update={"model": changes["voice_model"]})
        set_localization_settings(tx, src.id, s.model_copy(update=values))


def test_tts_retry_does_not_synthesize_segment_edited_after_freeze(
    app_db, localized_source, configured_providers, fake_tts, run_job
):
    src, segs = localized_source([(1000, 3000, "一"), (5000, 7000, "二")], duration_ms=8000)
    set_translations(app_db, segs, ["một hai", "ba bốn"])
    fake_tts.script(raise_always=ProviderHttpError(500), fail_on_call=1)
    job = new_tts_job(app_db, src)
    with pytest.raises(ProviderHttpError):
        run_job(job.id)
    patch_translated_text(app_db, segs[0].id, "nội dung đã sửa")
    with app_db.transaction() as tx:
        transition_job(
            tx,
            job.id,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code="PROVIDER_REQUEST_FAILED",
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    fake_tts.script()
    out = run_job(job.id)
    assert out.error_code == "DEPENDENCIES_STALE"
    assert all(c.request.text != "nội dung đã sửa" for c in fake_tts.calls)


def test_source_translation_and_voice_models_are_used_and_keyed(
    app_db, localized_source, configured_providers, fake_translator, fake_tts, run_job
):
    src, segs = localized_source([(1000, 3000, "一")])
    _update_settings(app_db, src, translation_model="m-custom", voice_model="v-custom")
    assert run_job(new_translate_job(app_db, src).id).state == "completed"
    assert fake_translator.calls[0].request.model == "m-custom"
    assert run_job(new_tts_job(app_db, src).id).state == "completed"
    assert fake_tts.calls[0].request.model == "v-custom"
    rep = check_voice_dependencies(app_db.connection(), src.id)
    assert rep.ready and rep.voice_artifacts[segs[0].id].model == "v-custom"
    _update_settings(app_db, src, voice_model="v-other")
    assert check_voice_dependencies(app_db.connection(), src.id).missing_segment_ids == [segs[0].id]


def test_shortening_with_neighbor_changed_during_call_is_not_attached(
    app_db, localized_source, configured_providers, fake_tts, fake_translator, run_job
):
    src, segs = localized_source(
        [(0, 500, "前"), (1000, 2000, "一"), (2300, 4000, "二")],
        fitting=FittingOptions(auto_shorten=True),
    )
    set_translations(app_db, segs, ["x", "a b c d e f g h i j", "k"])
    fake_translator.script(
        shorten_text="a b c d e",
        side_effect=lambda: patch_source_text(app_db, segs[0].id, "改"),
        side_effect_once=True,
    )
    run_job(new_tts_job(app_db, src).id)
    seg = get_segment(app_db.connection(), segs[1].id)
    assert seg.translated_text == "a b c d e f g h i j" and len(fake_translator.calls) == 1


def test_refit_only_voice_request_needs_no_key(
    api_client, project_headers, localized_source, configured_providers, keystore
):
    src, _ = localized_source([(0, 1000, "一")])
    keystore.delete("provider:tts-test")
    body = {"expected_editor_revision": src.editor_revision, "segment_ids": []}
    r = api_client.post(f"/sources/{src.id}/voice", json=body, headers=project_headers)
    assert r.status_code == 202, r.text
    src2, segs2 = localized_source([(0, 1000, "二")])
    body = {"expected_editor_revision": src2.editor_revision, "segment_ids": [segs2[0].id]}
    r = api_client.post(f"/sources/{src2.id}/voice", json=body, headers=project_headers)
    assert r.status_code == 409 and r.json()["code"] == "PROVIDER_NOT_CONFIGURED"


def test_system_proxy_is_mounted_for_production_clients(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    client = make_http_client(timeout=httpx.Timeout(1.0))
    patterns = [str(p.pattern) for p in client._mounts]
    assert any(p.startswith("https://") for p in patterns)
    test_client = make_http_client(
        timeout=httpx.Timeout(1.0), transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    assert not test_client._mounts


def test_missing_fitted_file_replaces_voice_pointer(
    app_db, localized_source, configured_providers, fake_tts, run_job, project_root
):
    src, segs = localized_source([(1000, 3000, "一")], duration_ms=4000)
    set_translations(app_db, segs, ["một hai"])
    run_job(new_tts_job(app_db, src).id)
    before = check_voice_dependencies(app_db.connection(), src.id).voice_artifacts[segs[0].id]
    (project_root / before.path).unlink()
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, src.id)
    assert run_job(new_tts_job(app_db, src, refs=[]).id).state == "completed"
    after = check_voice_dependencies(app_db.connection(), src.id)
    assert after.ready and after.voice_artifacts[segs[0].id].artifact_id != before.artifact_id
    assert (project_root / after.voice_artifacts[segs[0].id].path).exists()
    assert (
        find_ready_artifact(
            app_db.connection(),
            src.project_id,
            producer_step="tts_fit",
            producer_config_hash=before.config_hash,
        ).id
        == after.voice_artifacts[segs[0].id].artifact_id
    )


def test_legacy_tts_checkpoint_with_bare_ids_never_synthesizes(
    app_db, localized_source, configured_providers, fake_tts, run_job
):
    import json

    from frameflow.db.repositories.localization import (
        get_or_create_localization_run,
        get_provider_config,
    )

    src, segs = localized_source([(1000, 3000, "一")], duration_ms=4000)
    set_translations(app_db, segs, ["một hai"])
    job = new_tts_job(app_db, src)
    s = get_source_video(app_db.connection(), src.id)
    with app_db.transaction() as tx:
        get_or_create_localization_run(
            tx,
            job_id=job.id,
            resolved={
                "kind": "tts",
                "source_video_id": src.id,
                "active_extraction_id": s.active_extraction_id,
                "settings": json.loads(s.localization_settings.model_dump_json()),
                "voice_config": json.loads(
                    get_provider_config(tx.conn, "tts-test").model_dump_json()
                ),
                "translation_config": json.loads(
                    get_provider_config(tx.conn, "llm-test").model_dump_json()
                ),
                "synth_ids": [segs[0].id],
                "skipped_ids": [],
            },
        )
    out = run_job(job.id)
    assert out.error_code == "DEPENDENCIES_STALE" and fake_tts.calls == []
