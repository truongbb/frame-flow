"""M4 localization domain: provider configuration and translate/tts job inputs."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from frameflow.domain.types import DomainModel, Sha256Hex, UtcTimestamp, UUIDStr
from frameflow.domain.voice_engine import VoiceEngineField


class ProviderRole(StrEnum):
    translation = "translation"
    tts = "tts"


ProviderRoleField = Annotated[ProviderRole, Field(strict=False)]


class ProviderConfig(DomainModel):
    """Non-secret provider settings; the key lives in the OS keychain (R10)."""

    provider_id: str
    role: ProviderRoleField
    adapter: str
    model: str | None
    options: dict[str, str] = Field(default_factory=dict)
    updated_at: UtcTimestamp


DEFAULT_MODEL_SENTINEL = "default"

# Free local providers seeded at startup by ID (never overwriting an existing row).
DEFAULT_TRANSLATION_PROVIDER_ID = "ollama"
DEFAULT_TTS_PROVIDER_ID = "f5"
# The pre-local default that never resolved to a provider row (R3 legacy placeholder).
LEGACY_PROVIDER_PLACEHOLDER = "local"


def default_provider_id(role: ProviderRole) -> str:
    return (
        DEFAULT_TRANSLATION_PROVIDER_ID
        if role == ProviderRole.translation
        else DEFAULT_TTS_PROVIDER_ID
    )


def effective_model(selected: str | None, config_model: str | None) -> str | None:
    """A source/preset model selection wins over the provider-level default model."""
    if selected and selected != DEFAULT_MODEL_SENTINEL:
        return selected
    return config_model


class SegmentRef(DomainModel):
    segment_id: UUIDStr
    content_hash: Sha256Hex


class LocalizationJobInput(DomainModel):
    """Stored in jobs.input_json through set_job_input / get_job_input (R3)."""

    voice_engine: VoiceEngineField | None = None
    kind: Literal["translate", "tts"]
    source_video_id: UUIDStr
    scope: Literal["explicit", "auto"]
    segment_refs: list[SegmentRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.scope == "auto" and self.segment_refs:
            raise ValueError("Auto scope carries no segment references")
        return self
