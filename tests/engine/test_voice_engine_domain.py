from frameflow.domain.preset import VoiceSettings
from frameflow.domain.voice_engine import (
    CLONE_ADAPTERS,
    DEFAULT_VOICE_ENGINE,
    ENGINE_ADAPTERS,
    ENGINE_LABELS,
    ENGINE_MODEL_IDS,
    ENGINE_ORDER,
    ENGINE_SUPPORTS_SEED,
    VoiceEngine,
    apply_voice_engine,
    is_clone_adapter,
    is_clone_provider,
    not_installed_message,
)


def test_apply_voice_engine_switches_only_clone_providers():
    base = VoiceSettings(provider="f5", model="f5-tts-vi-vivoice", voice_id="reference")
    switched = apply_voice_engine(base, VoiceEngine.vizip)
    assert (switched.provider, switched.model, switched.voice_id) == ("vizip", "default", "default")
    assert apply_voice_engine(base, VoiceEngine.f5) is base
    azure = VoiceSettings(provider="azure", voice_id="vi-VN-HoaiMyNeural")
    assert apply_voice_engine(azure, VoiceEngine.vieneu) is azure


def test_apply_voice_engine_keeps_reference_fields():
    base = VoiceSettings(
        provider="f5",
        reference_artifact_id="11111111-1111-4111-8111-111111111111",
        reference_sha256="a" * 64,
        reference_text="xin chào",
    )
    switched = apply_voice_engine(base, VoiceEngine.vieneu)
    assert switched.provider == "vieneu"
    assert switched.reference_artifact_id == base.reference_artifact_id
    assert switched.reference_sha256 == base.reference_sha256
    assert switched.reference_text == base.reference_text


def test_engine_tables_cover_every_engine():
    assert DEFAULT_VOICE_ENGINE is VoiceEngine.vizip
    assert [ENGINE_LABELS[e] for e in ENGINE_ORDER] == ["ViZipVoice", "F5", "VieNeu-TTS"]
    assert CLONE_ADAPTERS == {"vizip_local", "f5_local", "vieneu_local"}
    assert (
        not_installed_message(VoiceEngine.vizip)
        == "ViZipVoice is not installed. Open Models to install it"
    )
    for table in (ENGINE_LABELS, ENGINE_ADAPTERS, ENGINE_MODEL_IDS, ENGINE_SUPPORTS_SEED):
        assert set(table) == set(VoiceEngine)
    assert ENGINE_SUPPORTS_SEED == {
        VoiceEngine.vizip: True,
        VoiceEngine.f5: False,
        VoiceEngine.vieneu: True,
    }
    assert is_clone_provider("vieneu") and not is_clone_provider("azure")
    assert is_clone_adapter("f5_local") and not is_clone_adapter("azure")
