from fastapi import APIRouter

from frameflow.ai import content, runs
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.ai_runs import (
    AIContentChange,
    AIContentChanges,
    AIRevertRequest,
    AIRevertResponse,
    AIRunContinue,
    AIRunCreate,
    AIRunResume,
    AIRunSummary,
    AIRunsView,
    AIRunView,
)

router = APIRouter(tags=["AI runs"], responses=ERROR_RESPONSES)


@router.get("/sources/{source_id}/ai-runs")
def list_ai_runs(source_id: str, project: ProjectDep, ctx: ContextDep) -> AIRunsView:
    return AIRunsView(runs=runs.list_runs(ctx, project.id, source_id))


@router.post("/sources/{source_id}/ai-runs", status_code=201)
def create_ai_run(
    source_id: str, body: AIRunCreate, project: ProjectDep, ctx: ContextDep
) -> AIRunView:
    return runs.create_run(ctx, project.id, source_id, body)


@router.post("/sources/{source_id}/ai-runs/continue", status_code=201)
def continue_ai_run(
    source_id: str, body: AIRunContinue, project: ProjectDep, ctx: ContextDep
) -> AIRunView:
    return runs.continue_run(ctx, project.id, source_id, body.note)


@router.get("/ai-runs/{run_id}/summary")
def get_ai_run_summary(run_id: str, project: ProjectDep, ctx: ContextDep) -> AIRunSummary:
    return runs.run_summary(ctx, project.id, run_id)


@router.get("/ai-runs/{run_id}")
def get_ai_run(run_id: str, project: ProjectDep, ctx: ContextDep) -> AIRunView:
    return runs.get_run(ctx, project.id, run_id)


@router.post("/ai-runs/{run_id}/resume")
def resume_ai_run(
    run_id: str, project: ProjectDep, ctx: ContextDep, body: AIRunResume | None = None
) -> AIRunView:
    return runs.resume_run(ctx, project.id, run_id, body)


@router.post("/ai-runs/{run_id}/cancel")
def cancel_ai_run(run_id: str, project: ProjectDep, ctx: ContextDep) -> AIRunView:
    return runs.cancel_run(ctx, project.id, run_id)


@router.get("/ai-runs/{run_id}/changes")
def list_ai_changes(run_id: str, project: ProjectDep, ctx: ContextDep) -> AIContentChanges:
    return AIContentChanges(
        changes=[
            AIContentChange.model_validate(row)
            for row in content.list_changes(ctx, project.id, run_id)
        ]
    )


@router.post("/ai-runs/{run_id}/revert")
def revert_ai_change(
    run_id: str, body: AIRevertRequest, project: ProjectDep, ctx: ContextDep
) -> AIRevertResponse:
    return AIRevertResponse.model_validate(
        content.revert_change(
            ctx,
            project.id,
            run_id,
            body.command_id,
            body.expected_editor_revision,
        )
    )
