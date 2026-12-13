from __future__ import annotations

from typing import Annotated, Self

from pydantic import Field, model_validator

from frameflow.domain.enums import (
    AutoRunUntil,
    AutoRunUntilField,
    ExtractionMode,
    ExtractionModeField,
    PresetAssetKindField,
    SeparationPolicy,
    SeparationPolicyField,
)
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.types import (
    DomainModel,
    Ms,
    NormalizedRect,
    PositiveMs,
    RelPath,
    Sha256Hex,
    UtcTimestamp,
    UUIDStr,
)


class ExtractionDefaults(DomainModel):
    mode: ExtractionModeField = ExtractionMode.embedded
    region: NormalizedRect | None = None
    sample_fps: Annotated[float, Field(ge=0.5, le=5)] = 2.0
    ocr_merge_gap_ms: Ms = 750
    asr_model_id: str | None = None
    ocr_model_id: str | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.mode in ("ocr", "hybrid") and self.region is None:
            raise ValueError("OCR requires region")
        return self


class VoiceSettings(DomainModel):
    provider: str = "f5"
    model: str = "default"
    voice_id: str = "default"
    # Preset level: the uploaded reference voice (a voice_reference preset asset).
    reference_asset_id: UUIDStr | None = None
    # Source level (frozen at batch intake): the project copy, its hash and its transcript.
    reference_artifact_id: UUIDStr | None = None
    reference_sha256: Sha256Hex | None = None
    reference_text: Annotated[str, Field(min_length=1, max_length=500)] | None = None

    @model_validator(mode="after")
    def reference_complete(self) -> Self:
        frozen = (self.reference_artifact_id, self.reference_sha256, self.reference_text)
        if any(v is not None for v in frozen) and any(v is None for v in frozen):
            raise ValueError("A frozen reference voice needs its artifact, hash and transcript")
        return self


class TranslationProfile(DomainModel):
    provider: str = "ollama"
    model: str = "default"
    prompt_revision: PositiveMs = 1
    glossary: dict[str, str] = Field(default_factory=dict)
    # M4: Vietnamese syllables per second for the translation length budget (heuristic).
    speaking_rate_sps: Annotated[float, Field(ge=2.0, le=8.0, allow_inf_nan=False)] = 4.5


class FittingOptions(DomainModel):
    max_speed: Annotated[float, Field(ge=1, le=1.5)] = 1.2
    allow_gap_borrow: bool = True
    auto_shorten: bool = True


class LocalizationSettings(DomainModel):
    voice: VoiceSettings
    translation_profile: TranslationProfile
    fitting: FittingOptions


class PresetValue(DomainModel):
    name: str = "Default"
    extraction_defaults: ExtractionDefaults = Field(default_factory=ExtractionDefaults)
    render_spec_defaults: RenderSpecValue = Field(default_factory=RenderSpecValue)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    translation_profile: TranslationProfile = Field(default_factory=TranslationProfile)
    fitting: FittingOptions = Field(default_factory=FittingOptions)
    separation: SeparationPolicyField = SeparationPolicy.off
    auto_run_until: AutoRunUntilField = AutoRunUntil.preview_rendered


class Preset(PresetValue):
    id: UUIDStr
    revision: PositiveMs
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class PresetAsset(DomainModel):
    id: UUIDStr
    owner_preset_id: UUIDStr | None
    kind: PresetAssetKindField
    rel_path: RelPath
    sha256: Sha256Hex
    size_bytes: Ms
    created_at: UtcTimestamp
    # Required (1-500 characters) for voice_reference assets, null for every other kind.
    transcript: str | None = None


def default_preset_value() -> PresetValue:
    return PresetValue()
