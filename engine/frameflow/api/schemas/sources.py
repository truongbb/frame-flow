from __future__ import annotations

from frameflow.api.schemas.batches import SourceReviewModel
from frameflow.api.schemas.common import ApiModel
from frameflow.api.schemas.jobs import JobView
from frameflow.domain.enums import ExtractionStatusField, JobStateField
from frameflow.domain.extraction import Extraction, ExtractionConfig
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.services.source_view import SetupStatus, SourceSummary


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

    @classmethod
    def fields_of(cls, s: SourceSummary) -> dict[str, object]:
        return {
            "setup_status": s.setup_status,
            "source": s.source,
            "review": SourceReviewModel.of(s.review),
            "source_artifact_id": s.source_artifact_id,
            "proxy_artifact_id": s.proxy_artifact_id,
            "thumbnail_artifact_id": s.thumbnail_artifact_id,
            "active_extraction_status": s.active_extraction_status,
            "pending_extraction_id": s.pending_extraction_id,
            "current_job": s.current_job,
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
    # M3 (detail only): saved extraction settings and an extraction awaiting review.
    extraction_config: ExtractionConfig | None = None
    pending_extraction: Extraction | None = None
