from __future__ import annotations

from pydantic import Field

from frameflow.domain.enums import BatchStatus, BatchStatusField
from frameflow.domain.preset import Preset
from frameflow.domain.types import DomainModel, Ms, PositiveMs, UtcTimestamp, UUIDStr


class Batch(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    name: str = Field(default="", max_length=120)
    preset_id: UUIDStr | None = None
    preset_revision: PositiveMs | None = None
    applied_preset: Preset | None = None
    input_count: Ms
    completed_count: Ms = 0
    failed_count: Ms = 0
    revision: PositiveMs = 1
    created_at: UtcTimestamp
    started_at: UtcTimestamp | None = None
    completed_at: UtcTimestamp | None = None
    status: BatchStatusField = BatchStatus.created
