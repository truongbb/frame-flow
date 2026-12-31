"""Source library routes (M2) and extraction/separation routes (M3)."""

from __future__ import annotations

import subprocess
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field

from frameflow.api.deletion import delete_from_context
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.routes.jobs import view as job_view
from frameflow.api.routes.tools import RegistryDep
from frameflow.api.schemas.common import ApiModel
from frameflow.api.schemas.sources import (
    SourceDetail,
    SourceLogs,
    SourcePage,
    SourceSummaryModel,
    VideoLogEntry,
)
from frameflow.db.repositories.artifacts import get_artifact_by_path
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import get_extraction_config, upsert_extraction_config
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.sources import (
    count_sources_for_project,
    get_source_video_for_project,
    list_sources_for_project,
)
from frameflow.domain.enums import ExtractionModeField, SourceStatus
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import NormalizedRect, Sha256Hex, UUIDStr
from frameflow.errors import (
    MediaTranscodeFailed,
    NotFound,
    ProjectBusy,
    RevisionConflict,
    SourceHashMismatch,
    ValidationFailed,
)
from frameflow.jobs.handlers import JobCancelled
from frameflow.jobs.video_logs import read_video_logs
from frameflow.media.extraction.service import (
    activate_extraction,
    build_extraction_view,
    enqueue_extraction,
    prepare_extract_input,
    require_downloaded,
)
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.separation.service import enqueue_separation
from frameflow.media.sources.thumbnail_repair import enqueue_thumbnail_repair, regenerate_thumbnail
from frameflow.services.deletion import DeletionResult
from frameflow.services.project_folder import ProjectFolderUnavailable
from frameflow.services.source_view import build_source_summary, decode_cursor, encode_cursor

router = APIRouter(tags=["sources"])


@router.delete("/sources/{source_id}", response_model=DeletionResult, responses=ERROR_RESPONSES)
def delete_source(
    source_id: str, project: ProjectDep, ctx: ContextDep,
    delete_files: Annotated[bool, Query()],
) -> object:
    if not delete_files:
        raise ValidationFailed("Confirm deletion of the video and its generated files")
    return delete_from_context(ctx, project.id, source_id=source_id)


@router.get("/projects/{project_id}/sources", response_model=SourcePage, responses=ERROR_RESPONSES)
def list_sources(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    offset: Annotated[int | None, Query(ge=0)] = None,
    batch_id: UUIDStr | None = None,
    status: SourceStatus | None = None,
    search: str = "",
) -> SourcePage:
    """Newest first. Page with `offset` (numbered pages) or `cursor` (load more); `total` counts the filter."""
    if project_id != project.id:
        raise NotFound("Project not found")
    conn = ctx.db.connection()
    after = decode_cursor(cursor) if cursor and offset is None else None
    rows = list_sources_for_project(
        conn, project.id, limit=limit + 1, after=after, offset=offset,
        batch_id=batch_id, status=status, search=search,
    )
    total = count_sources_for_project(
        conn, project.id, batch_id=batch_id, status=status, search=search
    )
    more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for source in rows:
        enqueue_thumbnail_repair(ctx, source)
        items.append(SourceSummaryModel.of(build_source_summary(conn, source)))
    return SourcePage(
        items=items,
        next_cursor=encode_cursor(rows[-1].created_at, rows[-1].id) if more and rows else None,
        total=total,
    )


@router.get("/sources/{source_id}", response_model=SourceDetail, responses=ERROR_RESPONSES)
def source_detail(source_id: str, project: ProjectDep, ctx: ContextDep) -> SourceDetail:
    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    summary = build_source_summary(conn, source)
    enqueue_thumbnail_repair(ctx, source)
    jobs = sorted(
        list_jobs(conn, source_video_id=source.id),
        key=lambda j: (j.created_at, j.id),
        reverse=True,
    )
    extraction_config, pending_extraction = build_extraction_view(conn, source)
    video = (
        get_artifact_by_path(conn, source.project_id, source.source_path)
        if summary.source_artifact_id and source.source_path
        else None
    )
    return SourceDetail.model_validate(
        {
            **SourceSummaryModel.fields_of(summary),
            "source_size_bytes": video.size_bytes if video is not None else None,
            "jobs": jobs,
            "extraction_config": extraction_config,
            "pending_extraction": pending_extraction,
        }
    )


@router.post(
    "/sources/{source_id}/thumbnail/regenerate",
    response_model=SourceSummaryModel,
    responses=ERROR_RESPONSES,
)
def regenerate_source_thumbnail(source_id: str, project: ProjectDep, ctx: ContextDep) -> SourceSummaryModel:
    """Replace the card image with a sharp frame from the downloaded video."""
    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    if source.source_status != SourceStatus.downloaded or not source.thumbnail_path:
        raise ValidationFailed("Download the video before making a new thumbnail")
    if ctx.worker_lock is None:
        # Only the engine that owns the media folders may write scratch files and artifacts.
        raise ProjectBusy("Another FrameFlow window is handling media. Use that window")
    try:
        replaced = regenerate_thumbnail(ctx, source.id, project.id)
    except (ProjectFolderUnavailable, JobCancelled):
        raise ProjectBusy("The project folder is busy. Try again in a moment") from None
    except subprocess.TimeoutExpired:
        raise MediaTranscodeFailed("Making the thumbnail took too long") from None
    if not replaced:
        raise MediaTranscodeFailed("Could not make a thumbnail from this video")
    fresh = get_source_video_for_project(conn, source_id, project.id) or source
    return SourceSummaryModel.of(build_source_summary(conn, fresh))


# --- M3: extraction and separation ---


@router.get("/sources/{source_id}/logs", response_model=SourceLogs, responses=ERROR_RESPONSES)
def source_logs(source_id: str, project: ProjectDep, ctx: ContextDep) -> SourceLogs:
    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    jobs = sorted(list_jobs(conn, source_video_id=source.id), key=lambda j: (j.created_at, j.id), reverse=True)
    entries, truncated = read_video_logs(ctx.settings.app_data_dir, source.id)
    return SourceLogs(
        source_id=source.id,
        jobs=[job_view(ctx, job, project.id) for job in jobs[:50]],
        entries=[VideoLogEntry.model_validate(row) for row in entries],
        truncated=truncated or len(jobs) > 50,
    )


class ExtractionConfigPut(ApiModel):
    expected_revision: int | None  # None only when no config exists yet
    mode: ExtractionModeField
    region: NormalizedRect | None = None
    sample_fps: Annotated[float, Field(ge=0.5, le=5)] = 2.0
    ocr_merge_gap_ms: Annotated[int, Field(ge=0, le=10_000)] = 750
    asr_model_id: str | None = None
    ocr_model_id: str | None = None


class StartExtractionRequest(ApiModel):
    config_revision: int
    source_hash: Sha256Hex


class StartExtractionResponse(ApiModel):
    job_id: UUIDStr
    extraction_id: UUIDStr


class SeparateSourceRequest(ApiModel):
    model_id: str | None = None
    music_stream_index: Annotated[int, Field(ge=0)] | None = None


class JobCreatedResponse(ApiModel):
    job_id: UUIDStr


class ActivateExtractionRequest(ApiModel):
    expected_active_extraction_id: UUIDStr | None
    expected_editor_revision: int
    replace_edited: bool = False


class ActivateExtractionResponse(ApiModel):
    source_video_id: UUIDStr
    active_extraction_id: UUIDStr
    editor_revision: int


def _source(ctx: ContextDep, source_id: str, project_id: str) -> SourceVideo:
    source = get_source_video_for_project(ctx.db.connection(), source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    return source


def _check_model(registry: ModelRegistry, model_id: str | None, area: str, field: str) -> None:
    if model_id is None:
        return
    spec = next((s for s in registry.catalog if s.model_id == model_id), None)
    if spec is None or spec.area != area:
        raise ValidationFailed(
            "Unknown model for this area", field_errors={field: [f"Not a known {area} model"]}
        )


@router.put(
    "/sources/{source_id}/extraction-config",
    response_model=ExtractionConfig,
    responses=ERROR_RESPONSES,
)
def put_extraction_config(
    source_id: str,
    body: ExtractionConfigPut,
    project: ProjectDep,
    ctx: ContextDep,
    registry: RegistryDep,
) -> ExtractionConfig:
    source = _source(ctx, source_id, project.id)
    _check_model(registry, body.asr_model_id, "asr", "body.asr_model_id")
    _check_model(registry, body.ocr_model_id, "ocr", "body.ocr_model_id")
    if body.mode in ("ocr", "hybrid") and body.region is None:
        raise ValidationFailed(
            "OCR needs a subtitle region", field_errors={"body.region": ["Required for OCR"]}
        )
    with ctx.db.transaction() as tx:
        old = get_extraction_config(tx.conn, source.id)
        if old is None and body.expected_revision is not None:
            raise RevisionConflict(current_revision=0)
        if old is not None and body.expected_revision != old.revision:
            raise RevisionConflict(current_revision=old.revision)
        config = ExtractionConfig(
            source_video_id=source.id,
            revision=1 if old is None else old.revision + 1,
            source_hash=source.source_hash,
            updated_at=tx.now_iso,
            **body.model_dump(exclude={"expected_revision"}),
        )
        saved = upsert_extraction_config(
            tx, config, expected_revision=None if old is None else old.revision
        )
        if source.batch_id:
            bump_batch_revision(tx, source.batch_id)  # plan B: the batch view's setup status
        return saved


@router.post(
    "/sources/{source_id}/extract",
    response_model=StartExtractionResponse,
    status_code=202,
    responses=ERROR_RESPONSES,
)
def start_extraction(
    source_id: str,
    body: StartExtractionRequest,
    project: ProjectDep,
    ctx: ContextDep,
    registry: RegistryDep,
) -> StartExtractionResponse:
    source = _source(ctx, source_id, project.id)
    conn = ctx.db.connection()
    config = get_extraction_config(conn, source.id)
    if config is None or config.revision != body.config_revision:
        raise RevisionConflict(current_revision=config.revision if config else 0)
    require_downloaded(source)
    if body.source_hash != source.source_hash:
        raise SourceHashMismatch()
    prepared = prepare_extract_input(conn, source, config, registry)  # file/model checks
    with ctx.db.transaction() as tx:
        job, extraction = enqueue_extraction(
            tx,
            source_video_id=source.id,
            expected_config_revision=body.config_revision,
            source_hash=body.source_hash,
            prepared_input=prepared,
        )
    return StartExtractionResponse(job_id=job.id, extraction_id=extraction.id)


@router.post(
    "/sources/{source_id}/separate",
    response_model=JobCreatedResponse,
    status_code=202,
    responses=ERROR_RESPONSES,
)
def start_separation(
    source_id: str,
    body: SeparateSourceRequest,
    project: ProjectDep,
    ctx: ContextDep,
    registry: RegistryDep,
) -> JobCreatedResponse:
    source = _source(ctx, source_id, project.id)
    require_downloaded(source)
    _check_model(registry, body.model_id, "separation", "body.model_id")
    with ctx.db.transaction() as tx:
        job = enqueue_separation(
            tx, source=source, model_id=body.model_id, music_stream_index=body.music_stream_index
        )
    return JobCreatedResponse(job_id=job.id)


@router.post(
    "/sources/{source_id}/extractions/{extraction_id}/activate",
    response_model=ActivateExtractionResponse,
    responses=ERROR_RESPONSES,
)
def activate(
    source_id: str,
    extraction_id: str,
    body: ActivateExtractionRequest,
    project: ProjectDep,
    ctx: ContextDep,
) -> ActivateExtractionResponse:
    with ctx.db.transaction() as tx:
        result = activate_extraction(
            tx,
            project_id=project.id,
            source_video_id=source_id,
            extraction_id=extraction_id,
            expected_active_extraction_id=body.expected_active_extraction_id,
            expected_editor_revision=body.expected_editor_revision,
            replace_edited=body.replace_edited,
        )
    return ActivateExtractionResponse(
        source_video_id=result.source_video_id,
        active_extraction_id=result.active_extraction_id,
        editor_revision=result.editor_revision,
    )
