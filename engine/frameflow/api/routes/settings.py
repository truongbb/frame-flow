"""Settings routes. M2: source cookie credentials; M4 adds provider routes."""

from __future__ import annotations

from typing import Annotated, Literal, get_args

from fastapi import APIRouter, File, Response, UploadFile

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.localization import (
    ProviderCredentialPut,
    ProviderCredentialState,
    ProviderSettingsPut,
    ProviderSettingsResponse,
)
from frameflow.api.schemas.tools import SourceCredentialView
from frameflow.db.repositories.source_credentials import get_source_credential
from frameflow.domain.credentials import SourceCredential
from frameflow.domain.enums import Platform
from frameflow.media.localization.provider_settings import (
    delete_provider_credential,
    provider_settings_view,
    put_provider_credential,
    replace_provider_settings,
)
from frameflow.media.sources.credentials import MAX_COOKIE_FILE_BYTES
from frameflow.media.sources.services import get_source_services

router = APIRouter(tags=["settings"])

CookiePlatform = Literal["bilibili", "douyin", "rednote", "tiktok", "facebook", "youtube"]
COOKIE_PLATFORMS: tuple[CookiePlatform, ...] = get_args(CookiePlatform)


def _view(platform: CookiePlatform, cred: SourceCredential | None) -> SourceCredentialView:
    return SourceCredentialView(
        platform=platform,
        present=cred is not None,
        kind=cred.kind if cred else None,
        status=cred.status if cred else None,
        imported_at=cred.imported_at if cred else None,
        last_success_at=cred.last_success_at if cred else None,
        last_failure_at=cred.last_failure_at if cred else None,
        last_failure_code=cred.last_failure_code if cred else None,
    )


@router.get(
    "/settings/source-credentials",
    response_model=list[SourceCredentialView],
    responses=ERROR_RESPONSES,
)
def list_credentials(ctx: ContextDep) -> list[SourceCredentialView]:
    conn = ctx.db.connection()
    return [_view(p, get_source_credential(conn, Platform(p))) for p in COOKIE_PLATFORMS]


@router.put(
    "/settings/source-credentials/{platform}",
    response_model=SourceCredentialView,
    responses=ERROR_RESPONSES,
)
def put_credential(
    platform: CookiePlatform, file: Annotated[UploadFile, File()], ctx: ContextDep
) -> SourceCredentialView:
    data = file.file.read(MAX_COOKIE_FILE_BYTES + 1)
    cred = get_source_services(ctx).credentials.import_cookies(Platform(platform), data)
    return _view(platform, cred)


@router.delete(
    "/settings/source-credentials/{platform}", status_code=204, responses=ERROR_RESPONSES
)
def delete_credential(platform: CookiePlatform, ctx: ContextDep) -> Response:
    get_source_services(ctx).credentials.delete(Platform(platform))
    return Response(status_code=204)


# --- M4: translation/TTS providers ------------------------------------------------------


@router.get(
    "/settings/providers", response_model=ProviderSettingsResponse, responses=ERROR_RESPONSES
)
def get_providers(ctx: ContextDep) -> ProviderSettingsResponse:
    return provider_settings_view(ctx)


@router.put(
    "/settings/providers", response_model=ProviderSettingsResponse, responses=ERROR_RESPONSES
)
def put_providers(body: ProviderSettingsPut, ctx: ContextDep) -> ProviderSettingsResponse:
    replace_provider_settings(ctx, body)
    return provider_settings_view(ctx)


@router.put(
    "/settings/providers/{provider_id}/credential",
    response_model=ProviderCredentialState,
    responses=ERROR_RESPONSES,
)
def put_provider_key(
    provider_id: str, body: ProviderCredentialPut, ctx: ContextDep
) -> ProviderCredentialState:
    return put_provider_credential(ctx, provider_id, body.value.get_secret_value())


@router.delete(
    "/settings/providers/{provider_id}/credential",
    response_model=ProviderCredentialState,
    responses=ERROR_RESPONSES,
)
def delete_provider_key(provider_id: str, ctx: ContextDep) -> ProviderCredentialState:
    return delete_provider_credential(ctx, provider_id)
