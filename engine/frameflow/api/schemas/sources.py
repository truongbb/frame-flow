from __future__ import annotations

from dataclasses import asdict

from frameflow.api.schemas.batches import SourceReviewModel
from frameflow.api.schemas.common import ApiModel
from frameflow.api.schemas.jobs import JobView
from frameflow.domain.enums import ExtractionStatusField, JobStateField
from frameflow.domain.extraction import Extraction, ExtractionConfig
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import PositiveMs, UUIDStr
from frameflow.domain.voice_engine import VoiceEngineField
from frameflow.services.source_view import SetupStatus, SourcePhase, SourceSummary, WorkflowStatus


class VideoLogEntry(ApiModel):
    id: str
    timestamp: str
    job_id: str
    kind: str
    attempt: int
    level: str
    message: str


class SourceLogs(ApiModel):
    source_id: str
    jobs: list[JobView]
    entries: list[VideoLogEntry]
    truncated: bool


class LatestRenderModel(ApiModel):
    job_id: str
    state: JobStateField
    revision: int
    snapshot_id: str | None


class SourceAIRunModel(ApiModel):
    id: str
    state: str
    step: str
    turn_count: int
    max_turns: int
    detail: str | None
    error: str | None
    pending: dict[str, int]
    retry_next_at: str | None = None
    retry_attempt: int | None = None
    retry_limit: int | None = None
    retry_code: str | None = None
    # How often the run retried by itself before it stopped for the user.
    auto_retries_used: int | None = None


class SourceSummaryModel(ApiModel):
    source: SourceVideo
    review: SourceReviewModel
    setup_status: SetupStatus
    source_artifact_id: str | None
    proxy_artifact_id: str | None
    thumbnail_artifact_id: str | None
    active_extraction_status: ExtractionStatusField | None
    pending_extraction_id: str | None
    current_job: Job | None
    latest_render: LatestRenderModel | None
    workflow_note: str | None
    ai_run: SourceAIRunModel | None
    workflow_status: WorkflowStatus
    phase: SourcePhase
    voice_engine: VoiceEngineField | None
    effective_voice_engine: VoiceEngineField
    # The preset last applied to this video (also inside ``source``), for the studio's preset chip.
    preset_id: UUIDStr | None = None
    preset_revision: PositiveMs | None = None

    @classmethod
    def fields_of(cls, s: SourceSummary) -> dict[str, object]:
        return {
            "setup_status": s.setup_status,
            "source": s.source,
            "review": SourceReviewModel.of(s.review, exportable=s.exportable),
            "source_artifact_id": s.source_artifact_id,
            "proxy_artifact_id": s.proxy_artifact_id,
            "thumbnail_artifact_id": s.thumbnail_artifact_id,
            "active_extraction_status": s.active_extraction_status,
            "pending_extraction_id": s.pending_extraction_id,
            "current_job": s.current_job,
            "workflow_note": s.workflow_note,
            "workflow_status": s.workflow_status,
            "phase": s.phase,
            "voice_engine": s.voice_engine,
            "effective_voice_engine": s.effective_voice_engine,
            "preset_id": s.source.preset_id,
            "preset_revision": s.source.preset_revision,
            "ai_run": SourceAIRunModel.model_validate(asdict(s.ai_run)) if s.ai_run else None,
            "latest_render": LatestRenderModel(
                job_id=s.latest_render.job_id,
                state=s.latest_render.state,
                revision=s.latest_render.revision,
                snapshot_id=s.latest_render.snapshot_id,
            )
            if s.latest_render
            else None,
        }

    @classmethod
    def of(cls, s: SourceSummary) -> SourceSummaryModel:
        return cls.model_validate(cls.fields_of(s))


class SourcePage(ApiModel):
    items: list[SourceSummaryModel]
    next_cursor: str | None
    total: int = 0


class SourceDetail(SourceSummaryModel):
    jobs: list[Job]  # newest first
    # Size in bytes of the downloaded video file (detail only), for the studio's video info.
    source_size_bytes: int | None = None
    # M3 (detail only): saved extraction settings and an extraction awaiting review.
    extraction_config: ExtractionConfig | None = None
    pending_extraction: Extraction | None = None
