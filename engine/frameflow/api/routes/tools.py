"""Tool routes. M2: managed yt-dlp; M3: local ML models."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response

from frameflow.api.capabilities import ModelState
from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.api.schemas.tools import (
    JobAccepted,
    ToolInstallView,
    ToolsState,
    YtDlpState,
    YtDlpUpdate,
    YtDlpVersions,
    YtDlpVersionView,
)
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.tool_installs import list_tool_installs
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.tools import ToolInstall
from frameflow.errors import BackendUnavailable, ToolUpdateFailed, ToolUpdateInProgress
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.logging.redaction import redact
from frameflow.media.models.catalog import MODEL_CATALOG
from frameflow.media.models.handler import (
    active_install_job,
    enqueue_model_install,
    install_input_hash,
    latest_install_job,
)
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.sources.services import get_source_services
from frameflow.services.model_removal import remove_model
from frameflow.tools.update import (
    active_update_job_id,
    install_verified,
    rollback_candidate,
    rollback_ytdlp,
    tool_operation_lock,
)
from frameflow.tools.ytdlp import TOOL, version_ok, ytdlp_asset_name

router = APIRouter(tags=["tools"])


def _view(install: ToolInstall | None) -> ToolInstallView | None:
    if install is None:
        return None
    return ToolInstallView(
        id=install.id,
        version=install.version,
        sha256=install.sha256,
        installed_at=install.installed_at,
        is_active=install.is_active,
    )


def _state(ctx: ContextDep) -> ToolsState:
    services = get_source_services(ctx)
    conn = ctx.db.connection()
    installs = sorted(
        list_tool_installs(conn, TOOL), key=lambda i: (i.installed_at, i.version), reverse=True
    )
    active = next((i for i in installs if i.is_active), None)
    job_id = active_update_job_id(conn)
    return ToolsState(
        ytdlp=YtDlpState(
            active=_view(active),
            previous=_view(rollback_candidate(conn, services.tool)),
            installs=[v for v in (_view(i) for i in installs) if v is not None],
            update_job=get_job(conn, job_id) if job_id else None,
        )
    )


@router.get("/tools", response_model=ToolsState, responses=ERROR_RESPONSES)
def tools(ctx: ContextDep) -> ToolsState:
    return _state(ctx)


@router.post(
    "/tools/yt-dlp/update", status_code=202, response_model=JobAccepted, responses=ERROR_RESPONSES
)
def update_ytdlp(ctx: ContextDep, body: YtDlpUpdate | None = None) -> JobAccepted:
    version = body.version if body else None
    with tool_operation_lock(ctx.settings.app_data_dir), ctx.db.transaction() as tx:
        existing = active_update_job_id(tx.conn)
        if existing is not None:
            if (get_job_input(tx.conn, existing) or {}).get("version") != version:
                raise ToolUpdateInProgress(
                    "A yt-dlp update is queued or running", job_id=existing
                )
            return JobAccepted(job_id=existing)
        job = create_job(
            tx,
            kind=JobKind.tool_update,
            project_id=None,
            source_video_id=None,
            input_snapshot_hash=sha256_json(
                {"tool": TOOL, "requested_at": tx.now_iso, "version": version}
            ),
        )
        if version is not None:
            set_job_input(tx, job.id, {"version": version})
        enqueue_job(tx, job.id)
        return JobAccepted(job_id=job.id)


@router.get("/tools/yt-dlp/versions", response_model=YtDlpVersions, responses=ERROR_RESPONSES)
def ytdlp_versions(ctx: ContextDep) -> YtDlpVersions:
    services = get_source_services(ctx)
    installs = {
        i.version: i
        for i in list_tool_installs(ctx.db.connection(), TOOL)
        if install_verified(services.tool, i)
    }
    published: dict[str, str | None] = {}
    online = True
    try:
        published = {
            r.version: r.published_at
            for r in services.releases.recent()
            if version_ok(r.version) and ytdlp_asset_name() in r.assets
        }
    except ToolUpdateFailed:
        online = False
    versions = sorted(
        {*installs, *published}, key=lambda v: [int(n) for n in v.split(".")], reverse=True
    )
    return YtDlpVersions(
        versions=[
            YtDlpVersionView(
                version=v,
                published_at=published.get(v),
                installed=v in installs,
                is_active=v in installs and installs[v].is_active,
            )
            for v in versions
        ],
        online=online,
    )


@router.post("/tools/yt-dlp/rollback", response_model=ToolsState, responses=ERROR_RESPONSES)
def rollback(ctx: ContextDep) -> ToolsState:
    services = get_source_services(ctx)
    rollback_ytdlp(
        ctx.db,
        services.tool,
        run=lambda argv: run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=60),
    )
    return _state(ctx)


# --- M3: local ML models ---


def get_model_registry(ctx: ContextDep) -> ModelRegistry:
    """FastAPI dependency (tests override it); cached on the app context."""
    if ctx.model_registry is None:
        ctx.model_registry = ModelRegistry(ctx.settings.models_path, MODEL_CATALOG, db=ctx.db)
    return ctx.model_registry


RegistryDep = Annotated[ModelRegistry, Depends(get_model_registry)]


class ModelsResponse(ApiModel):
    models: list[ModelState]


class ModelInstallResponse(ApiModel):
    model_id: str
    status: Literal["installed", "installing"]
    job_id: str | None


def _with_job(registry: ModelRegistry, state: ModelState) -> ModelState:
    from frameflow.media.tts_local.vieneu_runtime import UNAVAILABLE_REASONS
    input_hash = install_input_hash(registry, state.model_id)
    conn = registry.db.connection()
    job = active_install_job(conn, input_hash)
    latest = latest_install_job(conn, input_hash) if job is None and state.status != "installed" else None
    failure = latest if (
        latest and latest.state == "failed" and latest.error_detail not in UNAVAILABLE_REASONS
    ) else None
    return state.model_copy(update={
        "install_job_id": job.id if job else None,
        "install_error_code": failure.error_code if failure else None,
        "install_error_detail": redact(failure.error_detail) if failure and failure.error_detail else None,
    })


@router.get("/models", response_model=ModelsResponse, responses=ERROR_RESPONSES)
def models(registry: RegistryDep, ctx: ContextDep) -> ModelsResponse:
    return ModelsResponse(models=[_with_job(registry, _runtime_state(registry, s, ctx)) for s in registry.list_states()])


@router.post(
    "/models/{model_id}/install",
    response_model=ModelInstallResponse,
    status_code=202,
    responses={**ERROR_RESPONSES, 200: {"model": ModelInstallResponse}},
)
def install(model_id: str, registry: RegistryDep, response: Response, ctx: ContextDep) -> ModelInstallResponse:
    state = _runtime_state(registry, registry.state(model_id), ctx)
    if not state.installable:
        raise BackendUnavailable(state.unavailable_reason or "This model is unavailable on this computer")
    # state() checks sizes only; a same-size corruption must still be repairable.
    if state.status == "installed" and registry.is_intact(model_id):
        response.status_code = 200
        return ModelInstallResponse(model_id=model_id, status="installed", job_id=None)
    with registry.db.transaction() as tx:
        job = enqueue_model_install(tx, model_id, registry=registry)
    return ModelInstallResponse(model_id=model_id, status="installing", job_id=job.id)


@router.delete("/models/{model_id}", response_model=ModelState, responses=ERROR_RESPONSES)
def remove(model_id: str, registry: RegistryDep) -> ModelState:
    """Remove an installed model and its files; 409 MODEL_IN_USE while something may need it."""
    return remove_model(registry, model_id)


def _runtime_state(registry: ModelRegistry, state: ModelState, ctx: ContextDep) -> ModelState:
    from frameflow.media.tts_local.vieneu_runtime import (
        vieneu_install_unavailable_reason,
        vieneu_lock_path,
        vieneu_runtime_installed,
    )
    if registry.get_spec(state.model_id).runtime != "vieneu":
        return state
    reason = vieneu_install_unavailable_reason(ctx.settings)
    state = state.model_copy(update={"installable": reason is None, "unavailable_reason": reason})
    if (state.status == "installed"
            and not vieneu_runtime_installed(ctx.settings.app_data_dir, vieneu_lock_path(ctx.settings))):
        return state.model_copy(update={"status": "corrupt"})
    return state
