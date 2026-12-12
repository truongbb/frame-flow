"""Tool routes. M2: managed yt-dlp; M3 adds model routes."""

from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.tools import JobAccepted, ToolInstallView, ToolsState, YtDlpState
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.tool_installs import list_tool_installs
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.tools import ToolInstall
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.media.sources.services import get_source_services
from frameflow.tools.update import (
    active_update_job_id,
    rollback_candidate,
    rollback_ytdlp,
    tool_operation_lock,
)
from frameflow.tools.ytdlp import TOOL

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
def update_ytdlp(ctx: ContextDep) -> JobAccepted:
    with tool_operation_lock(ctx.settings.app_data_dir), ctx.db.transaction() as tx:
        existing = active_update_job_id(tx.conn)
        if existing is not None:
            return JobAccepted(job_id=existing)
        job = create_job(
            tx,
            kind=JobKind.tool_update,
            project_id=None,
            source_video_id=None,
            input_snapshot_hash=sha256_json({"tool": TOOL, "requested_at": tx.now_iso}),
        )
        enqueue_job(tx, job.id)
        return JobAccepted(job_id=job.id)


@router.post("/tools/yt-dlp/rollback", response_model=ToolsState, responses=ERROR_RESPONSES)
def rollback(ctx: ContextDep) -> ToolsState:
    services = get_source_services(ctx)
    rollback_ytdlp(
        ctx.db,
        services.tool,
        run=lambda argv: run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=60),
    )
    return _state(ctx)
