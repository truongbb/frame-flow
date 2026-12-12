"""Clip generation for M3 media tests (FFmpeg-backed tests carry requires_ffmpeg)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from frameflow.media.tools import FfmpegTools
from media_helpers import generate, plain_run

__all__ = ["make_clip", "plain_run"]


def make_clip(
    tools: FfmpegTools,
    path: Path,
    *,
    duration_s: float = 2.0,
    width: int = 320,
    height: int = 180,
    audio: Literal["tone", "silence"] | None = "tone",
    rotate: int | None = None,
    srt: str | None = None,
    music_track: bool = False,
    sample_rate: int = 48000,
    audio_channels: int | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    args: list[str] = []
    args += ["-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=25:duration={duration_s}"]
    inputs = 1
    maps = ["-map", "0:v"]
    if audio is not None:
        src = (
            f"sine=frequency=440:sample_rate={sample_rate}:duration={duration_s}"
            if audio == "tone"
            else f"anullsrc=r={sample_rate}:cl=mono"
        )
        args += ["-f", "lavfi", "-t", str(duration_s), "-i", src]
        maps += ["-map", f"{inputs}:a"]
        inputs += 1
    if music_track:
        args += [
            "-f",
            "lavfi",
            "-t",
            str(duration_s),
            "-i",
            f"sine=frequency=220:sample_rate={sample_rate}:duration={duration_s}",
        ]
        maps += ["-map", f"{inputs}:a"]
        inputs += 1
    srt_path = None
    if srt is not None:
        srt_path = path.with_suffix(".srt")
        srt_path.write_text(srt, encoding="utf-8")
        args += ["-i", str(srt_path)]
        maps += ["-map", f"{inputs}:s"]
        inputs += 1
    codec = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio is not None or music_track:
        codec += ["-c:a", "aac", "-ar", str(sample_rate)]
        if audio_channels is not None:
            codec += ["-ac", str(audio_channels)]
    if srt is not None:
        codec += ["-c:s", "mov_text"]
    if music_track:
        # MP4 keeps the stream name in handler_name (the title tag is not stored).
        codec += ["-metadata:s:a:1", "handler_name=BGM", "-metadata:s:a:1", "title=BGM"]
    target = path.with_name(f".unrotated-{path.name}") if rotate is not None else path
    generate(str(tools.ffmpeg), target, *args, *maps, *codec, "-t", str(duration_s))
    if srt_path is not None:
        srt_path.unlink(missing_ok=True)
    if rotate is not None:
        # The display matrix is attached by remuxing (input option on an existing file).
        generate(
            str(tools.ffmpeg),
            path,
            "-display_rotation",
            str(-rotate),
            "-i",
            str(target),
            "-map",
            "0",
            "-c",
            "copy",
        )
        target.unlink(missing_ok=True)
    return path
