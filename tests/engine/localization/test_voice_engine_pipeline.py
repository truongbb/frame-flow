import pytest
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.workflow import set_source_voice_engine
from frameflow.domain.voice_engine import VoiceEngine
from frameflow.media.localization.jobs import create_tts_job


def test_running_tts_job_keeps_frozen_engine(app_db, make_source_video):
    source = make_source_video()
    with app_db.transaction() as tx:
        job = create_tts_job(tx, source=source, segment_refs=None)
        set_source_voice_engine(tx, source.id, VoiceEngine.f5)
    assert get_job_input(app_db.connection(), job.id)["voice_engine"] == "vizip"


def test_editor_voice_state_carries_engine_changed():
    from frameflow.api.schemas.editor import VoiceTrackState
    assert VoiceTrackState(state="stale", engine_changed=True).engine_changed


def test_resolve_uses_job_engine_after_override_changes(app_db, localized_source, monkeypatch):
    from types import SimpleNamespace

    from frameflow.db.repositories.localization import insert_provider_config_if_missing
    from frameflow.db.repositories.sources import get_source_video, set_localization_settings
    from frameflow.domain.localization import ProviderConfig
    from frameflow.media.localization import tts_handler

    source, _ = localized_source([(0, 1000, "one")])
    settings = source.localization_settings
    settings = settings.model_copy(update={"voice": settings.voice.model_copy(update={"provider": "f5"})})
    with app_db.transaction() as tx:
        set_localization_settings(tx, source.id, settings)
        set_source_voice_engine(tx, source.id, VoiceEngine.f5)
        insert_provider_config_if_missing(tx, ProviderConfig(
            provider_id="f5", role="tts", adapter="f5_local", model=None, updated_at=tx.now_iso,
        ))
        source = get_source_video(tx.conn, source.id)
        job = create_tts_job(tx, source=source, segment_refs=None)
        set_source_voice_engine(tx, source.id, VoiceEngine.vizip)
    monkeypatch.setattr(tts_handler, "adapter_spec_for", lambda *_: None)
    monkeypatch.setattr(tts_handler, "_shortening_digest", lambda *_: None)
    resolved = tts_handler._resolve(SimpleNamespace(db=app_db, job=job))
    assert resolved["voice_config"]["adapter"] == "f5_local"
    assert resolved["settings"]["voice"]["provider"] == "f5"


def test_start_requires_reference_for_every_clone_engine(app_db, make_source_video):
    import pytest
    from frameflow.db.repositories.localization import insert_provider_config_if_missing
    from frameflow.domain.localization import ProviderConfig
    from frameflow.domain.preset import (
        FittingOptions,
        LocalizationSettings,
        TranslationProfile,
        VoiceSettings,
    )
    from frameflow.errors import DependenciesStale
    from frameflow.services.source_start import _check_voice_setup

    for engine in VoiceEngine:
        source = make_source_video(localization_settings=LocalizationSettings(voice=VoiceSettings(provider=engine.value), translation_profile=TranslationProfile(), fitting=FittingOptions()))
        with app_db.transaction() as tx:
            set_source_voice_engine(tx, source.id, engine)
            insert_provider_config_if_missing(tx, ProviderConfig(
                provider_id=engine.value, role="tts", adapter=f"{engine.value}_local",
                model=None, updated_at=tx.now_iso,
            ))
        with pytest.raises(DependenciesStale):
            _check_voice_setup(app_db.connection(), source)


@pytest.mark.parametrize("with_manual,current_engine,expected", [(False, "f5", True), (True, "vizip", False)])
def test_editor_notice_uses_ai_track_engine(app_db, project, make_source_video, make_artifact,
                                         with_manual, current_engine, expected):
    from frameflow.db.repositories.voice_tracks import record_voice_track
    from frameflow.domain.preset import (
        FittingOptions,
        LocalizationSettings,
        TranslationProfile,
        VoiceSettings,
    )
    from frameflow.domain.render import default_render_spec_value
    from frameflow.services.editor.state import compute_dependencies

    source = make_source_video(localization_settings=LocalizationSettings(
        voice=VoiceSettings(provider="vizip"), translation_profile=TranslationProfile(), fitting=FittingOptions()))
    ai = make_artifact(kind="voice_track", source_video_id=source.id, rel_path="voice/ai.wav", content=b"ai")
    manual = make_artifact(kind="voice_track", source_video_id=source.id, rel_path="voice/manual.wav", content=b"manual") if with_manual else None
    ts = ai.created_at
    with app_db.transaction() as tx:
        set_source_voice_engine(tx, source.id, VoiceEngine(current_engine))
        tx.conn.execute("INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,created_at,updated_at) VALUES('notice-run',?,?, 'c',1,'{}',1,'done','x',1,1,?,?)", (project.id, source.id, ts, ts))
        tx.conn.execute("INSERT INTO ai_speech_plans VALUES(?,1,1,'notice-run','[]',?)", (source.id, ts))
        tx.conn.execute("INSERT INTO ai_voice_tracks VALUES('notice-run',?,1,1,?,'[]','h','vizip')", (source.id, ai.id))
        if with_manual:
            record_voice_track(tx, source.id, manual.id, voice_engine="f5")
    deps = compute_dependencies(app_db.connection(), project=project, source=source, segments=[], render_spec=default_render_spec_value())
    assert deps.voice_track.engine_changed is expected
