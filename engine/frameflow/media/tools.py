"""Locate the FFmpeg and ffprobe executables used by every media job."""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from frameflow.config import SidecarSettings
from frameflow.errors import FfmpegUnavailable, ToolNotInstalled


@dataclass(frozen=True)
class FfmpegTools:
    ffmpeg: Path | None
    ffprobe: Path | None

    def require(self) -> tuple[Path, Path]:
        if self.ffmpeg is None or self.ffprobe is None:
            raise ToolNotInstalled("FFmpeg is not installed")
        return self.ffmpeg, self.ffprobe


def _exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def resolve_ffmpeg_tools(settings: SidecarSettings) -> FfmpegTools:
    """Configured directory first (never falls back to PATH when set), else PATH."""
    if settings.ffmpeg_dir is not None:
        found: list[Path | None] = []
        for name in ("ffmpeg", "ffprobe"):
            candidate = settings.ffmpeg_dir / _exe(name)
            found.append(candidate if candidate.is_file() else None)
        return FfmpegTools(found[0], found[1])
    ffmpeg = shutil.which(_exe("ffmpeg"))
    ffprobe = shutil.which(_exe("ffprobe"))
    return FfmpegTools(Path(ffmpeg) if ffmpeg else None, Path(ffprobe) if ffprobe else None)


def require_ffmpeg(tools: FfmpegTools) -> tuple[Path, Path]:
    """(ffmpeg, ffprobe) or FfmpegUnavailable (503) when either is missing."""
    if tools.ffmpeg is None or tools.ffprobe is None:
        raise FfmpegUnavailable()
    return tools.ffmpeg, tools.ffprobe
