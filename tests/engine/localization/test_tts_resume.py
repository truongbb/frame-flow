"""Adding a missing local reference resumes voice without repeating extraction/translation."""
import pytest
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.localization import (
    get_localization_run,
    get_or_create_localization_run,
)
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.domain.enums import JobAttemptState
from frameflow.jobs.service import create_job, enqueue_job, retry_job, start_attempt, transition_job
from frameflow.media.localization.jobs import create_translate_job, create_tts_job
from frameflow.media.localization.provider_settings import seed_default_providers

from localization.helpers import active, set_translations


@pytest.mark.parametrize("voice_provider", ["f5", "local"])
def test_retry_after_saving_missing_reference_replaces_only_tts_and_keeps_checkpoint(
    app_db, localized_source, configured_providers, make_job, make_artifact, voice_provider,
):
    seed_default_providers(app_db)
    src, segs = localized_source([(0, 2000, "一")])
    set_translations(app_db, segs, ["xin chào"])
    settings = src.localization_settings.model_copy(update={
        "voice": src.localization_settings.voice.model_copy(update={"provider": voice_provider}),
    })
    with app_db.transaction() as tx:
        set_localization_settings(tx, src.id, settings)
    with app_db.transaction() as tx:
        preview = create_job(tx, kind="preview_render", project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="a" * 64)
        original = create_tts_job(tx, source=src, segment_refs=None, next_job_id=preview.id)
        translate = create_translate_job(tx, source=src, segment_refs=None, next_job_id=original.id)
        extract = create_job(tx, kind="extract", project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="a" * 64, next_job_id=translate.id)
        enqueue_job(tx, extract.id)
        for job in (extract, translate):
            start_attempt(tx, job.id)
            transition_job(tx, job.id, "completed", attempt_state=JobAttemptState.completed)
        start_attempt(tx, original.id)
        transition_job(tx, original.id, "failed", attempt_state=JobAttemptState.failed, error_code="TTS_LOCAL_FAILED")
    frozen = {"kind": "tts", "source_video_id": src.id, "active_extraction_id": src.active_extraction_id,
              "settings": settings.model_dump(mode="json"), "voice_config": {"adapter": "f5_local"}}
    with app_db.transaction() as tx:
        get_or_create_localization_run(tx, job_id=original.id, resolved=frozen)
    ref = make_artifact(source_video_id=src.id, kind="voice_reference", rel_path="assets/ref.wav", content=b"reference audio")
    new_settings = settings.model_copy(update={"voice": settings.voice.model_copy(update={
        "reference_artifact_id": ref.id, "reference_sha256": ref.sha256, "reference_text": "Mẫu giọng đọc",
    })})
    with app_db.transaction() as tx:
        set_localization_settings(tx, src.id, new_settings)
    with app_db.transaction() as tx:
        resumed = retry_job(tx, original.id, acknowledge_possible_charge=False)
    assert resumed.id != original.id and resumed.kind == "tts" and resumed.state == "queued"
    assert resumed.next_job_id == preview.id
    assert get_localization_run(app_db.connection(), original.id) == frozen
    assert get_job(app_db.connection(), extract.id).state == "completed"
    assert get_job(app_db.connection(), translate.id).state == "completed"
    assert [s.translated_text for s in active(app_db, src)] == ["xin chào"]
    count = len(list_jobs(app_db.connection(), source_video_id=src.id))
    with app_db.transaction() as tx:
        same = retry_job(tx, original.id, acknowledge_possible_charge=False)
    assert same.id == resumed.id
    assert len(list_jobs(app_db.connection(), source_video_id=src.id)) == count
    assert get_source_video(app_db.connection(), src.id).active_extraction_id == src.active_extraction_id
