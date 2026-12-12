from __future__ import annotations

from typing import Annotated

from pydantic import Field

from frameflow.domain.enums import PlatformField, SourceStatus, SourceStatusField
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.types import (
    DomainModel,
    Ms,
    PositiveMs,
    RelPath,
    Sha256Hex,
    UtcTimestamp,
    UUIDStr,
)
from frameflow.errors import ErrorCode


class SeparationArtifacts(DomainModel):
    # None when an existing music track was registered as the background (no model run).
    vocals_artifact_id: UUIDStr | None
    background_artifact_id: UUIDStr


class SourceVideo(DomainModel):
    id: UUIDStr
    batch_id: UUIDStr | None = None
    project_id: UUIDStr
    platform: PlatformField
    source_ref: str
    platform_source_id: str | None = None
    source_hash: Sha256Hex | None = None
    source_path: RelPath | None = None
    proxy_path: RelPath | None = None
    thumbnail_path: RelPath | None = None
    duration_ms: Ms | None = None
    width: PositiveMs | None = None
    height: PositiveMs | None = None
    frame_rate: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None
    source_status: SourceStatusField = SourceStatus.queued
    preset_id: UUIDStr | None = None
    preset_revision: PositiveMs | None = None
    localization_settings: LocalizationSettings | None = None
    active_extraction_id: UUIDStr | None = None
    editor_revision: PositiveMs = 1
    separation_artifact_ids: SeparationArtifacts | None = None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    title: str | None = None
    error_code: Annotated[ErrorCode, Field(strict=False)] | None = None
    duplicate_of_source_id: UUIDStr | None = None
