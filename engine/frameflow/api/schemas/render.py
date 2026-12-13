"""Render / preview-render enqueue models (M5)."""

from __future__ import annotations

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.types import UUIDStr


class RenderEnqueueRequest(ApiModel):
    expected_editor_revision: int = Field(ge=1)
    voice_artifact_ids: list[UUIDStr] | None = None


class RenderEnqueueResponse(ApiModel):
    snapshot_id: str
    job_id: str
    job_revision: int
