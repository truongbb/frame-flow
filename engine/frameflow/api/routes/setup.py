from __future__ import annotations

from fastapi import APIRouter, Response
from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.routes.tools import RegistryDep
from frameflow.api.schemas.setup import SetupPut, SetupResponse, SourceStartRequest, SourceStartResponse
from frameflow.services.setup import save_setup
from frameflow.services.source_start import start_source

router = APIRouter(tags=["setup"])

@router.put("/sources/{source_id}/setup", response_model=SetupResponse, responses=ERROR_RESPONSES)
def put_setup(source_id: str, body: SetupPut, project: ProjectDep, ctx: ContextDep) -> SetupResponse:
    return SetupResponse.model_validate(save_setup(ctx.db, project_id=project.id, source_id=source_id, request=body))

@router.post("/sources/{source_id}/start", response_model=SourceStartResponse, status_code=202, responses=ERROR_RESPONSES)
def source_start(source_id: str, body: SourceStartRequest, response: Response, project: ProjectDep, ctx: ContextDep, registry: RegistryDep) -> SourceStartResponse:
    result = start_source(ctx.db, project_id=project.id, source_id=source_id, request=body, registry=registry, after_commit=ctx.worker.wake if ctx.worker else None)
    if not result["started"]:
        response.status_code = 200
    return SourceStartResponse.model_validate(result)
