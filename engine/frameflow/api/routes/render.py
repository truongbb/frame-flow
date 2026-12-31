"""Render and preview enqueue routes."""

from fastapi import APIRouter

from frameflow.api.context import AppContext
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.render import RenderEnqueueRequest, RenderEnqueueResponse
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.project import Project
from frameflow.domain.types import UUIDStr
from frameflow.errors import NotFound
from frameflow.jobs.batch_status import refresh_source_batch
from frameflow.media.render import RENDERER_VERSION
from frameflow.media.render.encoder import ffmpeg_version
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.services.render import (
    RenderPurpose,
    create_render_snapshot_and_job,
    prepare_render_inputs,
)

router = APIRouter(tags=["render"])


def renderer(ctx: ContextDep) -> dict[str, str]:
    return {
        "renderer_version": RENDERER_VERSION,
        "ffmpeg_version": ffmpeg_version(resolve_ffmpeg_tools(ctx.settings)),
    }


def enqueue_render(
    source_id: UUIDStr,
    body: RenderEnqueueRequest,
    project: Project,
    ctx: AppContext,
    purpose: RenderPurpose,
) -> RenderEnqueueResponse:
    if get_source_video_for_project(ctx.db.connection(), source_id, project.id) is None:
        raise NotFound("Source not found")
    metadata = renderer(ctx)
    prepared = prepare_render_inputs(ctx.db, project)
    with ctx.db.transaction() as tx:
        snap, job = create_render_snapshot_and_job(
            tx,
            project=project,
            source_id=source_id,
            expected_editor_revision=body.expected_editor_revision,
            voice_artifact_ids=body.voice_artifact_ids,
            purpose=purpose,
            prepared=prepared,
            renderer=metadata,
        )
        refresh_source_batch(tx, source_id)
        if ctx.worker is not None:
            tx.after_commit(ctx.worker.wake)
    return RenderEnqueueResponse(snapshot_id=snap.id, job_id=job.id, job_revision=job.revision)


@router.post(
    "/sources/{source_id}/render",
    status_code=202,
    response_model=RenderEnqueueResponse,
    responses=ERROR_RESPONSES,
)
def render(
    source_id: str, body: RenderEnqueueRequest, project: ProjectDep, ctx: ContextDep
) -> RenderEnqueueResponse:
    return enqueue_render(source_id, body, project, ctx, "final")


@router.post(
    "/sources/{source_id}/preview-render",
    status_code=202,
    response_model=RenderEnqueueResponse,
    responses=ERROR_RESPONSES,
)
def preview_render(
    source_id: str, body: RenderEnqueueRequest, project: ProjectDep, ctx: ContextDep
) -> RenderEnqueueResponse:
    return enqueue_render(source_id, body, project, ctx, "preview")
