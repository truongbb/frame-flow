from __future__ import annotations

import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import VoiceSettings
from frameflow.domain.types import new_id
from frameflow.media.localization.fitting import raw_tts_key
from frameflow.media.tts_local import identity
from frameflow.providers.base import TTSRequest
from pydantic import ValidationError


def _cfg(provider: str, adapter: str, **options) -> ProviderConfig:
    return ProviderConfig(
        provider_id=provider,
        role="tts",
        adapter=adapter,
        model=None,
        options=options,
        updated_at="2026-12-20T00:00:00.000Z",
    )


F5 = _cfg("f5", "f5_local")
VIZIP = _cfg("vizip", "vizip_local")
VIENEU = _cfg("vieneu", "vieneu_local")
VOICE = VoiceSettings(
    provider="vizip",
    reference_artifact_id=new_id(),
    reference_sha256="a" * 64,
    reference_text="Xin chào",
)


def test_f5_key_ignores_seed_variant():
    assert raw_tts_key(text="x", config=F5, voice=VOICE, seed_variant=3) == raw_tts_key(
        text="x", config=F5, voice=VOICE
    )
    assert identity.engine_seed("f5_local", 3) is None
    assert identity.synthesis_identity(F5, VOICE, seed_variant=3)["seed"] == identity.SEED


def test_vizip_key_changes_with_seed_variant_and_provider():
    a = raw_tts_key(text="x", config=VIZIP, voice=VOICE)
    b = raw_tts_key(text="x", config=VIZIP, voice=VOICE, seed_variant=1)
    assert a != b
    assert a != raw_tts_key(text="x", config=F5, voice=VOICE)
    assert identity.synthesis_identity(VIZIP, VOICE, seed_variant=1)["seed"] == 667


def test_vizip_identity_shape():
    ident = identity.synthesis_identity(VIZIP, VOICE)
    assert ident is not None
    assert set(ident) == {
        "adapter",
        "recipe_version",
        "model",
        "model_id",
        "reference_sha256",
        "reference_text",
        "options",
        "seed",
    }
    assert ident["seed"] == identity.VIZIP_BASE_SEED == 666
    assert ident["options"] == {"speed": identity.VIZIP_DEFAULT_SPEED}
    assert ident["model"]["model_id"] == ident["model_id"]
    assert ident["model"]["files"]


def test_vieneu_identity_shape_and_seed():
    ident = identity.synthesis_identity(VIENEU, VOICE, seed_variant=2)
    assert ident is not None
    assert "reference_text" not in ident
    assert ident["options"] == {}
    assert ident["seed"] == 44
    assert identity.engine_seed("vieneu_local", 0) == identity.VIENEU_BASE_SEED == 42


def test_vieneu_key_ignores_transcript():
    other = VOICE.model_copy(update={"reference_text": "khác"})
    assert raw_tts_key(text="x", config=VIENEU, voice=VOICE) == raw_tts_key(
        text="x", config=VIENEU, voice=other
    )


def test_vizip_key_follows_transcript():
    other = VOICE.model_copy(update={"reference_text": "khác"})
    assert raw_tts_key(text="x", config=VIZIP, voice=VOICE) != raw_tts_key(
        text="x", config=VIZIP, voice=other
    )


def test_vizip_speed_validation():
    assert identity.validate_vizip_options({"speed": "1.6"}) == {
        "speed": ["Must be a number from 0.5 to 1.5"]
    }
    assert identity.validate_vizip_options({"speed": "abc"}) != {}
    assert identity.validate_vizip_options({"speed": "1.2"}) == {}
    assert identity.validate_vizip_options({}) == {}
    assert identity.vizip_speed({}) == 1.0
    assert identity.vizip_speed({"speed": "0.5"}) == 0.5


def test_unknown_adapter_has_no_identity_or_seed():
    paid = _cfg("elevenlabs", "elevenlabs")
    assert identity.synthesis_identity(paid, VOICE, seed_variant=5) is None
    assert identity.engine_seed("elevenlabs", 5) is None


def test_tts_request_seed_variant_bounds():
    base = {
        "provider_id": "vizip",
        "adapter": "vizip_local",
        "model": None,
        "options": {},
        "voice_id": "reference",
        "text": "x",
    }
    assert TTSRequest(**base).seed_variant == 0
    assert TTSRequest(**base, seed_variant=99).seed_variant == 99
    for bad in (-1, 100):
        with pytest.raises(ValidationError):
            TTSRequest(**base, seed_variant=bad)
