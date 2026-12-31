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
from frameflow.domain.library import WatermarkSlot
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
        return self


class VoiceSettings(DomainModel):
    provider: str = "f5"
    model: str = "default"
    voice_id: str = "default"
    # Preset level: id of a row in the voices library (the chosen reference voice).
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
    # Ordered watermark list (design 7.7). None: a legacy preset, whose slots derive from
    # ``render_spec_defaults.watermarks`` (``domain.library.effective_watermark_slots``).
    watermark_slots: list[WatermarkSlot] | None = None
    # A subtitle style library item; its presentation fields win over
    # ``render_spec_defaults.subtitle_style``, whose position fields are kept.
    subtitle_style_id: UUIDStr | None = None

    @model_validator(mode="after")
    def one_watermark_source(self) -> Self:
        if self.watermark_slots is None:
            return self
        if self.render_spec_defaults.watermarks:
            raise ValueError(
                "A preset with watermark_slots keeps no render_spec_defaults.watermarks"
            )
        ids = [slot.slot_id for slot in self.watermark_slots]
        if len(ids) != len(set(ids)):
            raise ValueError("Watermark slot ids must be unique")
        return self


class Preset(PresetValue):
    id: UUIDStr
    revision: PositiveMs
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    is_default: bool = False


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
