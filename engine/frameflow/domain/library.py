"""The app-wide watermark and subtitle style libraries, and the preset slots that point at them.

Design: docs/superpowers/specs/2026-12-30-watermark-and-subtitle-style-library-design.md (7.6, 7.7).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import AfterValidator, Field, model_validator

from frameflow.domain.enums import WatermarkKindField
from frameflow.domain.render import (
    Color,
    SubtitleStyle,
    Watermark,
    WatermarkAnchor,
    WatermarkPlacement,
)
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

if TYPE_CHECKING:
    from frameflow.domain.preset import PresetValue

__all__ = [
    "LIBRARY_STYLE_FIELDS",
    "OWNERSHIP_RELEASE_FIELDS",
    "STYLE_POSITION_FIELDS",
    "FreePlacement",
    "LibraryPlacement",
    "LibraryStyleValue",
    "StyleFieldList",
    "SubtitleStyleLibraryItem",
    "WatermarkAnchor",
    "WatermarkLibraryItem",
    "WatermarkPlacement",
    "WatermarkSlot",
    "effective_watermark_slots",
    "merge_library_style",
]

LibraryName = Annotated[str, Field(min_length=1, max_length=120)]


class FreePlacement(DomainModel):
    """A library watermark kept at a fixed rect (no anchor): it renders like a legacy watermark."""

    mode: Literal["free"] = "free"
    rect: NormalizedRect


LibraryPlacement = Annotated[WatermarkPlacement | FreePlacement, Field(discriminator="mode")]


class WatermarkLibraryItem(DomainModel):
    """One row of ``watermark_library``. Files live under ``library/watermarks/``."""

    id: UUIDStr
    name: LibraryName
    kind: WatermarkKindField
    text: str | None = None
    image_rel_path: RelPath | None = None
    image_sha256: Sha256Hex | None = None
    image_size_bytes: Ms | None = None
    font_rel_path: RelPath | None = None
    font_sha256: Sha256Hex | None = None
    font_size_bytes: Ms | None = None
    font_size_px: Annotated[int, Field(ge=8, le=200)] | None = None
    font_color: Color | None = None
    outline_color: Color | None = None
    outline_px: Annotated[float, Field(ge=0, le=20)] | None = None
    opacity: Annotated[float, Field(ge=0, le=1)] = 1.0
    placement: LibraryPlacement = Field(default_factory=WatermarkPlacement)
    # The preset whose "save as preset" created this item (a hint for a later clean-up offer).
    created_by_preset_id: UUIDStr | None = None
    revision: PositiveMs = 1
    created_at: UtcTimestamp
    updated_at: UtcTimestamp

    @model_validator(mode="after")
    def valid(self) -> Self:
        image = (self.image_rel_path, self.image_sha256, self.image_size_bytes)
        font = (self.font_rel_path, self.font_sha256, self.font_size_bytes)
        if any(v is None for v in image) and any(v is not None for v in image):
            raise ValueError("An image needs its path, hash and size")
        if any(v is None for v in font) and any(v is not None for v in font):
            raise ValueError("A font needs its path, hash and size")
        if self.kind == "text" and (not self.text or self.image_rel_path is not None):
            raise ValueError("Text watermark needs text only")
        if self.kind == "image" and (self.image_rel_path is None or self.text is not None):
            raise ValueError("Image watermark needs image only")
        if (
            self.kind == "text"
            and isinstance(self.placement, WatermarkPlacement)
            and self.font_size_px is None
        ):
            raise ValueError("A placed text watermark needs font_size_px")
        return self


# Position fields stay with the preset or the video (design 7.6); the font is a library file.
STYLE_POSITION_FIELDS: tuple[str, ...] = (
    "alignment",
    "margin_left_px",
    "margin_right_px",
    "margin_vertical_px",
)
LIBRARY_STYLE_FIELDS: tuple[str, ...] = tuple(
    name
    for name in SubtitleStyle.model_fields
    if name != "font_artifact_id" and name not in STYLE_POSITION_FIELDS
)


# Fields a save may name in ``library_style_fields`` (set by a library style or a preset, so not
# user-owned): the library fields, the position fields (an applied preset sets them) and the font.
OWNERSHIP_RELEASE_FIELDS: tuple[str, ...] = tuple(SubtitleStyle.model_fields)


def _known_style_fields(names: list[str]) -> list[str]:
    unknown = sorted(set(names) - set(OWNERSHIP_RELEASE_FIELDS))
    if unknown:
        raise ValueError(f"Unknown subtitle style fields: {unknown}")
    return names


StyleFieldList = Annotated[list[str], AfterValidator(_known_style_fields)]


class LibraryStyleValue(DomainModel):
    """The presentation fields of a ``SubtitleStyle``: no font artifact and no position."""

    font_family: str = "Noto Sans"
    font_size_px: Annotated[int, Field(ge=8, le=200)] = 48
    font_weight: Annotated[int, Field(ge=100, le=900, multiple_of=100)] = 400
    primary_color: Color = "#FFFFFFFF"
    background_rgba: Color | None = None
    background_end_rgba: Color | None = None
    background_direction: Literal["horizontal", "vertical"] = "horizontal"
    background_shape: Literal["square", "rounded", "pill"] = "square"
    background_radius_px: Annotated[int, Field(ge=0, le=200)] = 12
    outline_color: Color = "#000000FF"
    outline_px: Annotated[float, Field(ge=0)] = 3.0
    shadow_px: Annotated[float, Field(ge=0)] = 0.0

    @classmethod
    def from_style(cls, style: SubtitleStyle) -> LibraryStyleValue:
        return cls.model_validate({name: getattr(style, name) for name in LIBRARY_STYLE_FIELDS})


class SubtitleStyleLibraryItem(DomainModel):
    """One row of ``subtitle_style_library``. The font file lives under ``library/styles/``."""

    id: UUIDStr
    name: LibraryName
    style: LibraryStyleValue
    font_rel_path: RelPath | None = None
    font_sha256: Sha256Hex | None = None
    font_size_bytes: Ms | None = None
    created_by_preset_id: UUIDStr | None = None
    revision: PositiveMs = 1
    created_at: UtcTimestamp
    updated_at: UtcTimestamp

    @model_validator(mode="after")
    def valid(self) -> Self:
        font = (self.font_rel_path, self.font_sha256, self.font_size_bytes)
        if any(v is None for v in font) and any(v is not None for v in font):
            raise ValueError("A font needs its path, hash and size")
        return self


class WatermarkSlot(DomainModel):
    """One entry of a preset's ordered watermark list (design 7.7)."""

    slot_id: UUIDStr
    source: Literal["inline", "library"]
    inline: Watermark | None = None
    library_id: UUIDStr | None = None
    enabled: bool = True

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.source == "inline" and (self.inline is None or self.library_id is not None):
            raise ValueError("An inline slot needs its watermark only")
        if self.source == "library" and (self.library_id is None or self.inline is not None):
            raise ValueError("A library slot needs its library_id only")
        return self


def merge_library_style(
    base: SubtitleStyle, lib: LibraryStyleValue, font_artifact_id: str | None
) -> SubtitleStyle:
    """``base`` with the library style's presentation fields and font; position stays ``base``'s."""
    return SubtitleStyle.model_validate(
        {**base.model_dump(), **lib.model_dump(), "font_artifact_id": font_artifact_id}
    )


def effective_watermark_slots(value: PresetValue) -> list[WatermarkSlot]:
    """The preset's ordered slots. A legacy preset (no slots) gets one inline slot per watermark.

    Legacy slots keep each watermark's order and id (``slot_id = watermark.id``) and leave the
    watermark's own ``enabled`` on it (``slot.enabled`` is true), so nothing changes for them.
    """
    if value.watermark_slots is not None:
        return list(value.watermark_slots)
    return [
        WatermarkSlot(slot_id=w.id, source="inline", inline=w, enabled=True)
        for w in value.render_spec_defaults.watermarks
    ]
