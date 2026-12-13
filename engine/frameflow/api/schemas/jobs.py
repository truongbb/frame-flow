"""Job control, batch start and render-ready models (M5)."""

from __future__ import annotations

from typing import Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import (
    ArtifactKindField,
    ArtifactStatusField,
    BatchStatusField,
    JobAttemptStateField,
    JobKindField,
    JobStateField,
)
from frameflow.domain.types import UUIDStr


class JobAttemptView(ApiModel):
    id: str
    attempt_number: int
    state: JobAttemptStateField
    started_at: str
    finished_at: str | None
    error_code: str | None


class ArtifactView(ApiModel):
    id: str
    kind: ArtifactKindField
    path: str
    sha256: str
    size_bytes: int
    status: ArtifactStatusField


class JobView(ApiModel):
    id: str
    project_id: str | None
    source_video_id: str | None
    kind: JobKindField
    state: JobStateField
    step: str
    revision: int
    attempts: int
    max_attempts: int
    active_attempt_id: str | None
    next_job_id: str | None
    queue_position: int | None
    error_code: str | None
    error_detail: str | None
    error_class: Literal["retryable", "needs_user_action", "terminal"] | None
    output_artifact: ArtifactView | None
    snapshot_id: str | None
    attempt_history: list[JobAttemptView]
    created_at: str
    started_at: str | None
    finished_at: str | None
    updated_at: str


class RetryRequest(ApiModel):
    acknowledge_possible_charge: bool = False


class StartedSourceView(ApiModel):
    source_id: str
    job_ids: list[str]


class SkippedSourceView(ApiModel):
    source_id: str
    reason: Literal["failed_import", "already_running"]


class BatchStartResponse(ApiModel):
    batch_id: str
    batch_revision: int
    status: BatchStatusField
    started: list[StartedSourceView]
    skipped: list[SkippedSourceView]


class RenderReadyRequest(ApiModel):
    source_ids: list[UUIDStr] | None = None


class RenderReadyResult(ApiModel):
    source_id: str
    snapshot_id: str | None
    job_id: str | None
    error_code: str | None
    affected_ids: list[str]


class RenderReadyResponse(ApiModel):
    batch_id: str
    results: list[RenderReadyResult]
