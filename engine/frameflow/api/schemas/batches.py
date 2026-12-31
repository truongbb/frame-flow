from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.batch import Batch
from frameflow.domain.enums import JobKindField, JobStateField
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import UUIDStr
from frameflow.errors import ErrorCode
from frameflow.media.sources.base import SourceInput
from frameflow.services.source_view import BatchProgress, SetupStatus, SourcePhase, SourceReview


class VoiceOverride(ApiModel):
    """The voice for a batch made from a preset: a library voice, or ``null`` for none."""

    voice_id: UUIDStr | None


class BatchCreate(ApiModel):
    name: str | None = Field(default=None, max_length=120)
    inputs: list[SourceInput] = Field(min_length=1, max_length=500)
    preset_id: UUIDStr | None = None
    use_default_preset: bool = True
    # Absent: the preset's voice. {"voice_id": null}: no voice. {"voice_id": "<id>"}: that voice.
    voice_override: VoiceOverride | None = None

    @model_validator(mode="after")
    def override_needs_preset(self) -> BatchCreate:
        if self.voice_override is not None and self.preset_id is None and not self.use_default_preset:
            raise ValueError("voice_override needs a preset_id")
        return self


class IntakeItem(ApiModel):
    index: int
    outcome: Literal["created", "duplicate", "rejected"]
    source_id: str | None
    existing_source_id: str | None
    error_code: ErrorCode | None
    message: str | None


class BatchCreateResponse(ApiModel):
    batch: Batch
    items: list[IntakeItem]


class SourceReviewModel(ApiModel):
    state: Literal["pending", "processing", "ready", "needs_attention", "failed"]
    reasons: list[str]
    job_id: str | None
    job_kind: JobKindField | None
    job_state: JobStateField | None
    job_revision: int | None
    # A final render can start now: "ready", with a voice that matches the current subtitles.
    exportable: bool

    @classmethod
    def of(cls, review: SourceReview, *, exportable: bool) -> SourceReviewModel:
        return cls(
            state=review.state,
            reasons=list(review.reasons),
            job_id=review.job_id,
            job_kind=review.job_kind,
            job_state=review.job_state,
            job_revision=review.job_revision,
            exportable=exportable,
        )


class BatchSourceItem(ApiModel):
    source: SourceVideo
    review: SourceReviewModel
    setup_status: SetupStatus


class BatchView(ApiModel):
    batch: Batch
    sources: list[BatchSourceItem]
    phase: SourcePhase
    rendered_count: int


class BatchListItem(Batch):
    """A batch plus the progress derived from its videos (``status`` stays the stored one)."""

    phase: SourcePhase
    rendered_count: int

    @classmethod
    def of(cls, batch: Batch, progress: BatchProgress) -> BatchListItem:
        return cls.model_validate(
            {
                **{name: getattr(batch, name) for name in Batch.model_fields},
                "phase": progress.phase,
                "rendered_count": progress.rendered_count,
            }
        )


class BatchPage(ApiModel):
    items: list[BatchListItem]
    next_cursor: str | None
    total: int
