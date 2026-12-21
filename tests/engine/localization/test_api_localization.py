import httpx
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobKind
from frameflow.domain.localization import LocalizationJobInput
from frameflow.jobs.handlers import get_handler
from frameflow.media.localization.jobs import install_localization
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.providers.runtime import (
    configure_localization_runtime,
    current_localization_runtime,
)

from localization.helpers import active, patch_segment


def post(api_client, headers, src, path, body):
    return api_client.post(f"/sources/{src.id}/{path}", json=body, headers=headers)


def test_retranslate_creates_new_job_each_time(
    api_client, project_headers, localized_source, configured_providers, app_db
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    body = {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]}
    a = post(api_client, project_headers, src, "translate", body)
    b = post(api_client, project_headers, src, "translate", body)
    assert a.status_code == b.status_code == 202, a.text
    assert a.json()["job_id"] != b.json()["job_id"] and a.json()["segment_ids"] == [segs[0].id]
    job = get_job(app_db.connection(), a.json()["job_id"])
    assert job.state == "queued" and job.kind == "translate"
    inp = LocalizationJobInput.model_validate(get_job_input(app_db.connection(), job.id))
    assert inp.scope == "explicit" and inp.segment_refs[0].content_hash == segs[0].content_hash


def test_scope_stale_includes_context_stale(
    api_client, project_headers, localized_source, configured_providers
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二"), (3000, 4000, "三")])
    patch_segment(
        api_client.app.state.context.db,
        segs[0].id,
        translation_status="complete",
        translated_text="x",
    )
    patch_segment(
        api_client.app.state.context.db,
        segs[1].id,
        translation_status="context_stale",
        translated_text="y",
    )
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "scope": "stale"},
    )
    assert r.status_code == 202 and r.json()["segment_ids"] == [segs[1].id, segs[2].id]


def test_scope_stale_with_nothing_is_422(
    api_client, project_headers, localized_source, configured_providers
):
    src, segs = localized_source([(0, 1000, "一")])
    patch_segment(
        api_client.app.state.context.db,
        segs[0].id,
        translation_status="complete",
        translated_text="x",
    )
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "scope": "stale"},
    )
    assert r.status_code == 422


def test_translate_revision_mismatch_is_409_with_current(
    api_client, project_headers, localized_source, configured_providers
):
    src, _segs = localized_source([(0, 1000, "一")])
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision + 5, "scope": "stale"},
    )
    assert r.status_code == 409 and r.json()["code"] == "REVISION_CONFLICT"
    assert r.json()["details"]["current_revision"] == src.editor_revision


def test_translate_rejects_both_or_neither_selector_and_foreign_ids(
    api_client, project_headers, localized_source, configured_providers
):
    src, segs = localized_source([(0, 1000, "一")])
    _other, other_segs = localized_source([(0, 1000, "二")])
    rev = src.editor_revision
    both = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": rev, "scope": "stale", "segment_ids": [segs[0].id]},
    )
    neither = post(api_client, project_headers, src, "translate", {"expected_editor_revision": rev})
    foreign = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": rev, "segment_ids": [other_segs[0].id]},
    )
    for r in (both, neither, foreign):
        assert r.status_code == 422 and "segment_ids" in r.json()["field_errors"]


def test_translate_without_provider_key_is_409_not_configured(
    api_client, project_headers, localized_source, configured_providers, keystore
):
    src, _ = localized_source([(0, 1000, "一")])
    keystore.delete("provider:llm-test")
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "scope": "stale"},
    )
    assert r.status_code == 409 and r.json()["code"] == "PROVIDER_NOT_CONFIGURED"
    assert r.json()["details"]["reason"] == "key_missing"
    assert "sk-test" not in r.text


def test_translate_without_active_extraction_is_dependencies_stale(
    api_client, project_headers, make_source_video, configured_providers
):
    src = make_source_video(duration_ms=1000)
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "scope": "stale"},
    )
    assert r.status_code == 409 and r.json()["code"] == "DEPENDENCIES_STALE"
    assert r.json()["details"]["affected_ids"] == [src.id]


def test_translate_requires_ack_when_outcome_unknown_job_exists(
    api_client,
    project_headers,
    localized_source,
    configured_providers,
    fake_translator,
    run_job,
    app_db,
):
    src, _ = localized_source([(0, 1000, "一")])
    body = {"expected_editor_revision": src.editor_revision, "scope": "stale"}
    first = post(api_client, project_headers, src, "translate", body).json()["job_id"]
    fake_translator.script(raise_once=httpx.ReadTimeout("t"))
    assert run_job(first).error_code == "PROVIDER_OUTCOME_UNKNOWN"
    r = post(api_client, project_headers, src, "translate", body)
    assert r.status_code == 409 and r.json()["code"] == "ACKNOWLEDGEMENT_REQUIRED"
    r = post(
        api_client, project_headers, src, "translate", {**body, "acknowledge_possible_charge": True}
    )
    assert r.status_code == 202
    assert run_job(r.json()["job_id"]).state == "completed"
    assert len(fake_translator.calls) == 2


def test_voice_enqueues_tts_job_with_refs(
    api_client, project_headers, localized_source, configured_providers, app_db
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    r = post(
        api_client,
        project_headers,
        src,
        "voice",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [s.id for s in segs]},
    )
    assert r.status_code == 202
    job = get_job(app_db.connection(), r.json()["job_id"])
    inp = LocalizationJobInput.model_validate(get_job_input(app_db.connection(), job.id))
    assert job.kind == "tts" and [x.content_hash for x in inp.segment_refs] == [
        s.content_hash for s in segs
    ]


def test_voice_empty_ids_enqueues_refit_only_job(
    api_client, project_headers, localized_source, configured_providers, app_db
):
    src, _ = localized_source([(0, 1000, "一")])
    r = post(
        api_client,
        project_headers,
        src,
        "voice",
        {"expected_editor_revision": src.editor_revision, "segment_ids": []},
    )
    assert r.status_code == 202 and r.json()["segment_ids"] == []
    inp = LocalizationJobInput.model_validate(
        get_job_input(app_db.connection(), r.json()["job_id"])
    )
    assert inp.scope == "explicit" and inp.segment_refs == []


def test_cross_project_source_is_404(
    api_client, make_project, localized_source, configured_providers
):
    other = make_project()
    src, _ = localized_source([(0, 1000, "一")])
    r = post(
        api_client,
        {"X-FrameFlow-Project": other.id},
        src,
        "translate",
        {"expected_editor_revision": 1, "scope": "stale"},
    )
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


def test_install_localization_keeps_existing_runtime_and_registers_handlers(
    app_context, localization_runtime
):
    install_localization(app_context)
    assert current_localization_runtime() is localization_runtime
    assert get_handler(JobKind.translate) and get_handler(JobKind.tts)


def test_install_localization_default_runtime_uses_app_keystore(app_context, keystore):
    configure_localization_runtime(None)
    install_localization(app_context)
    runtime = current_localization_runtime()
    assert runtime.keystore is keystore
    assert {s.adapter for s in runtime.registry.adapters()} == {
        "anthropic_structured",
        "azure_tts",
        "ollama_local",
        "f5_local",
        "vizip_local",
        "vieneu_local",
    }


def test_end_to_end_translate_then_voice_through_api_and_handlers(
    api_client, project_headers, localized_source, configured_providers, run_job, app_db
):
    src, _segs = localized_source([(0, 2000, "你好"), (3000, 5000, "谢谢")], duration_ms=6000)
    r = post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "scope": "stale"},
    )
    assert run_job(r.json()["job_id"]).state == "completed"
    now = active(app_db, src)
    rev = get_source_video(app_db.connection(), src.id).editor_revision
    r = post(
        api_client,
        project_headers,
        src,
        "voice",
        {"expected_editor_revision": rev, "segment_ids": [s.id for s in now]},
    )
    assert r.status_code == 202, r.text
    assert run_job(r.json()["job_id"]).state == "completed"
    assert check_voice_dependencies(app_db.connection(), src.id).ready
