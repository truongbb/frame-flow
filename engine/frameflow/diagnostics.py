"""Actionable diagnostics issues for ``/capabilities`` and ``python -m frameflow doctor``.

``collect_issues`` is pure; ``gather_diagnostic_inputs`` does the cheap I/O (disk usage, a
write probe, a stat) on each call and reads the expensive probes from the startup cache.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.db.repositories.tool_installs import get_active_tool_install
from frameflow.media.tools import FfmpegTools, resolve_ffmpeg_tools
from frameflow.runtime import RuntimeInfo, detect_runtime

if TYPE_CHECKING:
    # Type-only: frameflow.api.capabilities imports DiagnosticIssue from this module.
    from frameflow.api.capabilities import BackendAvailability
    from frameflow.api.context import AppContext

LOW_DISK_BYTES = 20 * 1024**3

Severity = Literal["error", "warning", "info"]
Area = Literal[
    "ffmpeg",
    "yt-dlp",
    "ocr",
    "asr",
    "separation",
    "models",
    "encoder",
    "gpu",
    "storage",
    "security",
    "runtime",
    "translation",
    "tts",
]


class DiagnosticCode(StrEnum):
    FFMPEG_MISSING = "FFMPEG_MISSING"
    FFPROBE_MISSING = "FFPROBE_MISSING"
    FFMPEG_INTEGRITY_FAILED = "FFMPEG_INTEGRITY_FAILED"
    YTDLP_MISSING = "YTDLP_MISSING"
    BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"
    NO_MODELS_INSTALLED = "NO_MODELS_INSTALLED"
    MODELS_DIR_UNWRITABLE = "MODELS_DIR_UNWRITABLE"
    DISK_SPACE_LOW = "DISK_SPACE_LOW"
    ENCODER_UNAVAILABLE = "ENCODER_UNAVAILABLE"
    CPU_ENCODER_FALLBACK = "CPU_ENCODER_FALLBACK"
    CUDA_UNAVAILABLE = "CUDA_UNAVAILABLE"
    CREDENTIALS_DIR_NOT_PRIVATE = "CREDENTIALS_DIR_NOT_PRIVATE"
    RUNTIME_NOT_UTF8 = "RUNTIME_NOT_UTF8"
    LOCAL_PROVIDER_UNAVAILABLE = "LOCAL_PROVIDER_UNAVAILABLE"


class DiagnosticIssue(ApiModel):
    code: DiagnosticCode
    severity: Severity
    area: Area
    summary: str
    action: str


@dataclass(frozen=True)
class DiagnosticInputs:
    platform: str
    runtime: RuntimeInfo
    ffmpeg: FfmpegTools
    ffmpeg_integrity: str
    ytdlp_version: str | None
    backends: Mapping[str, BackendAvailability]
    models_installed: Sequence[bool]  # one per OCR/ASR ModelState: status == "installed"
    models_dir_writable: bool
    free_disk_bytes: int
    selected_encoder: str | None
    cuda_status: str
    credentials_dir_mode: int | None
    # Additive (M8 deviation): probe-derived checks wait until the startup probes settle,
    # so a request during startup never reports a missing encoder or backend that is
    # simply not probed yet.
    probes_complete: bool = True
    # Additive (M8 deviation): no encoder probe is registered until the render milestone
    # wires one; selected_encoder None then means "not probed", not "nothing works".
    encoder_probed: bool = True
    # Additive (local providers): configured keyless local providers that are not ready,
    # as (provider_id, role, reason code, hint). Ollama is not bundled.
    local_providers: Sequence[tuple[str, str, str, str]] = ()
    # Additive (ML runtime auto-install): state of the downloadable local processing libraries.
    ml_runtime_state: str = "not_needed"


_FFMPEG_ACTION = (
    "Reinstall FrameFlow. In development, set FRAMEFLOW_FFMPEG_DIR or put FFmpeg on PATH."
)
_BACKEND_ACTION = "Install a model in Settings → Models, then restart the engine from Diagnostics."
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_BACKEND_SEVERITY: dict[str, Severity] = {"ocr": "warning", "asr": "warning", "separation": "info"}
_BACKEND_LABEL = {"ocr": "OCR", "asr": "ASR", "separation": "Separation"}


def _issue(
    code: DiagnosticCode, severity: Severity, area: Area, summary: str, action: str
) -> DiagnosticIssue:
    return DiagnosticIssue(code=code, severity=severity, area=area, summary=summary, action=action)


def collect_issues(inputs: DiagnosticInputs) -> list[DiagnosticIssue]:
    """Pure rule table; sorted error, warning, info, then by code."""
    issues: list[DiagnosticIssue] = []
    if inputs.ffmpeg.ffmpeg is None:
        issues.append(
            _issue(
                DiagnosticCode.FFMPEG_MISSING,
                "error",
                "ffmpeg",
                "FFmpeg was not found.",
                _FFMPEG_ACTION,
            )
        )
    if inputs.ffmpeg.ffprobe is None:
        issues.append(
            _issue(
                DiagnosticCode.FFPROBE_MISSING,
                "error",
                "ffmpeg",
                "ffprobe was not found.",
                _FFMPEG_ACTION,
            )
        )
    if inputs.ytdlp_version is None:
        issues.append(
            _issue(
                DiagnosticCode.YTDLP_MISSING,
                "error",
                "yt-dlp",
                "No active yt-dlp is installed.",
                "Restart FrameFlow to restore the bundled yt-dlp, "
                "or roll back in Settings → Tools.",
            )
        )
    if inputs.models_installed and not any(inputs.models_installed):
        issues.append(
            _issue(
                DiagnosticCode.NO_MODELS_INSTALLED,
                "warning",
                "models",
                "No OCR or ASR model is installed.",
                "Open Settings → Models and install the model selected for your preset.",
            )
        )
    if not inputs.models_dir_writable:
        issues.append(
            _issue(
                DiagnosticCode.MODELS_DIR_UNWRITABLE,
                "error",
                "models",
                "The models folder cannot be written.",
                "Choose another models folder in Diagnostics.",
            )
        )
    if inputs.free_disk_bytes < LOW_DISK_BYTES:
        free = f"{inputs.free_disk_bytes / 1024**3:.1f}"
        issues.append(
            _issue(
                DiagnosticCode.DISK_SPACE_LOW,
                "warning",
                "storage",
                f"Less than 20 GiB free ({free} GiB).",
                "Free disk space or move the models folder to a larger drive.",
            )
        )
    if inputs.credentials_dir_mode is not None and inputs.credentials_dir_mode & 0o077:
        issues.append(
            _issue(
                DiagnosticCode.CREDENTIALS_DIR_NOT_PRIVATE,
                "error",
                "security",
                "The temporary credentials folder is readable by other users.",
                "Quit FrameFlow; it recreates the folder with owner-only access on next start.",
            )
        )
    if not inputs.runtime.utf8_mode and inputs.runtime.mechanism != "dev":
        issues.append(
            _issue(
                DiagnosticCode.RUNTIME_NOT_UTF8,
                "error",
                "runtime",
                "The engine is not running in UTF-8 mode.",
                "Reinstall FrameFlow.",
            )
        )
    if inputs.probes_complete:
        issues.extend(_probe_issues(inputs))
    return sorted(issues, key=lambda i: (_SEVERITY_ORDER[i.severity], i.code.value, i.area))


def _probe_issues(inputs: DiagnosticInputs) -> list[DiagnosticIssue]:
    issues: list[DiagnosticIssue] = []
    if inputs.ffmpeg_integrity == "mismatch":
        issues.append(
            _issue(
                DiagnosticCode.FFMPEG_INTEGRITY_FAILED,
                "error",
                "ffmpeg",
                "The bundled FFmpeg does not match its pinned hash.",
                "Reinstall FrameFlow; do not replace files inside the app.",
            )
        )
    runtime_missing = inputs.ml_runtime_state in ("missing", "mismatch", "damaged")
    if runtime_missing:
        damaged = inputs.ml_runtime_state == "damaged"
        issues.append(
            _issue(
                DiagnosticCode.BACKEND_UNAVAILABLE,
                "warning",
                "runtime",
                f"Local processing libraries are {'damaged' if damaged else 'not installed'}.",
                "Install them in Settings → Models.",
            )
        )
    for area in ("ocr", "asr", "separation"):
        state = inputs.backends.get(area)
        if state is None or state.status != "unavailable":
            continue
        if runtime_missing and state.detail == "not installed":
            continue  # one runtime issue instead of one per area
        area_name: Area = "ocr" if area == "ocr" else "asr" if area == "asr" else "separation"
        detail = state.detail or "unknown reason"
        issues.append(
            _issue(
                DiagnosticCode.BACKEND_UNAVAILABLE,
                _BACKEND_SEVERITY[area],
                area_name,
                f"{_BACKEND_LABEL[area]} is unavailable: {detail.rstrip('.')}.",
                _BACKEND_ACTION,
            )
        )
    if inputs.encoder_probed and inputs.selected_encoder is None:
        issues.append(
            _issue(
                DiagnosticCode.ENCODER_UNAVAILABLE,
                "error",
                "encoder",
                "No working video encoder was found.",
                "Reinstall FrameFlow; then open Diagnostics and copy the report.",
            )
        )
    elif inputs.encoder_probed and inputs.selected_encoder == "libx264":
        issues.append(
            _issue(
                DiagnosticCode.CPU_ENCODER_FALLBACK,
                "info",
                "encoder",
                "Rendering uses the CPU encoder (libx264).",
                "Renders will be slower; this is expected without a supported GPU.",
            )
        )
    for provider_id, role, reason, hint in inputs.local_providers:
        what = "Local translation (Ollama)" if role == "translation" else "Local voice (F5-TTS)"
        problem = (
            "its model is missing" if reason == "LOCAL_MODEL_MISSING" else "it is not available"
        )
        issues.append(
            _issue(
                DiagnosticCode.LOCAL_PROVIDER_UNAVAILABLE,
                "warning",
                "translation" if role == "translation" else "tts",
                f"{what} for provider {provider_id}: {problem}.",
                hint or "Open Settings → Providers for setup steps.",
            )
        )
    if inputs.platform == "windows" and inputs.cuda_status != "available":
        issues.append(
            _issue(
                DiagnosticCode.CUDA_UNAVAILABLE,
                "info",
                "gpu",
                "CUDA is not available.",
                "Install or update the NVIDIA driver to use GPU acceleration.",
            )
        )
    return issues


def _existing_ancestor(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return None


def models_dir_writable(models_dir: Path) -> bool:
    """Write probe that leaves nothing behind; a missing folder needs a writable parent."""
    if models_dir.exists():
        if not models_dir.is_dir():
            return False
        try:
            with tempfile.TemporaryFile(dir=models_dir, prefix=".frameflow-write-probe-"):
                pass
        except OSError:
            return False
        return True
    ancestor = _existing_ancestor(models_dir.parent)
    return ancestor is not None and ancestor.is_dir() and os.access(ancestor, os.W_OK | os.X_OK)


def free_disk_bytes(*paths: Path) -> int:
    """Smallest free space over the given locations (nearest existing ancestor of each)."""
    free: list[int] = []
    for path in paths:
        ancestor = _existing_ancestor(path)
        if ancestor is None:
            continue
        try:
            free.append(shutil.disk_usage(ancestor).free)
        except OSError:
            continue
    return min(free) if free else 0


def credentials_dir_mode(app_data_dir: Path) -> int | None:
    if sys.platform == "win32":
        return None
    try:
        return os.stat(app_data_dir / "tmp" / "credentials").st_mode & 0o777
    except OSError:
        return None  # not created yet (or unreadable): nothing to judge


def gather_diagnostic_inputs(ctx: AppContext) -> DiagnosticInputs:
    settings = ctx.settings
    probes = ctx.probes
    caps = probes.capabilities
    try:
        tool = get_active_tool_install(ctx.db.connection(), "yt-dlp")
    except sqlite3.Error:  # an unreadable database must not hide the other diagnostics
        tool = None
    models = [m for m in probes.live_models() if m.area in ("ocr", "asr")]
    platform_name = (
        caps.platform
        if caps
        else "darwin"
        if sys.platform == "darwin"
        else "windows"
        if sys.platform == "win32"
        else "linux"
    )
    return DiagnosticInputs(
        platform=platform_name,
        runtime=detect_runtime(),
        ffmpeg=resolve_ffmpeg_tools(settings),
        ffmpeg_integrity=probes.ffmpeg_integrity,
        ytdlp_version=tool.version if tool else None,
        backends=dict(probes.backends),
        models_installed=[m.status == "installed" for m in models],
        models_dir_writable=models_dir_writable(settings.models_path),
        free_disk_bytes=free_disk_bytes(settings.app_data_dir, settings.models_path),
        selected_encoder=probes.encoder,
        cuda_status=caps.cuda.status if caps else "unverified",
        credentials_dir_mode=credentials_dir_mode(settings.app_data_dir),
        probes_complete=probes.complete,
        encoder_probed=probes.selected_encoder_probe is not None,
        local_providers=local_provider_issues(ctx),
        ml_runtime_state=_ml_runtime_state(ctx),
    )


def _ml_runtime_state(ctx: AppContext) -> str:
    from frameflow.api.routes.runtime import current_view

    try:
        return current_view(ctx.db.connection()).state
    except sqlite3.Error:
        return "not_needed"


def local_provider_issues(ctx: AppContext) -> list[tuple[str, str, str, str]]:
    """Availability of configured keyless local providers (cheap: loopback probe, file stat)."""
    from frameflow.db.repositories.localization import list_provider_configs
    from frameflow.providers.runtime import (
        current_localization_runtime,
        localization_runtime_configured,
    )

    if not localization_runtime_configured():
        return []
    registry = current_localization_runtime().registry
    out: list[tuple[str, str, str, str]] = []
    try:
        configs = list_provider_configs(ctx.db.connection())
    except sqlite3.Error:
        return []
    for config in configs:
        try:
            spec = registry.get(config.adapter)
        except KeyError:
            continue
        if spec.availability is None:
            continue
        try:
            state = spec.availability(config)
        except Exception:  # noqa: BLE001 - a failing probe reads as unavailable
            out.append((config.provider_id, str(config.role), "LOCAL_PROVIDER_UNAVAILABLE", ""))
            continue
        if not state.available:
            out.append(
                (
                    config.provider_id,
                    str(config.role),
                    str(state.reason or "LOCAL_PROVIDER_UNAVAILABLE"),
                    state.detail or "",
                )
            )
    return out
