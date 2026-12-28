from typing import Any, Self

from pydantic import Field, model_validator

from frameflow.domain.enums import (
    RecapArtifactStatus,
    RecapItemStatus,
    RecapJobAttemptStatus,
    RecapJobStatus,
    RecapNarrationStatus,
    RecapProjectStatus,
    RecapRenderStatus,
    RecapScriptStatus,
)
from frameflow.domain.types import DomainModel, Ms, RelPath, Sha256Hex, UtcTimestamp, UUIDStr


class RecapProject(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    name: str
    language: str = "vi"
    status: RecapProjectStatus = RecapProjectStatus.draft
    settings: dict[str, Any] = Field(default_factory=dict)
    revision: int = 1
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class RecapItem(DomainModel):
    id: UUIDStr
    recap_project_id: UUIDStr
    ordinal: int
    source_kind: str
    source_url: str | None = None
    source_artifact_id: UUIDStr | None = None
    duration_ms: Ms | None = None
    source_language: str | None = None
    status: RecapItemStatus = RecapItemStatus.queued
    error_code: str | None = None
    error_message: str | None = None
    revision: int = 1


class RecapUnderstanding(DomainModel):
    recap_item_id: UUIDStr
    transcript_artifact_id: UUIDStr | None = None
    scene_map: dict[str, Any] | list[Any] = Field(default_factory=dict)
    model_id: str
    config_hash: str
    revision: int = 1


class RecapScript(DomainModel):
    id: UUIDStr
    recap_item_id: UUIDStr
    version: int
    language: str
    style: str
    text: str
    scene_segments: list[Any] | dict[str, Any] = Field(default_factory=list)
    model_id: str | None = None
    prompt_hash: str | None = None
    status: RecapScriptStatus = RecapScriptStatus.draft
    created_at: UtcTimestamp


class RecapNarration(DomainModel):
    id: UUIDStr
    recap_item_id: UUIDStr
    script_id: UUIDStr
    voice_id: str
    audio_artifact_id: UUIDStr | None = None
    speed: float = 1.0
    pitch: float = 0.0
    volume: float = 1.0
    duration_ms: Ms | None = None
    status: RecapNarrationStatus = RecapNarrationStatus.pending
    config_hash: str | None = None


class RecapRender(DomainModel):
    id: UUIDStr
    recap_item_id: UUIDStr
    narration_id: UUIDStr
    mix_config: dict[str, Any] = Field(default_factory=dict)
    output_artifact_id: UUIDStr | None = None
    status: RecapRenderStatus = RecapRenderStatus.pending
    render_snapshot_hash: str | None = None
    created_at: UtcTimestamp


class RecapTimeline(DomainModel):
    recap_project_id: UUIDStr
    version: int
    item_order: list[str] = Field(default_factory=list)
    transition_config: dict[str, Any] = Field(default_factory=dict)
    output_artifact_id: UUIDStr | None = None
    status: RecapRenderStatus = RecapRenderStatus.pending


class RecapArtifact(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    recap_project_id: UUIDStr
    item_id: UUIDStr | None = None
    kind: str
    rel_path: RelPath
    sha256: Sha256Hex
    size_bytes: Ms
    status: RecapArtifactStatus = RecapArtifactStatus.ready

    @model_validator(mode="after")
    def check_namespace(self) -> Self:
        prefix = f"recap/{self.recap_project_id}/"
        if self.item_id is not None:
            prefix += f"items/{self.item_id}/"
        if not self.rel_path.startswith(prefix) or (
            self.item_id is None and self.rel_path.startswith(prefix + "items/")
        ):
            raise ValueError("Artifact path must belong to its recap owner")
        return self


class RecapJob(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    recap_project_id: UUIDStr
    item_id: UUIDStr | None = None
    stage: str
    input_revision: int
    input_hash: str | None = None
    status: RecapJobStatus = RecapJobStatus.queued
    checkpoint_artifact_id: UUIDStr | None = None
    created_at: UtcTimestamp


class RecapJobAttempt(DomainModel):
    id: UUIDStr
    job_id: UUIDStr
    attempt_number: int
    status: RecapJobAttemptStatus
    provider_request_id: str | None = None
    result_state: dict[str, Any] | None = None
    started_at: UtcTimestamp
    finished_at: UtcTimestamp | None = None
    error_code: str | None = None
