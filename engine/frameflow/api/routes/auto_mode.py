from fastapi import APIRouter

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.domain.auto_mode import AutoModeSettings, AutoModeStatus
from frameflow.services.auto_mode import read_status, save_settings

router = APIRouter(tags=["auto-mode"])


@router.get("/auto-mode", response_model=AutoModeStatus, responses=ERROR_RESPONSES)
def get_auto_mode(ctx: ContextDep) -> AutoModeStatus:
    return read_status(ctx)


@router.put("/auto-mode", response_model=AutoModeStatus, responses=ERROR_RESPONSES)
def put_auto_mode(body: AutoModeSettings, ctx: ContextDep) -> AutoModeStatus:
    return save_settings(ctx, body)
