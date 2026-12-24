"""Voice-clone engines: identity, labels, adapters and the settings switch."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field

from frameflow.domain.preset import VoiceSettings
from frameflow.media.models.catalog import F5_MODEL_ID, VIENEU_MODEL_ID, VIZIP_MODEL_ID


class VoiceEngine(StrEnum):
    vizip = "vizip"
    f5 = "f5"
    vieneu = "vieneu"


VoiceEngineField = Annotated[VoiceEngine, Field(strict=False)]

DEFAULT_VOICE_ENGINE = VoiceEngine.vizip
ENGINE_ORDER = (VoiceEngine.vizip, VoiceEngine.f5, VoiceEngine.vieneu)
ENGINE_LABELS: dict[VoiceEngine, str] = {
    VoiceEngine.vizip: "ViZipVoice",
    VoiceEngine.f5: "F5",
    VoiceEngine.vieneu: "VieNeu-TTS",
}
ENGINE_ADAPTERS: dict[VoiceEngine, str] = {
    VoiceEngine.vizip: "vizip_local",
    VoiceEngine.f5: "f5_local",
    VoiceEngine.vieneu: "vieneu_local",
}
ENGINE_MODEL_IDS: dict[VoiceEngine, str] = {
    VoiceEngine.vizip: VIZIP_MODEL_ID,
    VoiceEngine.f5: F5_MODEL_ID,
    VoiceEngine.vieneu: VIENEU_MODEL_ID,
}
ENGINE_SUPPORTS_SEED: dict[VoiceEngine, bool] = {
    VoiceEngine.vizip: True,
    VoiceEngine.f5: False,
    VoiceEngine.vieneu: True,
}

CLONE_PROVIDER_IDS: frozenset[str] = frozenset(e.value for e in VoiceEngine)
CLONE_ADAPTERS: frozenset[str] = frozenset(ENGINE_ADAPTERS.values())


def is_clone_provider(provider_id: str) -> bool:
    return provider_id in CLONE_PROVIDER_IDS


def is_clone_adapter(adapter: str) -> bool:
    return adapter in CLONE_ADAPTERS


def apply_voice_engine(voice: VoiceSettings, engine: VoiceEngine) -> VoiceSettings:
    """Switch a clone voice to `engine`; other providers and a matching engine pass through."""
    if not is_clone_provider(voice.provider) or voice.provider == engine.value:
        return voice
    return voice.model_copy(
        update={"provider": engine.value, "model": "default", "voice_id": "default"}
    )


def not_installed_message(engine: VoiceEngine) -> str:
    return f"{ENGINE_LABELS[engine]} is not installed. Open Models to install it"
