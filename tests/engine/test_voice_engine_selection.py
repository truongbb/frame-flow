"""Engine selection: migration pin, Settings default, per-video override, status API."""

from __future__ import annotations

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.db.repositories.localization import insert_provider_config_if_missing
from frameflow.db.repositories.workflow import (
    effective_voice_engine,
    get_source_voice_engine,
    get_workflow_settings,
    put_workflow_settings,
    set_source_voice_engine,
)
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.domain.preset import (
    FittingOptions,
    LocalizationSettings,
    TranslationProfile,
    VoiceSettings,
)
from frameflow.domain.voice_engine import VoiceEngine
from frameflow.domain.workflow import WorkflowSettings
from frameflow.errors import ErrorCode, NotFound
from frameflow.media.localization.voice_engine import (
    effective_localization_settings,
    voice_engine_statuses,
)
from frameflow.providers.base import AdapterCapabilities, ProviderAvailability
from frameflow.providers.registry import AdapterSpec, ProviderRegistry
from frameflow.providers.runtime import LocalizationRuntime, configure_localization_runtime

TS = "2026-12-11T08:00:00.000Z"


def test_migration_pins_existing_sources_to_f5(tmp_path):
    db = Database(tmp_path / "v16.db")
    assert migrate(db, target=16) == 16
    c = db.connection()
    c.execute("INSERT INTO projects VALUES('p1','P','/p1',?,?,1)", (TS, TS))
    c.execute(
        "INSERT INTO source_videos(id,project_id,platform,source_ref,source_status,"
        "editor_revision,created_at,updated_at) VALUES('s1','p1','local','x','downloaded',1,?,?)",
        (TS, TS),
    )
    c.execute(
        "INSERT INTO artifacts(id,project_id,source_video_id,kind,path,sha256,size_bytes,"
        "producer_step,producer_config_hash,created_at) "
        "VALUES('a1','p1','s1','voice_track','t.wav','h',1,'tts','c',?)",
        (TS,),
    )
    c.execute("INSERT INTO source_voice_tracks VALUES('s1','a1',0,?)", (TS,))
    c.execute(
        "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
        "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,"
        "created_at,updated_at) VALUES('r1','p1','s1','c',1,'{}',1,'done','x',1,1,?,?)",
        (TS, TS),
    )
    c.execute("INSERT INTO ai_voice_tracks VALUES('r1','s1',1,1,'a1','[]','h')")
    c.commit()
    assert migrate(db) == SCHEMA_VERSION
    c = db.connection()
    assert c.execute("SELECT voice_engine FROM source_videos").fetchone()[0] == "f5"
    assert c.execute("SELECT voice_engine FROM source_voice_tracks").fetchone()[0] == "f5"
    assert c.execute("SELECT voice_engine FROM ai_voice_tracks").fetchone()[0] == "f5"
    assert c.execute("SELECT voice_engine FROM ai_runs").fetchone()[0] is None
    db.close()


def test_new_source_follows_settings_and_override_wins(app_db, make_source_video):
    s = make_source_video()
    conn = app_db.connection()
    assert get_source_voice_engine(conn, s.id) is None
    assert effective_voice_engine(conn, s.id) is VoiceEngine.vizip
    with app_db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(voice_engine="vieneu"))
    assert effective_voice_engine(conn, s.id) is VoiceEngine.vieneu
    with app_db.transaction() as tx:
        set_source_voice_engine(tx, s.id, VoiceEngine.f5)
    assert effective_voice_engine(conn, s.id) is VoiceEngine.f5
    with app_db.transaction() as tx:
        set_source_voice_engine(tx, s.id, None)
    assert effective_voice_engine(conn, s.id) is VoiceEngine.vieneu
    with pytest.raises(NotFound), app_db.transaction() as tx:
        set_source_voice_engine(tx, "missing", VoiceEngine.f5)


def test_old_workflow_settings_json_reads_as_vizip(app_db):
    old = '{"default_mode":"manual","ai_connection_id":null,"max_turns":40,"max_repairs":5}'
    with app_db.transaction() as tx:
        tx.conn.execute("INSERT INTO workflow_settings VALUES(1,?,?)", (old, tx.now_iso))
    assert get_workflow_settings(app_db.connection()).voice_engine is VoiceEngine.vizip


def _settings(provider: str) -> LocalizationSettings:
    return LocalizationSettings(
        voice=VoiceSettings(provider=provider, model="m", voice_id="v"),
        translation_profile=TranslationProfile(),
        fitting=FittingOptions(),
    )


def test_effective_settings_replace_only_clone_providers(app_db, make_source_video):
    clone = make_source_video(localization_settings=_settings("f5"))
    azure = make_source_video(localization_settings=_settings("azure"))
    none = make_source_video()
    conn = app_db.connection()
    out = effective_localization_settings(conn, clone)
    assert (out.voice.provider, out.voice.model, out.voice.voice_id) == (
        "vizip",
        "default",
        "default",
    )
    forced = effective_localization_settings(conn, clone, engine=VoiceEngine.vieneu)
    assert forced.voice.provider == "vieneu"
    assert effective_localization_settings(conn, azure) == azure.localization_settings
    assert effective_localization_settings(conn, none) is None


def _tts_spec(adapter: str, availability) -> AdapterSpec:
    caps = AdapterCapabilities(
        role=ProviderRole.tts,
        billing_unit="none",
        supports_idempotency_key=False,
        option_keys=[],
        default_model=None,
        voices=[],
        max_segments_per_request=None,
        local=True,
        requires_key=False,
    )
    return AdapterSpec(
        adapter=adapter, capabilities=caps, build=lambda *_: None, availability=availability
    )


@pytest.fixture
def engine_runtime(app_db, keystore):
    """Fake adapters: ViZip model missing, F5 ready, VieNeu extra/platform missing."""
    registry = ProviderRegistry()
    registry.register(
        _tts_spec(
            "vizip_local",
            lambda c: ProviderAvailability(
                available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail="Install ViZipVoice"
            ),
        )
    )
    registry.register(_tts_spec("f5_local", lambda c: ProviderAvailability(available=True)))
    registry.register(
        _tts_spec(
            "vieneu_local",
            lambda c: ProviderAvailability(
                available=False,
                reason=ErrorCode.LOCAL_PROVIDER_UNAVAILABLE,
                detail="Needs Apple Silicon",
            ),
        )
    )
    configure_localization_runtime(
        LocalizationRuntime(registry=registry, keystore=keystore, audio=None)
    )
    with app_db.transaction() as tx:
        for engine, adapter, model in (
            ("vizip", "vizip_local", "vizip-model"),
            ("f5", "f5_local", "f5-model"),
            ("vieneu", "vieneu_local", "vieneu-model"),
        ):
            insert_provider_config_if_missing(
                tx,
                ProviderConfig(
                    provider_id=engine,
                    role=ProviderRole.tts,
                    adapter=adapter,
                    model=model,
                    options={},
                    updated_at=tx.now_iso,
                ),
            )
    yield
    configure_localization_runtime(None)


def test_status_maps_availability_reasons(app_db, engine_runtime):
    got = {e.engine.value: e for e in voice_engine_statuses(app_db.connection())}
    assert [e.engine for e in voice_engine_statuses(app_db.connection())] == [
        VoiceEngine.vizip,
        VoiceEngine.f5,
        VoiceEngine.vieneu,
    ]
    assert (got["vizip"].status, got["vizip"].detail) == ("not_installed", "Install ViZipVoice")
    assert (got["f5"].status, got["f5"].detail) == ("ready", None)
    assert (got["vieneu"].status, got["vieneu"].detail) == ("unavailable", "Needs Apple Silicon")
    assert (got["vizip"].label, got["vizip"].provider_id, got["vizip"].model_id) == (
        "ViZipVoice",
        "vizip",
        "vizip-model",
    )


def test_status_for_removed_provider_is_unavailable(app_db, engine_runtime):
    with app_db.transaction() as tx:
        tx.conn.execute("DELETE FROM provider_settings WHERE provider_id='vieneu'")
    vieneu = voice_engine_statuses(app_db.connection())[2]
    assert vieneu.status == "unavailable"
    assert vieneu.detail == "Provider vieneu was removed in Settings → Providers"


def test_voice_engine_api(api_client, project, project_headers, make_source_video, engine_runtime):
    s = make_source_video()
    r = api_client.get("/voice-engines").json()["engines"]
    assert [e["engine"] for e in r] == ["vizip", "f5", "vieneu"]
    assert r[0]["status"] == "not_installed"
    base = f"/sources/{s.id}"
    assert api_client.put(
        f"{base}/voice-engine", json={"voice_engine": None}, headers=project_headers
    ).json() == {"voice_engine": None, "effective_voice_engine": "vizip"}
    assert api_client.put(
        f"{base}/voice-engine", json={"voice_engine": "f5"}, headers=project_headers
    ).json() == {"voice_engine": "f5", "effective_voice_engine": "f5"}
    detail = api_client.get(base, headers=project_headers).json()
    assert (detail["voice_engine"], detail["effective_voice_engine"]) == ("f5", "f5")
    bad = api_client.put(
        f"{base}/voice-engine", json={"voice_engine": "nope"}, headers=project_headers
    )
    assert bad.status_code == 422


def test_voice_engine_put_rejects_foreign_project(
    api_client, make_project, make_source_video, project_headers
):
    other = make_project()
    s = make_source_video(project_id=other.id)
    r = api_client.put(
        f"/sources/{s.id}/voice-engine", json={"voice_engine": "f5"}, headers=project_headers
    )
    assert r.status_code == 404


def test_workflow_settings_default_engine_is_vizip(api_client):
    assert api_client.get("/settings/workflow").json()["voice_engine"] == "vizip"
    saved = api_client.put(
        "/settings/workflow",
        json={
            "ai_connection_id": None,
            "max_turns": 40,
            "max_repairs": 5,
            "voice_engine": "vieneu",
        },
    ).json()
    assert saved["voice_engine"] == "vieneu"
