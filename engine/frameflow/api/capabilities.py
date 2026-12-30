import logging
import os
import platform
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import psutil

from frameflow.api.schemas.common import ApiModel

logger = logging.getLogger(__name__)
from frameflow.config import SidecarSettings, recap_enabled
from frameflow.diagnostics import DiagnosticIssue
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.runtime import FfmpegIntegrity, verify_ffmpeg_integrity


class ProbeResult(ApiModel):
    status: Literal["available", "unavailable", "unverified"]
    detail: str | None = None


class BackendAvailability(ProbeResult):
    backend: str | None = None


class ModelState(ApiModel):
    model_id: str
    area: Literal["ocr", "asr", "separation", "tts"]
    backend: str
    version: str
    size_bytes: int
    license: str
    default: bool
    status: Literal["installed", "not_installed", "corrupt"]
    installed_at: str | None = None
    install_job_id: str | None = None
    installable: bool = True
    unavailable_reason: str | None = None
    install_error_code: str | None = None
    install_error_detail: str | None = None


class GpuDevice(ApiModel):
    device: str  # "directml", "cuda" or "cpu"
    detail: str | None = None


class GpuPackStatus(ApiModel):
    status: Literal["unsupported", "not_installed", "installing", "ready", "failed"]
    detail: str | None = None
    # Windows build with an NVIDIA GPU: the UI may offer the install.
    offered: bool = False


class GpuStatus(ApiModel):
    """Which device OCR and speech recognition will use, and the NVIDIA GPU pack's state."""

    nvidia_gpu: str | None = None
    # Why OCR may not use DirectML (FRAMEFLOW_FORCE_CPU_OCR=1, or a crash in an earlier run).
    ocr_directml_disabled: str | None = None
    ocr: GpuDevice
    asr: GpuDevice
    cuda_pack: GpuPackStatus


def gpu_pack_status() -> GpuPackStatus:
    from frameflow.media import gpu_runtime

    state = gpu_runtime.pack_state()
    return GpuPackStatus(status=state.status, detail=state.detail, offered=gpu_runtime.pack_offered())


def probe_gpu_status() -> GpuStatus | None:
    try:
        from frameflow.media import gpu_runtime

        ocr, asr = gpu_runtime.ocr_device_report(), gpu_runtime.asr_device_report()
        return GpuStatus(
            nvidia_gpu=gpu_runtime.nvidia_gpu_name(),
            ocr_directml_disabled=gpu_runtime.directml_disabled_reason(),
            ocr=GpuDevice(device=ocr.device, detail=ocr.detail),
            asr=GpuDevice(device=asr.device, detail=asr.detail),
            cuda_pack=gpu_pack_status(),
        )
    except Exception:
        logger.exception("GPU status probe failed")
        return None


class CapabilitiesResponse(ApiModel):
    platform: Literal["darwin", "windows", "linux"]
    architecture: Literal["arm64", "x86_64"]
    cpu_count: int
    ram_bytes: int
    cuda: ProbeResult
    metal: ProbeResult
    videotoolbox: ProbeResult
    models: list[ModelState]
    # M8 additions; the /capabilities route fills them on every request.
    models_dir: str
    free_disk_bytes: int
    issues: list[DiagnosticIssue]
    ai_recap_studio: bool = False
    # Read live on every request (None if the probe failed).
    gpu: GpuStatus | None = None


def _output(argv: list[str]) -> str | None:
    try:
        p = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        return p.stdout if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def probe_capabilities(
    settings: SidecarSettings | None = None,
) -> tuple[CapabilitiesResponse, str | None]:
    # M2's resolver is the single FFmpeg lookup (R1): a configured directory never falls
    # back to PATH.
    resolved = resolve_ffmpeg_tools(settings) if settings else None
    ffmpeg = str(resolved.ffmpeg) if resolved and resolved.ffmpeg else None
    version = _output([ffmpeg, "-version"]) if ffmpeg else None
    encoders = _output([ffmpeg, "-hide_banner", "-encoders"]) if ffmpeg else None
    cuda = _output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    machine = platform.machine().lower()
    platform_name: Literal["darwin", "windows", "linux"] = (
        "darwin" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "linux"
    )
    arch: Literal["arm64", "x86_64"] = "arm64" if machine in {"arm64", "aarch64"} else "x86_64"
    return CapabilitiesResponse(
        platform=platform_name,
        architecture=arch,
        cpu_count=os.cpu_count() or 1,
        ram_bytes=psutil.virtual_memory().total,
        cuda=ProbeResult(
            status="available" if cuda else "unavailable", detail=cuda.strip() if cuda else None
        ),
        metal=ProbeResult(
            status="unverified" if platform_name == "darwin" and arch == "arm64" else "unavailable"
        ),
        videotoolbox=ProbeResult(
            status="unverified" if encoders and "h264_videotoolbox" in encoders else "unavailable"
        ),
        models=[],
        models_dir=str(settings.models_path) if settings else "",
        free_disk_bytes=0,
        issues=[],
        ai_recap_studio=recap_enabled(settings) if settings else False,
    ), version.splitlines()[0] if version else None


@dataclass
class CapabilityProbes:
    backend_probes: dict[str, Callable[[], BackendAvailability]] = field(default_factory=dict)
    selected_encoder_probe: Callable[[], str | None] | None = None
    capabilities: CapabilitiesResponse | None = None
    ffmpeg_version: str | None = None
    backends: dict[str, BackendAvailability] = field(default_factory=dict)
    encoder: str | None = None
    complete: bool = False
    models_provider: Callable[[], list[ModelState]] | None = None
    # "unpinned" until the probe thread has hashed the bundled binaries (M8).
    ffmpeg_integrity: FfmpegIntegrity = "unpinned"
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def set_models_provider(self, provider: Callable[[], list[ModelState]]) -> None:
        self.models_provider = provider

    def live_models(self) -> list[ModelState]:
        if self.models_provider is None:
            return []
        try:
            return self.models_provider()
        except Exception:
            logger.exception("Model state provider failed")
            return []

    def register_backend_probe(
        self, area: Literal["ocr", "asr", "separation"], probe: Callable[[], BackendAvailability]
    ) -> None:
        self.backend_probes[area] = probe

    def set_selected_encoder_probe(self, probe: Callable[[], str | None]) -> None:
        self.selected_encoder_probe = probe

    def run(self, settings: SidecarSettings) -> None:
        caps, version = probe_capabilities(settings)
        results: dict[str, BackendAvailability] = {}
        for area in ("ocr", "asr", "separation"):
            try:
                results[area] = (
                    self.backend_probes[area]()
                    if area in self.backend_probes
                    else BackendAvailability(status="unavailable", detail="not installed")
                )
            except Exception:
                logger.exception("Backend capability probe failed")
                results[area] = BackendAvailability(
                    status="unavailable", detail="Probe failed; see diagnostics"
                )
        try:
            encoder = self.selected_encoder_probe() if self.selected_encoder_probe else None
        except Exception:
            logger.exception("Encoder capability probe failed")
            encoder = None
        try:
            integrity = verify_ffmpeg_integrity(resolve_ffmpeg_tools(settings), settings.ffmpeg_dir)
        except Exception:
            logger.exception("FFmpeg integrity probe failed")
            integrity = "mismatch"
        with self._lock:
            self.capabilities = caps
            self.ffmpeg_version = version
            self.backends = results
            self.encoder = encoder
            self.ffmpeg_integrity = integrity
            self.complete = True
