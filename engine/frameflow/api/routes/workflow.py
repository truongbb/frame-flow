from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.workflow import (
    SourceVoiceEnginePut,
    SourceVoiceEngineView,
    SourceWorkflowPut,
    SourceWorkflowView,
    VoiceEnginesView,
)
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.workflow import (
    effective_mode,
    effective_voice_engine,
    get_source_voice_engine,
    get_source_workflow,
    get_workflow_settings,
    put_workflow_settings,
    set_source_voice_engine,
    set_source_workflow,
)
from frameflow.domain.workflow import WorkflowSettings
from frameflow.errors import NotFound
from frameflow.media.localization.voice_engine import voice_engine_statuses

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


@router.get("/voice-engines", response_model=VoiceEnginesView, responses=ERROR_RESPONSES)
def read_voice_engines(ctx: ContextDep) -> VoiceEnginesView:
    return VoiceEnginesView(engines=voice_engine_statuses(ctx.db.connection()))


@router.put(
    "/sources/{source_id}/voice-engine",
    response_model=SourceVoiceEngineView,
    responses=ERROR_RESPONSES,
)
def put_source_voice_engine(
    source_id: str, body: SourceVoiceEnginePut, project: ProjectDep, ctx: ContextDep
) -> SourceVoiceEngineView:
    if get_source_video_for_project(ctx.db.connection(), source_id, project.id) is None:
        raise NotFound("Source not found")
    with ctx.db.transaction() as tx:
        set_source_voice_engine(tx, source_id, body.voice_engine)
        return SourceVoiceEngineView(
            voice_engine=get_source_voice_engine(tx.conn, source_id),
            effective_voice_engine=effective_voice_engine(tx.conn, source_id),
        )
