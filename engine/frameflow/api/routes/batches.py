"""Batch intake (M2) and batch view; start/render-ready are added by M5."""

from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.batches import (
    BatchCreate,
    BatchCreateResponse,
    BatchSourceItem,
    BatchView,
    IntakeItem,
    SourceReviewModel,
)
from frameflow.db.repositories.batches import get_batch_for_project
from frameflow.db.repositories.sources import list_sources_by_batch
from frameflow.errors import NotFound
from frameflow.services.intake import create_batch_from_inputs
from frameflow.services.source_view import compute_source_review

router = APIRouter(tags=["batches"])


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
        app_data_dir=ctx.settings.app_data_dir,
        disabled_platforms=ctx.settings.disabled_platforms,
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


@router.get("/batches/{batch_id}", response_model=BatchView, responses=ERROR_RESPONSES)
def batch_view(batch_id: str, project: ProjectDep, ctx: ContextDep) -> BatchView:
    conn = ctx.db.connection()
    batch = get_batch_for_project(conn, batch_id, project.id)
    if batch is None:
        raise NotFound("Batch not found")
    return BatchView(
        batch=batch,
        sources=[
            BatchSourceItem(source=s, review=SourceReviewModel.of(compute_source_review(conn, s)))
            for s in list_sources_by_batch(conn, batch.id)
        ],
    )
