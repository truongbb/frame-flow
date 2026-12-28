from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.routes.recap import _recap, job_response
from frameflow.api.schemas.recap import RecapJobResponse
from frameflow.errors import NotFound
from frameflow.services.recap.jobs import (
    cancel_recap_job,
    get_job,
    require_enabled,
    resume_recap_item,
    retry_recap_job,
)

router = APIRouter(prefix="/projects/{project_id}/recap/{recap_id}", tags=["recap"])


def scope(project_id: str, project: Any, ctx: ContextDep, recap_id: str) -> None:
    if project.id != project_id:
        raise NotFound("Project not found")
    _recap(ctx, project, recap_id)


@router.get("/jobs/{job_id}")
def status(
    project_id: str, recap_id: str, job_id: str, project: ProjectDep, ctx: ContextDep
) -> RecapJobResponse:
    scope(project_id, project, ctx, recap_id)
    return job_response(get_job(ctx.db.connection(), recap_id, job_id))


@router.post("/jobs/{job_id}/cancel")
def cancel(
    project_id: str, recap_id: str, job_id: str, project: ProjectDep, ctx: ContextDep
) -> RecapJobResponse:
    scope(project_id, project, ctx, recap_id)
    return job_response(cancel_recap_job(ctx, recap_id, job_id))


@router.post("/jobs/{job_id}/pause")
def pause(
    project_id: str, recap_id: str, job_id: str, project: ProjectDep, ctx: ContextDep
) -> RecapJobResponse:
    scope(project_id, project, ctx, recap_id)
    return job_response(cancel_recap_job(ctx, recap_id, job_id, pause=True))


@router.post("/jobs/{job_id}/retry")
def retry(
    project_id: str, recap_id: str, job_id: str, project: ProjectDep, ctx: ContextDep
) -> RecapJobResponse:
    require_enabled(ctx)
    scope(project_id, project, ctx, recap_id)
    return job_response(retry_recap_job(ctx, recap_id, job_id))


@router.post("/items/{item_id}/resume")
def resume(
    project_id: str, recap_id: str, item_id: str, project: ProjectDep, ctx: ContextDep
) -> RecapJobResponse:
    require_enabled(ctx)
    scope(project_id, project, ctx, recap_id)
    return job_response(resume_recap_item(ctx, item_id, recap_id, project_id=project.id))
