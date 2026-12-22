from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from frameflow.domain.enums import JobAttemptStateField, JobKindField, JobState, JobStateField
from frameflow.domain.types import (
    DomainModel,
    Ms,
    PositiveMs,
    RelPath,
    Sha256Hex,
    UtcTimestamp,
    UUIDStr,
)


class Job(DomainModel):
    id: UUIDStr
    project_id: UUIDStr | None
    source_video_id: UUIDStr | None
    kind: JobKindField
    state: JobStateField = JobState.created
    step: str = "created"
    revision: PositiveMs = 1
    active_attempt_id: UUIDStr | None = None
    next_job_id: UUIDStr | None = None
    attempts: Ms = 0
    max_attempts: PositiveMs = 3
    input_snapshot_hash: Sha256Hex
    output_artifact_id: UUIDStr | None = None
    error_code: str | None = None
    error_detail: str | None = None
    queue_position: PositiveMs | None = None
    created_at: UtcTimestamp
    started_at: UtcTimestamp | None = None
    finished_at: UtcTimestamp | None = None
    updated_at: UtcTimestamp

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.project_id is None and self.kind not in (
            "tool_update",
            "model_install",
            "runtime_install",
        ):
            raise ValueError("Project required")
        if self.source_video_id is None and self.kind not in (
            "cleanup",
            "model_install",
            "runtime_install",
            "tool_update",
        ):
            raise ValueError("Source required")
        return self


class JobAttempt(DomainModel):
    id: UUIDStr
    job_id: UUIDStr
    attempt_number: PositiveMs
    input_snapshot_hash: Sha256Hex
    work_path: RelPath
    output_artifact_id: UUIDStr | None = None
    state: JobAttemptStateField
    started_at: UtcTimestamp
    finished_at: UtcTimestamp | None = None
    error_code: str | None = None


class JobEventDraft(DomainModel):
    job_id: UUIDStr
    project_id: UUIDStr | None
    source_video_id: UUIDStr | None
    job_revision: PositiveMs
    batch_id: UUIDStr | None
    event_type: Literal["state_changed", "progress"]
    state: JobStateField
    step: str
    progress: Annotated[float, Field(ge=0, le=1)] | None
    artifact_id: UUIDStr | None
    message: str


class JobEvent(JobEventDraft):
    sequence: PositiveMs
    batch_revision: PositiveMs | None
    created_at: UtcTimestamp
