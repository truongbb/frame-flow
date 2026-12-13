"""Provider protocols and request/response models shared by every adapter."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol

from pydantic import Field

from frameflow.domain.hashing import sha256_json
from frameflow.domain.localization import ProviderRoleField
from frameflow.domain.types import DomainModel, Sha256Hex, UUIDStr


class GlossaryEntry(DomainModel):
    source: str
    target: str


class ContextLine(DomainModel):
    source_text: str


class TranslationItem(DomainModel):
    segment_id: UUIDStr
    source_text: str
    target_syllables: Annotated[int, Field(ge=1)]
    current_translation: str | None = None  # set only for mode="shorten"


class TranslationRequest(DomainModel):
    provider_id: str
    adapter: str
    model: str | None
    options: dict[str, str]
    prompt_revision: int
    source_language: Literal["zh"] = "zh"
    target_language: Literal["vi"] = "vi"
    mode: Literal["translate", "shorten"]
    glossary: list[GlossaryEntry]  # sorted by source
    context_before: list[ContextLine]
    items: list[TranslationItem]
    context_after: list[ContextLine]

    def request_hash(self) -> str:
        """Cache identity of the complete semantic request."""
        return sha256_json(self.model_dump(mode="json"))


class TranslatedItem(DomainModel):
    segment_id: str
    text: str


class TranslationResponse(DomainModel):
    items: list[TranslatedItem]
    body_sha256: Sha256Hex
    model_reported: str | None


class TTSRequest(DomainModel):
    provider_id: str
    adapter: str
    model: str | None
    options: dict[str, str]
    voice_id: str
    language: Literal["vi-VN"] = "vi-VN"
    text: str


class TTSAudio(DomainModel):
    data: bytes
    container: Literal["wav", "mp3", "ogg"]
    body_sha256: Sha256Hex


class VoiceOption(DomainModel):
    voice_id: str
    label: str
    gender: str | None


class AdapterCapabilities(DomainModel):
    role: ProviderRoleField
    billing_unit: str
    supports_idempotency_key: bool
    option_keys: list[str]
    default_model: str | None
    voices: list[VoiceOption]
    max_segments_per_request: int | None


class Translator(Protocol):
    capabilities: AdapterCapabilities

    def billing_units(self, request: TranslationRequest) -> float:
        """Conservative upper bound in the adapter's billing unit."""
        ...

    def translate(
        self, request: TranslationRequest, *, idempotency_key: str | None
    ) -> TranslationResponse: ...


class TTSProvider(Protocol):
    capabilities: AdapterCapabilities

    def billing_units(self, request: TTSRequest) -> float: ...

    def synthesize(self, request: TTSRequest, *, idempotency_key: str | None) -> TTSAudio: ...
