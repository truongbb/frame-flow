from __future__ import annotations

from typing import Literal

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.batch import Batch
from frameflow.domain.enums import JobKindField, JobStateField
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import UUIDStr
from frameflow.errors import ErrorCode
from frameflow.media.sources.base import SourceInput
from frameflow.services.source_view import SetupStatus, SourceReview


class BatchCreate(ApiModel):
    name: str | None = Field(default=None, max_length=120)
    inputs: list[SourceInput] = Field(min_length=1, max_length=500)
    preset_id: UUIDStr | None = None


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

    @classmethod
    def of(cls, review: SourceReview) -> SourceReviewModel:
        return cls(
            state=review.state,
            reasons=list(review.reasons),
            job_id=review.job_id,
            job_kind=review.job_kind,
            job_state=review.job_state,
            job_revision=review.job_revision,
        )


class BatchSourceItem(ApiModel):
    source: SourceVideo
    review: SourceReviewModel
    setup_status: SetupStatus


class BatchView(ApiModel):
    batch: Batch
    sources: list[BatchSourceItem]


class BatchPage(ApiModel):
    items: list[Batch]
    next_cursor: str | None
    total: int
