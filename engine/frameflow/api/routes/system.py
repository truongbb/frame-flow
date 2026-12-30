import os

from fastapi import APIRouter, BackgroundTasks, Request

from frameflow import __version__
from frameflow.api.capabilities import (
    BackendAvailability,
    CapabilitiesResponse,
    GpuPackStatus,
    GpuStatus,
    gpu_pack_status,
    probe_capabilities,
    probe_gpu_status,
)
from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.api.version import API_VERSION
from frameflow.db.migrate import SCHEMA_VERSION
from frameflow.db.repositories.tool_installs import get_active_tool_install
from frameflow.diagnostics import collect_issues, gather_diagnostic_inputs
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.optional_runtime import RuntimeInstallState, installation_state, retry_installation
from frameflow.runtime import (
    FfmpegIntegrity,
    FfmpegSource,
    RuntimeInfo,
    detect_runtime,
    ffmpeg_source,
)

router = APIRouter(tags=["system"])


class HealthResponse(ApiModel):
    app_version: str
    api_version: int
    pid: int
    schema_version: int
    ffmpeg_version: str | None
    ytdlp_version: str | None
    ocr: BackendAvailability
    asr: BackendAvailability
    separation: BackendAvailability
    selected_encoder: str | None
    probes_complete: bool = False
    runtime: RuntimeInfo
    ffmpeg_source: FfmpegSource
    ffmpeg_integrity: FfmpegIntegrity
    local_runtime: RuntimeInstallState | None = None


@router.get("/health", response_model=HealthResponse, responses=ERROR_RESPONSES)
def health(ctx: ContextDep) -> HealthResponse:
    probes = ctx.probes
    fallback = BackendAvailability(status="unavailable", detail="not installed")
    tool = get_active_tool_install(ctx.db.connection(), "yt-dlp")
    return HealthResponse(
        app_version=__version__,
        api_version=API_VERSION,
        pid=os.getpid(),
        schema_version=SCHEMA_VERSION,
        ffmpeg_version=probes.ffmpeg_version,
        ytdlp_version=tool.version if tool else None,
        ocr=probes.backends.get("ocr", fallback),
        asr=probes.backends.get("asr", fallback),
        separation=probes.backends.get("separation", fallback),
        selected_encoder=probes.encoder,
        probes_complete=probes.complete,
        runtime=detect_runtime(),
        ffmpeg_source=ffmpeg_source(ctx.settings, resolve_ffmpeg_tools(ctx.settings)),
        ffmpeg_integrity=probes.ffmpeg_integrity,
        local_runtime=installation_state(),
    )


@router.post("/local-runtime/retry", response_model=RuntimeInstallState, responses=ERROR_RESPONSES)
def retry_local_runtime() -> RuntimeInstallState:
    return retry_installation()


@router.get("/capabilities", response_model=CapabilitiesResponse, responses=ERROR_RESPONSES)
def capabilities(ctx: ContextDep) -> CapabilitiesResponse:
    base = ctx.probes.capabilities or probe_capabilities(ctx.settings)[0]
    inputs = gather_diagnostic_inputs(ctx)
    # Model installation state, disk space and issues are read live, never from the
    # startup cache.
    return base.model_copy(
        update={
            "models": ctx.probes.live_models(),
            "models_dir": str(ctx.settings.models_path),
            "free_disk_bytes": inputs.free_disk_bytes,
            "issues": collect_issues(inputs),
            "gpu": probe_gpu_status(),
        }
    )


@router.post("/gpu-pack/install", response_model=GpuPackStatus, responses=ERROR_RESPONSES)
def install_gpu_pack() -> GpuPackStatus:
    """Start installing the NVIDIA GPU pack (Windows with an NVIDIA GPU); also a retry."""
    from frameflow.media import gpu_runtime

    if gpu_runtime.pack_offered():
        gpu_runtime.install_pack()
    return gpu_pack_status()


@router.post("/gpu/directml/reset", response_model=GpuStatus | None, responses=ERROR_RESPONSES)
def reset_directml() -> GpuStatus | None:
    """Re-enable OCR on DirectML after the crash guard turned it off."""
    from frameflow.media import gpu_runtime

    gpu_runtime.reset_directml()
    return probe_gpu_status()


@router.get("/gpu-pack", response_model=GpuPackStatus, responses=ERROR_RESPONSES)
def get_gpu_pack() -> GpuPackStatus:
    return gpu_pack_status()


@router.post("/shutdown", status_code=202, responses=ERROR_RESPONSES)
def shutdown(request: Request, tasks: BackgroundTasks) -> dict[str, str]:
    from frameflow.media.gpu_runtime import directml_engine_stopping

    directml_engine_stopping()

    def stop() -> None:
        server = getattr(request.app.state, "server", None)
        if server is not None:
            server.should_exit = True

    tasks.add_task(stop)
    return {"status": "shutting_down"}
