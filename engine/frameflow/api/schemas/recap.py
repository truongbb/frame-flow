from typing import Any

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import RecapProjectStatus


class RecapProjectResponse(ApiModel):
    id: str
    project_id: str
    name: str
    language: str
    status: RecapProjectStatus
    revision: int
    settings: dict[str, Any] = Field(default_factory=dict)


class RecapItemResponse(ApiModel):
    id: str
    recap_project_id: str
    ordinal: int
    source_kind: str = "video"
    source_url: str | None = None
    source_artifact_id: str | None = None
    duration_ms: int | None = None
    source_language: str | None = None
    status: str
    error_code: str | None = None
    error_message: str | None = None
    revision: int


class RecapScriptResponse(ApiModel):
    id: str
    recap_item_id: str
    version: int
    language: str
    style: str
    text: str
    scene_segments: list[Any] | dict[str, Any] = Field(default_factory=list)
    model_id: str | None = None
    prompt_hash: str | None = None
    status: str
    created_at: str


class RecapJobResponse(ApiModel):
    id: str
    project_id: str
    recap_project_id: str
    item_id: str | None = None
    stage: str
    input_revision: int
    input_hash: str | None = None
    status: str
    checkpoint_artifact_id: str | None = None
    created_at: str
    error_code: str | None = None
    error_message: str | None = None
    progress: int | None = None


class RecapTranscriptCue(ApiModel):
    start_ms: int = 0
    end_ms: int = 0
    text: str
    confidence: float | None = None
    flags: list[str] = Field(default_factory=list)


class RecapSceneResponse(ApiModel):
    scene_id: str | None = None
    start_ms: int = 0
    end_ms: int = 0
    cue_start: int = 0
    cue_end: int = 0
    confidence: float | None = None
    summary: str | None = None
