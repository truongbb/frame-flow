from __future__ import annotations

from typing import Self

from pydantic import Field, model_validator

from frameflow.domain.enums import ExtractionModeField, ExtractionStatusField
from frameflow.domain.preset import ExtractionDefaults
from frameflow.domain.types import (
    DomainModel,
    NormalizedRect,
    PositiveMs,
    Sha256Hex,
    UtcTimestamp,
    UUIDStr,
)


class ExtractionConfig(ExtractionDefaults):
    source_video_id: UUIDStr
    revision: PositiveMs
    source_hash: Sha256Hex | None
    updated_at: UtcTimestamp


class Extraction(DomainModel):
    id: UUIDStr
    source_video_id: UUIDStr
    mode: ExtractionModeField
    model_name: str | None = None
    model_version: str | None = None
    region: NormalizedRect | None = None
    config_revision: PositiveMs
    status: ExtractionStatusField
    result_artifact_id: UUIDStr | None = None
    error_code: str | None = None
    confidence_summary: dict[str, object] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: UtcTimestamp
    job_id: UUIDStr | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.status == "complete" and self.result_artifact_id is None:
            raise ValueError("Complete extraction needs artifact")
        return self
