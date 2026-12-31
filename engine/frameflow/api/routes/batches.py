"""Batch intake (M2) and batch view; start/render-ready are added by M5."""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Query

from frameflow.api.deletion import delete_from_context
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.batches import (
    BatchCreate,
    BatchCreateResponse,
    BatchListItem,
    BatchPage,
    BatchSourceItem,
    BatchView,
    IntakeItem,
    SourceReviewModel,
)
from frameflow.api.schemas.common import ApiModel
from frameflow.db.repositories.batches import get_batch_for_project
from frameflow.db.repositories.sources import list_sources_by_batch
from frameflow.db.rows import decode
from frameflow.domain.batch import Batch
from frameflow.domain.enums import BatchStatus
from frameflow.errors import AcknowledgementRequired, NotFound
from frameflow.services.deletion import DeletionResult
from frameflow.services.intake import create_batch_from_inputs
from frameflow.services.source_view import (
    SourcePhase,
    batch_progress,
    build_source_summary,
    decode_cursor,
    encode_cursor,
    source_phase,
)

router = APIRouter(tags=["batches"])


class BatchStartRequest(ApiModel):
    download_only: bool = False


@router.post(
    "/projects/{project_id}/batches",
    status_code=201,
    response_model=BatchCreateResponse,
    responses=ERROR_RESPONSES,
)
def create_batch(
    project_id: str, body: BatchCreate, project: ProjectDep, ctx: ContextDep
) -> BatchCreateResponse:
    if project_id != project.id:
        raise NotFound("Project not found")
    result = create_batch_from_inputs(
        ctx.db,
        project=project,
        inputs=list(body.inputs),
        preset_id=body.preset_id,
        use_default_preset=body.use_default_preset,
        app_data_dir=ctx.settings.app_data_dir,
        disabled_platforms=ctx.settings.disabled_platforms,
        name=body.name,
        voice_override=body.voice_override,
    )
    return BatchCreateResponse(
        batch=result.batch,
        items=[
            IntakeItem(
                index=i.index,
                outcome=i.outcome,
                source_id=i.source_id,
                existing_source_id=i.existing_source_id,
                error_code=i.error_code,
                message=i.message,
            )
            for i in result.items
        ],
    )


def _list_item(conn: sqlite3.Connection, batch: Batch) -> BatchListItem:
    phases = (source_phase(conn, s) for s in list_sources_by_batch(conn, batch.id))
    return BatchListItem.of(batch, batch_progress(phases))


@router.get("/projects/{project_id}/batches", response_model=BatchPage, responses=ERROR_RESPONSES)
def list_batches(
    project_id: str, project: ProjectDep, ctx: ContextDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    cursor: str | None = None,
    offset: Annotated[int | None, Query(ge=0)] = None,
    search: str = "",
    status: BatchStatus | None = None,
    phase: SourcePhase | None = None,
) -> BatchPage:
    """Newest first. Page with `offset` (numbered pages) or `cursor` (load more); `total` counts the filter.

    `phase` is derived, so filtering on it computes every matching batch; otherwise only the page's.
    """
    if project_id != project.id:
        raise NotFound("Project not found")
    conn = ctx.db.connection()
    where = "project_id=? AND instr(lower(name), lower(?))>0"
    args: list[object] = [project.id, search.strip()]
    if status is not None:
        where += " AND status=?"
        args.append(status.value)
    after = decode_cursor(cursor) if cursor and offset is None else None
    if phase is not None:
        found = [
            item
            for row in conn.execute(
                f"SELECT * FROM batches WHERE {where} ORDER BY created_at DESC, id DESC", args
            ).fetchall()
            if (b := decode(Batch, row)) is not None
            and (item := _list_item(conn, b)).phase == phase
        ]
        rest = [i for i in found if after is None or (i.created_at, i.id) < after][offset or 0 :]
        page = rest[:limit]
        return BatchPage(
            items=page,
            total=len(found),
            next_cursor=encode_cursor(page[-1].created_at, page[-1].id)
            if len(rest) > limit
            else None,
        )
    total = conn.execute(f"SELECT count(*) FROM batches WHERE {where}", args).fetchone()[0]
    page_args: list[object] = []
    if offset is not None:
        tail = " LIMIT ? OFFSET ?"
        page_args = [limit + 1, offset]
    else:
        if after is not None:
            where += " AND (created_at, id) < (?, ?)"
            args.extend(after)
        tail = " LIMIT ?"
        page_args = [limit + 1]
    rows = conn.execute(
        f"SELECT * FROM batches WHERE {where} ORDER BY created_at DESC, id DESC{tail}",
        [*args, *page_args],
    ).fetchall()
    items = [_list_item(conn, b) for row in rows[:limit] if (b := decode(Batch, row)) is not None]
    more = len(rows) > limit and bool(items)
    return BatchPage(
        items=items,
        total=total,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/batches/{batch_id}", response_model=BatchView, responses=ERROR_RESPONSES)
def batch_view(batch_id: str, project: ProjectDep, ctx: ContextDep) -> BatchView:
    conn = ctx.db.connection()
    batch = get_batch_for_project(conn, batch_id, project.id)
    if batch is None:
        raise NotFound("Batch not found")
    summaries = [build_source_summary(conn, s) for s in list_sources_by_batch(conn, batch.id)]
    progress = batch_progress(x.phase for x in summaries)
    return BatchView(
        batch=batch,
        sources=[
            BatchSourceItem(
                source=x.source,
                review=SourceReviewModel.of(x.review, exportable=x.exportable),
                setup_status=x.setup_status,
            )
            for x in summaries
        ],
        phase=progress.phase,
        rendered_count=progress.rendered_count,
    )


from dataclasses import asdict

from frameflow.api.routes.render import renderer
from frameflow.api.schemas.jobs import BatchStartResponse, RenderReadyRequest, RenderReadyResponse
from frameflow.jobs.chains import render_ready_sources, start_batch


@router.post(
    "/batches/{batch_id}/start", response_model=BatchStartResponse, responses=ERROR_RESPONSES
)
def batch_start(
    batch_id: str, project: ProjectDep, ctx: ContextDep, body: BatchStartRequest | None = None
) -> BatchStartResponse:
    with ctx.db.transaction() as tx:
        result = start_batch(
            tx,
            batch_id=batch_id,
            project_id=project.id,
            download_only=bool(body and body.download_only),
        )
        if ctx.worker is not None:
            tx.after_commit(ctx.worker.wake)
    return BatchStartResponse.model_validate(
        {
            "batch_id": result.batch.id,
            "batch_revision": result.batch.revision,
            "status": result.batch.status,
            "started": [asdict(s) for s in result.started],
            "skipped": [asdict(s) for s in result.skipped],
        }
    )


@router.post(
    "/batches/{batch_id}/render-ready",
    response_model=RenderReadyResponse,
    responses=ERROR_RESPONSES,
)
def batch_render_ready(
    batch_id: str, body: RenderReadyRequest, project: ProjectDep, ctx: ContextDep
) -> RenderReadyResponse:
    if get_batch_for_project(ctx.db.connection(), batch_id, project.id) is None:
        raise NotFound("Batch not found")
    results = render_ready_sources(
        ctx.db,
        project=project,
        batch_id=batch_id,
        source_ids=body.source_ids,
        renderer=renderer(ctx),
        after_commit=ctx.worker.wake if ctx.worker else None,
    )
    return RenderReadyResponse.model_validate(
        {"batch_id": batch_id, "results": [asdict(r) for r in results]}
    )


@router.delete("/batches/{batch_id}", response_model=DeletionResult, responses=ERROR_RESPONSES)
def delete_batch(
    batch_id: str, project: ProjectDep, ctx: ContextDep,
    delete_files: Annotated[bool, Query()],
) -> DeletionResult:
    if not delete_files:
        raise AcknowledgementRequired("Confirm deletion of the batch and its generated files")
    return delete_from_context(ctx, project.id, batch_id=batch_id)
