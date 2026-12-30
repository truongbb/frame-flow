"""EditorDraft wire models (M7). Command and request models; response models come with Task 4."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import (
    ExtractionModeField,
    ExtractionStatusField,
    JobStateField,
    ReviewStatusField,
    TranslationStatusField,
)
from frameflow.domain.library import StyleFieldList
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    RenderSpecValue,
    SubtitleRegion,
    SubtitleStyle,
    Transform,
)
from frameflow.domain.types import Ms, NormalizedRect, UUIDStr

DraftId = Annotated[str, StringConstraints(pattern=r"^draft:[A-Za-z0-9_-]{1,64}$")]
SegmentRef = Annotated[
    str,
    StringConstraints(
        pattern=r"^(draft:[A-Za-z0-9_-]{1,64}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
    ),
]
SegmentText = Annotated[str, StringConstraints(max_length=2000)]


class TextPart(ApiModel):
    draft_id: DraftId
    source_text: SegmentText
    translated_text: SegmentText | None


class CreateCommand(ApiModel):
    op: Literal["create"]
    draft_id: DraftId
    start_ms: Ms
    end_ms: Ms
    source_text: SegmentText
    translated_text: SegmentText | None = None
    voice_enabled: bool = True


class PatchCommand(ApiModel):
    """Only `model_fields_set` is applied; explicit null is allowed only for translated_text."""

    op: Literal["patch"]
    id: SegmentRef
    start_ms: Ms | None = None
    end_ms: Ms | None = None
    source_text: SegmentText | None = None
    translated_text: SegmentText | None = None
    voice_enabled: bool | None = None
    review_status: ReviewStatusField | None = None


class SplitCommand(ApiModel):
    op: Literal["split"]
    id: SegmentRef
    at_ms: Ms
    left: TextPart
    right: TextPart


class MergeCommand(ApiModel):
    op: Literal["merge"]
    ids: Annotated[list[SegmentRef], Field(min_length=2)]
    draft_id: DraftId
    source_text: SegmentText
    translated_text: SegmentText | None


class DeleteCommand(ApiModel):
    op: Literal["delete"]
    id: SegmentRef


SegmentCommand = Annotated[
    CreateCommand | PatchCommand | SplitCommand | MergeCommand | DeleteCommand,
    Field(discriminator="op"),
]


class EditorSaveRequest(ApiModel):
    expected_editor_revision: Annotated[int, Field(ge=1)]
    expected_active_extraction_id: UUIDStr | None
    commands: Annotated[list[SegmentCommand], Field(default_factory=list, max_length=5000)]
    render_spec: RenderSpecValue
    localization_settings: LocalizationSettings | None = None  # None/omitted = unchanged
    # Style fields this save set from a library style or a preset: not user-owned (design 7.6).
    library_style_fields: StyleFieldList = Field(default_factory=list)


class SegmentVoiceState(ApiModel):
    state: Literal["ready", "stale", "failed", "missing", "disabled"]
    voice_artifact_id: str | None = None
    artifact_id: str | None = None
    duration_ms: int | None = None


class EditorSegment(ApiModel):
    id: str
    ordinal: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str | None
    source_confidence: float | None
    translation_status: TranslationStatusField
    review_status: ReviewStatusField
    voice_enabled: bool
    region_id: str | None = None
    content_hash: str
    voice: SegmentVoiceState


class VoiceTrackState(ApiModel):
    engine_changed: bool = False
    artifact_id: str | None = None
    state: Literal["current", "stale", "missing"]


class OutputState(ApiModel):
    state: Literal["none", "current", "stale"] = "none"
    job_id: str | None = None
    job_state: JobStateField | None = None
    snapshot_id: str | None = None
    editor_revision: int | None = None
    artifact_id: str | None = None


class DependencyStatus(ApiModel):
    media: Literal["ready", "missing"]
    translation_pending: list[str]
    translation_stale: list[str]
    translation_context_stale: list[str]
    translation_failed: list[str]
    voice_missing: list[str]
    voice_stale: list[str]
    voice_failed: list[str]
    needs_review: list[str]
    voice_track: VoiceTrackState
    separation: Literal["not_needed", "ready", "missing"]
    render: OutputState
    preview_render: OutputState


class ExtractionSummary(ApiModel):
    id: str
    mode: ExtractionModeField
    status: ExtractionStatusField


class AssetRef(ApiModel):
    artifact_id: str
    kind: Literal["watermark", "font", "music"]
    sha256: str
    size_bytes: int
    file_name: str
    created_at: str


class EditorState(ApiModel):
    source_id: str
    project_id: str
    editor_revision: int
    active_extraction_id: str | None
    extraction: ExtractionSummary | None
    duration_ms: int | None
    width: int | None
    height: int | None
    frame_rate: float | None
    segments: list[EditorSegment]
    render_spec: RenderSpecValue
    render_spec_revision: int | None
    localization_settings: LocalizationSettings | None
    dependencies: DependencyStatus
    assets: list[AssetRef]


class EditorSaveResponse(ApiModel):
    state: EditorState
    id_map: dict[str, str]


class PreviewGeometry(ApiModel):
    source_width: int
    source_height: int
    crop_x: int
    crop_y: int
    crop_width: int
    crop_height: int
    output_width: int
    output_height: int
    content_x: int
    content_y: int
    content_width: int
    content_height: int


class MediaRef(ApiModel):
    artifact_id: str
    kind: Literal["source", "proxy"]
    sha256: str


class FontRef(ApiModel):
    family: str
    artifact_id: str | None = None
    sha256: str
    bundled_file: str | None = None


class SeparationMedia(ApiModel):
    vocals_artifact_id: str | None
    background_artifact_id: str


class PreviewManifest(ApiModel):
    source_id: str
    editor_revision: int
    active_extraction_id: str | None
    playback: MediaRef | None
    source_media: MediaRef | None
    proxy_media: MediaRef | None
    width: int | None
    height: int | None
    duration_ms: int | None
    frame_rate: float | None
    voice_track: VoiceTrackState
    separation: SeparationMedia | None
    render_spec: RenderSpecValue
    render_spec_revision: int | None
    geometry: PreviewGeometry | None
    subtitle_ass: str | None
    fonts: list[FontRef]
    dependencies: DependencyStatus


class PreviewAssSegment(ApiModel):
    id: str
    start_ms: Ms
    end_ms: Ms
    source_text: SegmentText
    translated_text: SegmentText | None
    voice_enabled: bool = True
    region_id: str | None = None


class PreviewAssRequest(ApiModel):
    segments: Annotated[list[PreviewAssSegment], Field(max_length=5000)]
    subtitle_style: SubtitleStyle
    transform: Transform
    subtitle_box: NormalizedRect | None = None
    # The captions the lines follow (the cover's ``captions``); empty: every line in the box.
    captions: Annotated[list[MaskKeyframe], Field(max_length=10000)] = Field(default_factory=list)
    subtitle_regions: list[SubtitleRegion] = Field(default_factory=list)
    # The covers of the original captions (the box's and the regions'): a line's background box
    # is drawn large enough to hold the caption it replaces.
    masks: Annotated[list[Mask], Field(max_length=1000)] = Field(default_factory=list)
    subtitle_box_mask_id: str | None = None


class PreviewAssResponse(ApiModel):
    ass: str
    geometry: PreviewGeometry


class SubtitleRegionResponse(ApiModel):
    """The main caption region of the active extraction, to apply to an editor draft."""

    subtitle_box: NormalizedRect
    keyframes: list[MaskKeyframe]
