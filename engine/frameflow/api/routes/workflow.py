from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.workflow import SourceWorkflowPut, SourceWorkflowView
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.workflow import (
    effective_mode,
    get_source_workflow,
    get_workflow_settings,
    put_workflow_settings,
    set_source_workflow,
)
from frameflow.domain.workflow import WorkflowSettings
from frameflow.errors import NotFound

router = APIRouter(tags=["workflow"])


@router.get("/settings/workflow", response_model=WorkflowSettings, responses=ERROR_RESPONSES)
def read_workflow_settings(ctx: ContextDep) -> WorkflowSettings:
    return get_workflow_settings(ctx.db.connection())


@router.put("/settings/workflow", response_model=WorkflowSettings, responses=ERROR_RESPONSES)
def write_workflow_settings(body: WorkflowSettings, ctx: ContextDep) -> WorkflowSettings:
    with ctx.db.transaction() as tx:
        return put_workflow_settings(tx, body)


@router.put(
    "/sources/{source_id}/workflow", response_model=SourceWorkflowView, responses=ERROR_RESPONSES
)
def put_source_workflow(
    source_id: str, body: SourceWorkflowPut, project: ProjectDep, ctx: ContextDep
) -> SourceWorkflowView:
    if get_source_video_for_project(ctx.db.connection(), source_id, project.id) is None:
        raise NotFound("Source not found")
    with ctx.db.transaction() as tx:
        set_source_workflow(tx, source_id, mode=body.mode, note=body.note)
        mode, note = get_source_workflow(tx.conn, source_id)
        return SourceWorkflowView(
            mode=mode, effective_mode=effective_mode(tx.conn, source_id), note=note
        )
