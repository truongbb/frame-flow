from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, PrivateAttr, model_validator

from frameflow.domain.enums import (
    CropPreset,
    CropPresetField,
    MaskModeField,
    MusicMode,
    MusicModeField,
    WatermarkKindField,
)
from frameflow.domain.types import (
    DomainModel,
    Ms,
    NormalizedRect,
    PositiveMs,
    Sha256Hex,
    UtcTimestamp,
    UUIDStr,
)

Color = Annotated[str, Field(pattern=r"^#[0-9A-F]{8}$")]


class SubtitleStyle(DomainModel):
    font_artifact_id: UUIDStr | None = None
    font_family: str = "Noto Sans"
    font_size_px: Annotated[int, Field(ge=8, le=200)] = 48
    primary_color: Color = "#FFFFFFFF"
    background_rgba: Color | None = None
    outline_color: Color = "#000000FF"
    outline_px: Annotated[float, Field(ge=0)] = 3.0
    shadow_px: Annotated[float, Field(ge=0)] = 0.0
    alignment: Annotated[int, Field(ge=1, le=9)] = 2
    margin_left_px: Ms = 40
    margin_right_px: Ms = 40
    margin_vertical_px: Ms = 60


class Mask(DomainModel):
    id: UUIDStr
    rect: NormalizedRect
    mode: MaskModeField
    blur_radius: Annotated[int, Field(ge=1, le=100)] | None = None
    fill_rgba: Color | None = None
    enabled: bool = True

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.mode == "blur" and (self.blur_radius is None or self.fill_rgba is not None):
            raise ValueError("Blur needs radius only")
        if self.mode == "solid" and (self.fill_rgba is None or self.blur_radius is not None):
            raise ValueError("Solid needs color only")
        return self


class Watermark(DomainModel):
    id: UUIDStr
    kind: WatermarkKindField
    text: str | None = None
    image_artifact_id: UUIDStr | None = None
    rect: NormalizedRect
    opacity: Annotated[float, Field(ge=0, le=1)] = 1.0
    enabled: bool = True

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.kind == "text" and (not self.text or self.image_artifact_id is not None):
            raise ValueError("Text watermark needs text only")
        if self.kind == "image" and (self.image_artifact_id is None or self.text is not None):
            raise ValueError("Image watermark needs image only")
        return self


class Transform(DomainModel):
    crop_preset: CropPresetField = CropPreset.original
    crop_rect: NormalizedRect | None = None
    target_width: Annotated[int, Field(ge=16, le=4096, multiple_of=2)] | None = None
    target_height: Annotated[int, Field(ge=16, le=4096, multiple_of=2)] | None = None
    mirror: bool = False
    speed: Annotated[float, Field(ge=0.5, le=2.0)] = 1.0

    @model_validator(mode="after")
    def valid(self) -> Self:
        if (self.target_width is None) != (self.target_height is None):
            raise ValueError("Dimensions must be paired")
        if self.crop_preset == "custom" and self.crop_rect is None:
            raise ValueError("Custom crop needs rect")
        return self


class AudioMix(DomainModel):
    original_volume: Annotated[float, Field(ge=0, le=2)] = 1.0
    voice_volume: Annotated[float, Field(ge=0, le=2)] = 1.0
    music_mode: MusicModeField = MusicMode.original
    vocals_volume: Annotated[float, Field(ge=0, le=1)] = 0.15


class OutputSettings(DomainModel):
    container: Literal["mp4"] = "mp4"
    video_codec: str = "h264"
    audio_codec: str = "aac"
    video_bitrate_kbps: PositiveMs | None = None
    quality_preset: Literal["fast", "balanced", "quality"] = "balanced"


class RenderSpecValue(DomainModel):
    subtitle_style: SubtitleStyle = Field(default_factory=SubtitleStyle)
    subtitle_box: NormalizedRect | None = None
    subtitle_box_mask_id: UUIDStr | None = None
    masks: list[Mask] = Field(default_factory=list)
    watermarks: list[Watermark] = Field(default_factory=list)
    transform: Transform = Field(default_factory=Transform)
    audio: AudioMix = Field(default_factory=AudioMix)
    output: OutputSettings = Field(default_factory=OutputSettings)


def default_render_spec_value() -> RenderSpecValue:
    return RenderSpecValue()


class RenderSpec(DomainModel):
    id: UUIDStr
    source_video_id: UUIDStr
    revision: PositiveMs
    value: RenderSpecValue
    updated_at: UtcTimestamp


class SnapshotSegment(DomainModel):
    id: UUIDStr
    ordinal: Ms
    start_ms: Ms
    end_ms: PositiveMs
    source_text: str
    translated_text: str | None
    voice_enabled: bool
    content_hash: Sha256Hex


class PinnedArtifact(DomainModel):
    artifact_id: UUIDStr
    sha256: Sha256Hex


class RenderSnapshotBody(DomainModel):
    schema_version: Literal[1] = 1
    project_id: UUIDStr
    source_video_id: UUIDStr
    source_artifact: PinnedArtifact
    extraction_id: UUIDStr
    extraction_config_revision: PositiveMs
    editor_revision: PositiveMs
    segments: list[SnapshotSegment]
    render_spec_revision: PositiveMs
    render_spec: RenderSpecValue
    voice_artifacts: list[PinnedArtifact]
    voice_track: PinnedArtifact | None
    assets: list[PinnedArtifact]
    separation: list[PinnedArtifact]
    renderer: dict[str, str]


class RenderSnapshot(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    source_video_id: UUIDStr
    schema_version: Literal[1]
    body: RenderSnapshotBody
    canonical_sha256: Sha256Hex
    created_at: UtcTimestamp
    _canonical_bytes: bytes | None = PrivateAttr(default=None)

    @property
    def canonical_bytes(self) -> bytes:
        if self._canonical_bytes is None:
            from frameflow.domain.hashing import canonical_json

            return canonical_json(self.body)
        return self._canonical_bytes
