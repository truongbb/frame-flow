"""Provider protocols and request/response models shared by every adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal, Protocol, runtime_checkable

from pydantic import Field

from frameflow.domain.hashing import sha256_json
from frameflow.domain.localization import ProviderRoleField
from frameflow.domain.types import DomainModel, Sha256Hex, UUIDStr

if TYPE_CHECKING:
    from frameflow.jobs.handlers import CancelToken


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
    # Local models only: the frozen content digest of the weights that must execute.
    model_digest: str | None = None

    def request_hash(self) -> str:
        """Cache identity of the complete semantic request."""
        data = self.model_dump(mode="json")
        if data["model_digest"] is None:
            del data["model_digest"]  # paid requests keep their historical hash
        return sha256_json(data)


class TranslatedItem(DomainModel):
    segment_id: str
    text: str


class TranslationResponse(DomainModel):
    items: list[TranslatedItem]
    body_sha256: Sha256Hex
    model_reported: str | None


class ReferenceVoice(DomainModel):
    """A frozen project reference voice (24 kHz mono PCM16 WAV) and its verbatim transcript."""

    path: str
    sha256: Sha256Hex
    transcript: str


class TTSRequest(DomainModel):
    provider_id: str
    adapter: str
    model: str | None
    options: dict[str, str]
    voice_id: str
    language: Literal["vi-VN"] = "vi-VN"
    text: str
    # Voice-cloning adapters only; resolved by the handler from the source's frozen settings.
    reference: ReferenceVoice | None = None
    # Seed-aware clone engines only (ViZipVoice, VieNeu): re-seed variant added to the base seed.
    seed_variant: Annotated[int, Field(ge=0, le=99)] = 0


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
    # What the adapter uses when an option is left empty; options without a fixed default are absent.
    option_defaults: dict[str, str] = Field(default_factory=dict)
    default_model: str | None
    voices: list[VoiceOption]
    max_segments_per_request: int | None
    # Local adapters never leave the machine (loopback at most) and never bill.
    local: bool = False
    requires_key: bool = True
    # Voice adapters that clone a user-supplied reference voice (with its transcript).
    requires_reference: bool = False


class ProviderAvailability(DomainModel):
    """Cheap readiness of a keyless local adapter (never imports torch on an API thread)."""

    available: bool
    reason: str | None = None  # stable code such as LOCAL_PROVIDER_UNAVAILABLE
    detail: str | None = None


class Translator(Protocol):
    capabilities: AdapterCapabilities

    def billing_units(self, request: TranslationRequest) -> float:
        """Conservative upper bound in the adapter's billing unit."""
        ...

    def translate(
        self, request: TranslationRequest, *, idempotency_key: str | None
    ) -> TranslationResponse: ...


@runtime_checkable
class JobPinnedModel(Protocol):
    """A local daemon model pinned to one job's frozen digest for every call (R2-5)."""

    def bind_job(self, job_id: str, model: str, digest: str) -> None: ...

    def release_job(self, job_id: str) -> None: ...


class TTSProvider(Protocol):
    capabilities: AdapterCapabilities

    def billing_units(self, request: TTSRequest) -> float: ...

    def synthesize(
        self,
        request: TTSRequest,
        *,
        idempotency_key: str | None,
        cancel: CancelToken | None = None,
    ) -> TTSAudio:
        """Paid adapters ignore ``cancel``; local adapters check it between chunks (R2-7)."""
        ...
