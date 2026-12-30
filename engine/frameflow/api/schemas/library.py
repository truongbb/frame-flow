"""API shapes of the watermark and subtitle style libraries (design 7.1, 7.6, 7.7).

Create and update of a library item are multipart: the JSON below goes in the ``data`` form field,
next to the optional ``image`` and ``font`` files.
"""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import WatermarkKindField
from frameflow.domain.library import LibraryPlacement, LibraryStyleValue
from frameflow.domain.preset import Preset, PresetValue
from frameflow.domain.render import Color, SubtitleStyle, Watermark, WatermarkPlacement
from frameflow.domain.types import UtcTimestamp, UUIDStr

LibraryItemName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class WatermarkLibraryFields(ApiModel):
    """What the user edits on a library watermark; the image and font come as files."""

    name: LibraryItemName
    kind: WatermarkKindField
    text: str | None = None
    font_size_px: Annotated[int, Field(ge=8, le=200)] | None = None
    font_color: Color | None = None
    outline_color: Color | None = None
    outline_px: Annotated[float, Field(ge=0, le=20)] | None = None
    opacity: Annotated[float, Field(ge=0, le=1)] = 1.0
    placement: LibraryPlacement = Field(default_factory=WatermarkPlacement)


class WatermarkLibraryCreate(WatermarkLibraryFields):
    """``data`` of ``POST /watermark-library``; an image watermark needs the ``image`` file."""


class WatermarkLibraryUpdate(WatermarkLibraryFields):
    """``data`` of ``PUT /watermark-library/{id}``; files sent replace the stored ones."""

    expected_revision: int = Field(ge=1)
    # True drops the item's own font (back to the bundled one); ignored when a font file is sent.
    clear_font: bool = False


class WatermarkLibraryView(ApiModel):
    """A library watermark as the API shows it. ``used_by`` lists the presets that use it.

    The image and font are served by ``GET /watermark-library/{id}/content?part=image|font``;
    their hashes change on every file edit, so a client can use them to bust caches.
    """

    id: UUIDStr
    name: str
    kind: WatermarkKindField
    text: str | None
    image_sha256: str | None
    font_sha256: str | None
    font_size_px: int | None
    font_color: str | None
    outline_color: str | None
    outline_px: float | None
    opacity: float
    placement: LibraryPlacement
    used_by: list[str]
    created_by_preset_id: UUIDStr | None
    revision: int
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class SubtitleStyleLibraryCreate(ApiModel):
    """``data`` of ``POST /subtitle-style-library``; an own font comes as the ``font`` file."""

    name: LibraryItemName
    style: LibraryStyleValue


class SubtitleStyleLibraryUpdate(SubtitleStyleLibraryCreate):
    """``data`` of ``PUT /subtitle-style-library/{id}``; a font file sent replaces the stored one."""

    expected_revision: int = Field(ge=1)
    clear_font: bool = False


class SubtitleStyleLibraryView(ApiModel):
    """A library subtitle style; its font is served by ``GET /subtitle-style-library/{id}/content``."""

    id: UUIDStr
    name: str
    style: LibraryStyleValue
    font_sha256: str | None
    used_by: list[str]
    created_by_preset_id: UUIDStr | None
    revision: int
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class WatermarkFromSourceRequest(ApiModel):
    """Save a watermark of a video's draft into the library (its artifacts are copied)."""

    source_id: UUIDStr
    watermark: Watermark
    name: LibraryItemName


class StyleFromSourceRequest(ApiModel):
    """Save a video draft's subtitle style into the library (presentation fields and font)."""

    source_id: UUIDStr
    style: SubtitleStyle
    name: LibraryItemName


class PresetFromSourceRequest(ApiModel):
    """Create a preset from a video draft; draft files become library items in one transaction."""

    source_id: UUIDStr
    preset: PresetValue
    name: LibraryItemName


class CreatedLibraryItem(ApiModel):
    kind: Literal["watermark", "subtitle_style"]
    id: UUIDStr
    name: str


class PresetFromSourceResponse(ApiModel):
    preset: Preset
    # Items made for this preset, in draft order; reused (same content) items are not listed.
    created_library_items: list[CreatedLibraryItem]


class AddLibraryWatermarkRequest(ApiModel):
    """Copy a library watermark's files into the video's project; the response is a ``Watermark``."""

    library_id: UUIDStr


class ApplyLibraryStyleRequest(ApiModel):
    library_id: UUIDStr
    # The engine returns every field the style sets either way; the client decides what to keep.
    overwrite_all: bool = False


class ApplyLibraryStyleResponse(ApiModel):
    """The style to merge into the draft (font copied into the project) and the fields it sets."""

    style: SubtitleStyle
    applied_fields: list[str]


class MaterializePresetRequest(ApiModel):
    preset_id: UUIDStr
    expected_revision: Annotated[int, Field(ge=1)] | None = None


class MaterializePresetResponse(ApiModel):
    """The preset's watermarks (slot order, new ids) and style, re-pointed at project artifacts."""

    watermarks: list[Watermark]
    subtitle_style: SubtitleStyle
    subtitle_style_font_library_id: UUIDStr | None = None
