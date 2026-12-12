"""Choose a working H.264 encoder by a real encode probe; read the FFmpeg version.

Discovery of the executables is M2's ``frameflow.media.tools``; subprocesses go
through M2's cancellable runner and ffprobe parsing through M2's ``probe_media``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from frameflow.domain.render import OutputSettings
from frameflow.errors import EncoderUnavailable, FfmpegUnavailable, FrameFlowError
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.media.probe import probe_media
from frameflow.media.tools import FfmpegTools

EncoderName = Literal["h264_videotoolbox", "h264_nvenc", "libx264"]
KNOWN_ENCODERS: tuple[EncoderName, ...] = ("h264_videotoolbox", "h264_nvenc", "libx264")
ENCODER_ENV = "FRAMEFLOW_RENDER_ENCODER"
MIN_FFMPEG_MAJOR = 7
REQUIRED_RENDER_FILTERS = frozenset(
    {
        "aformat",
        "amix",
        "anullsrc",
        "apad",
        "atempo",
        "atrim",
        "colorchannelmixer",
        "crop",
        "drawbox",
        "drawtext",
        "format",
        "gblur",
        "hflip",
        "overlay",
        "pad",
        "scale",
        "setpts",
        "setsar",
        "split",
        "subtitles",
        "volume",
    }
)

_CPU_PRESETS = {"fast": "veryfast", "balanced": "medium", "quality": "slow"}
_NVENC_PRESETS = {"fast": "p3", "balanced": "p5", "quality": "p7"}
_HW_DEFAULT_KBPS = {"fast": 4000, "balanced": 6000, "quality": 10000}
_PREVIEW_KBPS = 1500
_VERSION_RE = re.compile(rb"ffmpeg version n?(\d+)\.(\d+)")

_version_cache: dict[tuple[str, int, int], str] = {}
_filters_cache: dict[tuple[str, int, int], frozenset[str]] = {}
_version_lock = threading.Lock()


@dataclass(frozen=True)
class EncoderChoice:
    name: EncoderName
    hardware: bool


def _run(argv: list[str], *, timeout_s: float | None = None) -> subprocess.CompletedProcess[bytes]:
    return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=timeout_s)


def _require(tools: FfmpegTools) -> tuple[Path, Path]:
    try:
        return tools.require()
    except FrameFlowError as exc:  # ToolNotInstalled
        raise FfmpegUnavailable() from exc


def ffmpeg_version(tools: FfmpegTools) -> str:
    """``"<major>.<minor>"`` of the configured FFmpeg; FfmpegUnavailable if missing or < 7."""
    ffmpeg, _ = _require(tools)
    try:
        st = ffmpeg.stat()
    except OSError as exc:
        raise FfmpegUnavailable() from exc
    key = (str(ffmpeg), st.st_mtime_ns, st.st_size)
    with _version_lock:
        cached = _version_cache.get(key)
    if cached is not None:
        return cached
    try:
        cp = _run([str(ffmpeg), "-hide_banner", "-version"], timeout_s=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FfmpegUnavailable("FFmpeg could not be started") from exc
    match = _VERSION_RE.search(cp.stdout) if cp.returncode == 0 else None
    if match is None:
        raise FfmpegUnavailable("FFmpeg version could not be determined")
    major, minor = int(match.group(1)), int(match.group(2))
    if major < MIN_FFMPEG_MAJOR:
        raise FfmpegUnavailable(f"FFmpeg {MIN_FFMPEG_MAJOR}.0 or newer is required")
    version = f"{major}.{minor}"
    with _version_lock:
        _version_cache[key] = version
    return version


def missing_render_filters(tools: FfmpegTools) -> tuple[str, ...]:
    """Filters the render plan needs that this FFmpeg build lacks (sorted; empty = all present).

    Builds without libass (``subtitles``) or libfreetype (``drawtext``) exist (for
    example Homebrew's default ``ffmpeg``); callers report them instead of failing
    mid-render.
    """
    ffmpeg, _ = _require(tools)
    try:
        st = ffmpeg.stat()
    except OSError as exc:
        raise FfmpegUnavailable() from exc
    key = (str(ffmpeg), st.st_mtime_ns, st.st_size)
    with _version_lock:
        cached = _filters_cache.get(key)
    if cached is None:
        try:
            cp = _run([str(ffmpeg), "-hide_banner", "-filters"], timeout_s=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FfmpegUnavailable("FFmpeg could not be started") from exc
        if cp.returncode != 0:
            raise FfmpegUnavailable("FFmpeg filters could not be listed")
        cached = frozenset(
            parts[1]
            for line in cp.stdout.decode("utf-8", "replace").splitlines()
            if len(parts := line.split()) >= 3 and "->" in parts[2]
        )
        with _version_lock:
            _filters_cache[key] = cached
    return tuple(sorted(REQUIRED_RENDER_FILTERS - cached))


def default_encoder_candidates(platform: str = sys.platform) -> tuple[str, ...]:
    if platform == "darwin":
        return ("h264_videotoolbox", "libx264")
    if platform == "win32":
        return ("h264_nvenc", "libx264")
    return ("libx264",)


def encoder_args(choice: EncoderChoice, output: OutputSettings, *, preview: bool) -> list[str]:
    """Video encoder argv fragment; always ends with ``-pix_fmt yuv420p``.

    The application quality label is mapped per encoder and never passed through.
    """
    quality = output.quality_preset
    kbps = output.video_bitrate_kbps
    if choice.name == "libx264":
        args = ["-c:v", "libx264", "-preset", "veryfast" if preview else _CPU_PRESETS[quality]]
        if kbps is not None and not preview:
            # libx264 ignores -b:v when -crf is set, so a configured bitrate replaces CRF.
            args += ["-b:v", f"{kbps}k"]
        else:
            args += ["-crf", "28" if preview else "20"]
    elif choice.name == "h264_videotoolbox":
        rate = _PREVIEW_KBPS if preview else (kbps or _HW_DEFAULT_KBPS[quality])
        args = ["-c:v", "h264_videotoolbox", "-b:v", f"{rate}k"]
    elif choice.name == "h264_nvenc":
        rate = _PREVIEW_KBPS if preview else (kbps or _HW_DEFAULT_KBPS[quality])
        preset = _NVENC_PRESETS["fast" if preview else quality]
        args = ["-c:v", "h264_nvenc", "-preset", preset, "-b:v", f"{rate}k"]
    else:  # pragma: no cover - guarded by the Literal type
        raise ValueError(f"Unknown encoder {choice.name!r}")
    return [*args, "-pix_fmt", "yuv420p"]


def _probe_encoder(ffmpeg: Path, ffprobe: Path, name: EncoderName, work_dir: Path) -> bool:
    """Encode 0.5 s of test video with the preview and final args; both must be H.264."""
    choice = EncoderChoice(name=name, hardware=name != "libx264")
    output = OutputSettings()
    for purpose, preview in (("preview", True), ("final", False)):
        dest = work_dir / f"encprobe-{name}-{purpose}.mp4"
        argv = [
            str(ffmpeg),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=30",
            "-t",
            "0.5",
            *encoder_args(choice, output, preview=preview),
            "-an",
            "-f",
            "mp4",
            str(dest),
        ]
        try:
            cp = _run(argv, timeout_s=60)
            if cp.returncode != 0 or not dest.is_file():
                return False
            probe = probe_media(ffprobe, dest, _run)
        except (FrameFlowError, OSError, subprocess.TimeoutExpired):
            return False
        finally:
            dest.unlink(missing_ok=True)
        if probe.video is None or probe.video.codec_name != "h264":
            return False
    return True


def select_encoder(
    tools: FfmpegTools, work_dir: Path, *, candidates: Sequence[str] | None = None
) -> EncoderChoice:
    """First candidate that passes a real encode probe; EncoderUnavailable if none do.

    ``FRAMEFLOW_RENDER_ENCODER`` restricts the candidates to that one name. Names
    outside the supported encoders are never chosen.
    """
    ffmpeg, ffprobe = _require(tools)
    override = os.environ.get(ENCODER_ENV, "").strip()
    names: Sequence[str] = (
        (override,)
        if override
        else (candidates if candidates is not None else default_encoder_candidates())
    )
    work_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        if name not in KNOWN_ENCODERS:
            continue
        if _probe_encoder(ffmpeg, ffprobe, name, work_dir):
            return EncoderChoice(name=name, hardware=name != "libx264")
    raise EncoderUnavailable()
