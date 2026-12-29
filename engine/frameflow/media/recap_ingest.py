from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from frameflow.domain.hashing import sha256_file
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.media.probe import MediaProbe, probe_media, select_dialogue_stream
from frameflow.media.sources.proxy_job import proxy_argv
from frameflow.media.tools import FfmpegTools, require_ffmpeg


@dataclass(frozen=True)
class NormalizedVideo:
    path: Path
    sha256: str
    duration_ms: int
    probe: MediaProbe


def normalize_recap_input(
    source_path: Path,
    work_dir: Path,
    tools: FfmpegTools,
    *,
    runner: Callable[..., Any] | None = None,
) -> NormalizedVideo:
    source_path = Path(source_path)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    ffmpeg, ffprobe = require_ffmpeg(tools)

    def run(argv: list[str], timeout_s: float) -> Any:
        if runner:
            return runner(argv, timeout_s=timeout_s)
        return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=timeout_s)

    probe = probe_media(ffprobe, source_path, run)
    if probe.video is None:
        raise ValueError("No video stream")
    audio = select_dialogue_stream(probe)
    work_dir.mkdir(parents=True, exist_ok=True)
    destination = work_dir / "normalized.mp4"
    with TemporaryDirectory(dir=work_dir) as staging:
        output = Path(staging) / destination.name
        argv = proxy_argv(
            ffmpeg,
            source_path,
            output,
            video_stream_index=probe.video.index,
            audio_stream_index=audio.index if audio else None,
        )
        run(argv, 3600).check_returncode()
        result = probe_media(ffprobe, output, run)
        if not result.video or result.duration_ms <= 0:
            raise ValueError("Invalid video output")
        digest = sha256_file(output)
        output.replace(destination)
        return NormalizedVideo(destination, digest, result.duration_ms, result)
