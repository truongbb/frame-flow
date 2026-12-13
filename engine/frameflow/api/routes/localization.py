"""M4 translate and voice routes."""

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.localization import (
    LocalizationJobCreated,
    TranslateRequest,
    VoiceRequest,
)
from frameflow.media.localization.requests import request_translation, request_voice

router = APIRouter(tags=["localization"])


@router.post(
    "/sources/{source_id}/translate",
    status_code=202,
    response_model=LocalizationJobCreated,
    responses=ERROR_RESPONSES,
)
def translate_source(
    source_id: str, body: TranslateRequest, project: ProjectDep, ctx: ContextDep
) -> LocalizationJobCreated:
    return request_translation(ctx, project, source_id, body)


@router.post(
    "/sources/{source_id}/voice",
    status_code=202,
    response_model=LocalizationJobCreated,
    responses=ERROR_RESPONSES,
)
def voice_source(
    source_id: str, body: VoiceRequest, project: ProjectDep, ctx: ContextDep
) -> LocalizationJobCreated:
    return request_voice(ctx, project, source_id, body)
