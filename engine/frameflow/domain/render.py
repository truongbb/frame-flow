from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from itertools import accumulate
from typing import Annotated, Literal, Self

from pydantic import Field, PrivateAttr, model_validator

from frameflow.domain.enums import (
    CropPreset,
    CropPresetField,
    MaskMode,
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
    new_id,
)

Color = Annotated[str, Field(pattern=r"^#[0-9A-F]{8}$")]


class SubtitleStyle(DomainModel):
    font_artifact_id: UUIDStr | None = None
    font_family: str = "Noto Sans"
    font_size_px: Annotated[int, Field(ge=8, le=200)] = 48
    # CSS-style weight: 100 thin ... 400 regular ... 700 bold ... 900 black, in steps of 100.
    font_weight: Annotated[int, Field(ge=100, le=900, multiple_of=100)] = 400
    primary_color: Color = "#FFFFFFFF"
    background_rgba: Color | None = None
    # A second colour turns the background into a gradient from ``background_rgba`` to it.
    background_end_rgba: Color | None = None
    background_direction: Literal["horizontal", "vertical"] = "horizontal"
    # Corners of the background box: "rounded" uses ``background_radius_px`` (output-video
    # pixels, like ``font_size_px``), "pill" rounds by half the box's height.
    background_shape: Literal["square", "rounded", "pill"] = "square"
    background_radius_px: Annotated[int, Field(ge=0, le=200)] = 12
    outline_color: Color = "#000000FF"
    outline_px: Annotated[float, Field(ge=0)] = 3.0
    shadow_px: Annotated[float, Field(ge=0)] = 0.0
    alignment: Annotated[int, Field(ge=1, le=9)] = 2
    margin_left_px: Ms = 40
    margin_right_px: Ms = 40
    margin_vertical_px: Ms = 60


class MaskKeyframe(DomainModel):
    start_ms: Ms
    end_ms: PositiveMs
    rect: NormalizedRect
    # Height of one line of the caption's glyphs, as a fraction of the frame height. Set on
    # every keyframe OCR detects (whose start already includes one sample of lead time and
    # whose rect is the caption's own). None: a keyframe saved before, whose rect may be the
    # whole subtitle box and whose start has no lead.
    glyph_height: Annotated[float, Field(gt=0, le=1)] | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("Mask interval must have positive duration")
        return self


class Mask(DomainModel):
    id: UUIDStr
    rect: NormalizedRect
    mode: MaskModeField
    blur_radius: Annotated[int, Field(ge=1, le=100)] | None = None
    fill_rgba: Color | None = None
    enabled: bool = True
    keyframes: Annotated[list[MaskKeyframe], Field(max_length=10000)] = Field(default_factory=list)
    # On the subtitle cover only (``subtitle_cover`` "follow"): where each original caption is.
    # Each is covered there, and its Vietnamese line is shown there, instead of in the box.
    captions: Annotated[list[MaskKeyframe], Field(max_length=10000)] = Field(default_factory=list)
    # "ai": added by an AI run's layout tool, so the next layout call replaces it.
    # None: the user's or a preset's mask, never removed by the AI.
    origin: Literal["ai"] | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if any(a.end_ms > b.start_ms for a, b in zip(self.keyframes, self.keyframes[1:])):
            raise ValueError("Mask intervals must be ordered and non-overlapping")
        if self.mode == "blur" and (self.blur_radius is None or self.fill_rgba is not None):
            raise ValueError("Blur needs radius only")
        if self.mode == "solid" and (self.fill_rgba is None or self.blur_radius is not None):
            raise ValueError("Solid needs color only")
        return self


WatermarkAnchor = Literal[
    "top_left",
    "top_center",
    "top_right",
    "middle_left",
    "center",
    "middle_right",
    "bottom_left",
    "bottom_center",
    "bottom_right",
]
Percent = Annotated[float, Field(allow_inf_nan=False)]


class WatermarkPlacement(DomainModel):
    """Where a watermark sits, relative to the full output frame (padding included).

    Margins and ``width_pct`` are percent (0-100) of the output width (x) and height (y).
    ``width_pct`` applies to images only; a text box is sized from the font metrics. The rect is
    computed by ``media.render.watermark_placement.resolve_watermark_rect`` (and its UI mirror).
    """

    mode: Literal["anchor"] = "anchor"
    anchor: WatermarkAnchor = "bottom_right"
    margin_x_pct: Annotated[Percent, Field(ge=0, le=50)] = 3.0
    margin_y_pct: Annotated[Percent, Field(ge=0, le=50)] = 3.0
    width_pct: Annotated[Percent, Field(ge=1, le=100)] = 15.0


class Watermark(DomainModel):
    id: UUIDStr
    kind: WatermarkKindField
    text: str | None = None
    image_artifact_id: UUIDStr | None = None
    rect: NormalizedRect
    opacity: Annotated[float, Field(ge=0, le=1)] = 1.0
    font_artifact_id: UUIDStr | None = None
    # None preserves the sizing of older saved watermarks (80% of box height).
    font_size_px: Annotated[int, Field(ge=8, le=200)] | None = None
    font_color: Color | None = None
    outline_color: Color | None = None
    outline_px: Annotated[float, Field(ge=0, le=20)] | None = None
    enabled: bool = True
    # Set: the rect is resolved from this placement for each output size, and ``rect`` holds
    # only the last resolved value. None: ``rect`` is the watermark's position (legacy, free).
    placement: WatermarkPlacement | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.kind == "text" and (not self.text or self.image_artifact_id is not None):
            raise ValueError("Text watermark needs text only")
        if self.kind == "image" and (self.image_artifact_id is None or self.text is not None):
            raise ValueError("Image watermark needs image only")
        if self.kind == "text" and self.placement is not None and self.font_size_px is None:
            raise ValueError("A placed text watermark needs font_size_px")
        return self


MIN_TRIM_MS = 500


class Transform(DomainModel):
    crop_preset: CropPresetField = CropPreset.original
    crop_rect: NormalizedRect | None = None
    target_width: Annotated[int, Field(ge=16, le=4096, multiple_of=2)] | None = None
    target_height: Annotated[int, Field(ge=16, le=4096, multiple_of=2)] | None = None
    mirror: bool = False
    speed: Annotated[float, Field(ge=0.5, le=2.0)] = 1.0
    # Above 1 the picture fills more than the frame (its edges are cut); below 1 more of the source
    # shows, with black where the source ends. The frame's own size never changes.
    zoom: Annotated[float, Field(ge=0.25, le=4.0)] = 1.0
    # The part of the source that is kept, in source time. No end: up to the end of the video.
    trim_start_ms: Ms = 0
    trim_end_ms: PositiveMs | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.trim_end_ms is not None and self.trim_end_ms - self.trim_start_ms < MIN_TRIM_MS:
            raise ValueError("The kept part of the video is too short")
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
    # Added music, looped under the whole output at its own speed. A project asset.
    music_artifact_id: UUIDStr | None = None
    music_name: Annotated[str, Field(max_length=200)] | None = None
    music_volume: Annotated[float, Field(ge=0, le=2)] = 0.3


class OutputSettings(DomainModel):
    container: Literal["mp4"] = "mp4"
    video_codec: str = "h264"
    audio_codec: str = "aac"
    video_bitrate_kbps: PositiveMs | None = None
    quality_preset: Literal["fast", "balanced", "quality"] = "balanced"


class SubtitleRegion(DomainModel):
    id: str
    # "label": an on-screen character name or introduction card (name, age, relation). It is
    # translated and shown in its own style, but never voiced.
    kind: Literal["dialogue", "label"]
    rect: NormalizedRect
    mask_id: UUIDStr | None = None
    style: SubtitleStyle | None = None
    enabled: bool = True
    voice: bool = False

    @model_validator(mode="before")
    @classmethod
    def names_are_never_voiced(cls, data: object) -> object:
        # Older setups could switch voice on for a label region; a name card is never spoken.
        if isinstance(data, dict) and data.get("kind") == "label" and data.get("voice"):
            return {**data, "voice": False}
        return data


# A character name card stands apart from the dialogue: bold yellow, a little smaller.
NAME_CAPTION_COLOR = "#FFD400FF"


def name_caption_style(base: SubtitleStyle) -> SubtitleStyle:
    """The default style of a character name region, derived from the main subtitle style."""
    return base.model_copy(update={
        "primary_color": NAME_CAPTION_COLOR,
        "font_weight": 700,
        "font_size_px": max(8, round(base.font_size_px * 0.85)),
        "outline_color": "#000000FF",
        "outline_px": max(base.outline_px, 2.0),
        "background_rgba": None,
        "background_end_rgba": None,
    })


class RenderSpecValue(DomainModel):
    subtitle_style: SubtitleStyle = Field(default_factory=SubtitleStyle)
    subtitle_box: NormalizedRect | None = None
    subtitle_box_mask_id: UUIDStr | None = None
    # "main": the Vietnamese lines and the cover stay in the subtitle box, where captions sit most
    # of the time; captions elsewhere are left visible. "follow": both move with each caption.
    subtitle_cover: Literal["main", "follow"] = "main"
    # Confirmed additional caption regions. The main dialogue region remains
    # represented by subtitle_box and a null Segment.region_id.
    subtitle_regions: list[SubtitleRegion] = Field(default_factory=list)
    masks: list[Mask] = Field(default_factory=list)
    watermarks: list[Watermark] = Field(default_factory=list)
    transform: Transform = Field(default_factory=Transform)
    audio: AudioMix = Field(default_factory=AudioMix)
    output: OutputSettings = Field(default_factory=OutputSettings)
    # What the user set by hand, kept when an AI run edits the render setup. Maintained only by
    # the user's own saves (``carry_user_ownership``); an AI write can never add to or clear it.
    # ``user_style_fields`` names the ``SubtitleStyle`` fields the user changed.
    user_style_fields: list[str] = Field(default_factory=list)
    # The subtitle box was drawn or moved by the user, so the AI keeps it.
    subtitle_box_user_set: bool = False

    @model_validator(mode="after")
    def valid_regions_and_user_style_fields(self) -> Self:
        ids = [region.id for region in self.subtitle_regions]
        if len(ids) != len(set(ids)) or any(not region.id.strip() for region in self.subtitle_regions):
            raise ValueError("Subtitle region ids must be unique and non-empty")
        if any(region.id == "main" for region in self.subtitle_regions):
            raise ValueError("The main subtitle region uses a null region_id")
        unknown = set(self.user_style_fields) - set(SubtitleStyle.model_fields)
        if unknown:
            raise ValueError(f"Unknown subtitle style fields: {sorted(unknown)}")
        return self


def carry_user_ownership(
    stored: RenderSpecValue | None,
    incoming: RenderSpecValue,
    library_style_fields: Iterable[str] = (),
) -> RenderSpecValue:
    """The spec to save for a user's edit: ownership markers of the stored spec plus this edit.

    The incoming markers are ignored (the client cannot clear or forge them). Every style field
    that differs from the stored value (the defaults for a first save) becomes user-owned, and a
    subtitle box that differs from the stored one is user-owned; removing the box releases it.

    ``library_style_fields`` names the fields this save set from a library style or a preset.
    They are not counted as changed, and a field the user owned before is released (design 7.6).
    """
    baseline = stored if stored is not None else RenderSpecValue()
    from_library = set(library_style_fields)
    changed = {
        name
        for name in SubtitleStyle.model_fields
        if getattr(incoming.subtitle_style, name) != getattr(baseline.subtitle_style, name)
    }
    owned = [
        name
        for name in SubtitleStyle.model_fields
        if name not in from_library and (name in changed or name in baseline.user_style_fields)
    ]
    if incoming.subtitle_box is None:
        box_user_set = False
    else:
        box_user_set = (
            baseline.subtitle_box_user_set or incoming.subtitle_box != baseline.subtitle_box
        )
    return incoming.model_copy(
        update={"user_style_fields": owned, "subtitle_box_user_set": box_user_set}
    )


def trim_window(transform: Transform, duration_ms: int) -> tuple[int, int]:
    """The kept source time, inside the video: a trim made for a longer file still keeps something."""
    start = min(transform.trim_start_ms, max(0, duration_ms - MIN_TRIM_MS))
    end = duration_ms if transform.trim_end_ms is None else min(transform.trim_end_ms, duration_ms)
    return start, end


def followed_captions(spec: RenderSpecValue) -> list[MaskKeyframe]:
    """The captions the cover and the Vietnamese lines follow; empty: both stay in the box."""
    if spec.subtitle_cover != "follow":
        return []
    return next((m.captions for m in spec.masks if m.id == spec.subtitle_box_mask_id), [])


class CaptionLookup:
    """Finds the caption a line belongs to, without scanning every caption for every line."""

    def __init__(self, captions: Sequence[MaskKeyframe]) -> None:
        self._order = sorted(range(len(captions)), key=lambda i: captions[i].start_ms)
        self._captions = [captions[i] for i in self._order]
        self._starts = [k.start_ms for k in self._captions]
        # The latest end among the captions up to each one: when to stop looking back.
        self._ends = list(accumulate((k.end_ms for k in self._captions), max))

    def longest_overlap(self, start_ms: int, end_ms: int) -> int | None:
        """Index of the caption shown longest during the span (the earliest on a tie)."""
        best, longest = None, 0
        i = bisect_left(self._starts, end_ms) - 1
        while i >= 0 and self._ends[i] > start_ms:
            k = self._captions[i]
            overlap = min(k.end_ms, end_ms) - max(k.start_ms, start_ms)
            if overlap > 0 and overlap >= longest:
                best, longest = self._order[i], overlap
            i -= 1
        return best


def default_render_spec_value() -> RenderSpecValue:
    return RenderSpecValue()


SUBTITLE_BOX_BLUR_RADIUS = 20


def normalize_subtitle_box_masks(spec: RenderSpecValue) -> RenderSpecValue:
    """Keep the mask that hides the original subtitles in step with ``subtitle_box``.

    The box owns exactly one mask (``subtitle_box_mask_id``): drawing the box creates a blur mask,
    moving it moves the mask (its mode, blur radius and fill stay the user's choice), and removing
    the box removes the mask. Every other mask is a user logo box and is never touched.
    """
    linked = spec.subtitle_box_mask_id
    if spec.subtitle_box is None:
        if linked is None:
            return spec
        return spec.model_copy(
            update={
                "subtitle_box_mask_id": None,
                "masks": [m for m in spec.masks if m.id != linked],
            }
        )
    box = spec.subtitle_box
    if linked is not None and any(m.id == linked for m in spec.masks):
        masks = [m.model_copy(update={"rect": box}) if m.id == linked else m for m in spec.masks]
        return spec.model_copy(update={"masks": masks})
    mask = Mask(
        id=linked or new_id(), rect=box, mode=MaskMode.blur, blur_radius=SUBTITLE_BOX_BLUR_RADIUS
    )
    return spec.model_copy(update={"subtitle_box_mask_id": mask.id, "masks": [*spec.masks, mask]})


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
    region_id: str | None = None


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
