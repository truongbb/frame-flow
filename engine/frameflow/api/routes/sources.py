"""Source library routes (M2). M3 adds extraction routes to this module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.sources import SourceDetail, SourcePage, SourceSummaryModel
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.sources import get_source_video_for_project, list_sources_for_project
from frameflow.domain.enums import SourceStatus
from frameflow.domain.types import UUIDStr
from frameflow.errors import NotFound
from frameflow.services.source_view import build_source_summary, decode_cursor, encode_cursor

router = APIRouter(tags=["sources"])


@router.get("/projects/{project_id}/sources", response_model=SourcePage, responses=ERROR_RESPONSES)
def list_sources(
    project_id: str,
    project: ProjectDep,
    ctx: ContextDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    batch_id: UUIDStr | None = None,
    status: SourceStatus | None = None,
) -> SourcePage:
    if project_id != project.id:
        raise NotFound("Project not found")
    conn = ctx.db.connection()
    after = decode_cursor(cursor) if cursor else None
    rows = list_sources_for_project(
        conn, project.id, limit=limit + 1, after=after, batch_id=batch_id, status=status
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return SourcePage(
        items=[SourceSummaryModel.of(build_source_summary(conn, s)) for s in rows],
        next_cursor=encode_cursor(rows[-1].created_at, rows[-1].id) if more and rows else None,
    )


@router.get("/sources/{source_id}", response_model=SourceDetail, responses=ERROR_RESPONSES)
def source_detail(source_id: str, project: ProjectDep, ctx: ContextDep) -> SourceDetail:
    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    summary = build_source_summary(conn, source)
    jobs = sorted(
        list_jobs(conn, source_video_id=source.id),
        key=lambda j: (j.created_at, j.id),
        reverse=True,
    )
    return SourceDetail.model_validate({**SourceSummaryModel.fields_of(summary), "jobs": jobs})
