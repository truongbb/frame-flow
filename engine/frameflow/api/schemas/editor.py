"""EditorDraft wire models (M7). Command and request models; response models come with Task 4."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import ReviewStatusField
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.types import Ms, UUIDStr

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
