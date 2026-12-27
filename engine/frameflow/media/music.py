"""Receive the music a user adds under a video and store it in one format every part can play."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from frameflow.domain.hashing import sha256_file
from frameflow.errors import AssetInvalid, FfmpegUnavailable, FrameFlowError, MediaProbeFailed
from frameflow.media.assets import receive_upload
from frameflow.media.probe import probe_media
from frameflow.media.tools import FfmpegTools

MAX_MUSIC_BYTES = 100 * 1024 * 1024
MIN_MUSIC_MS = 1_000
MAX_MUSIC_MS = 60 * 60_000
CONVERT_TIMEOUT_S = 300.0


@dataclass(frozen=True)
class StoredMusic:
    path: Path
    sha256: str
    size_bytes: int


def _run(argv: list[str], *, timeout_s: float | None = None) -> subprocess.CompletedProcess[bytes]:
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=timeout_s or 60)


def store_music_upload(
    upload: BinaryIO, dest_dir: Path, asset_id: str, tools: FfmpegTools
) -> StoredMusic:
    """Keep the first audio stream as AAC, without cover art or tags."""
    try:
        ffmpeg, ffprobe = tools.require()
    except FrameFlowError:
        raise FfmpegUnavailable() from None
    tmp, _, _ = receive_upload(upload, dest_dir, max_bytes=MAX_MUSIC_BYTES)
    converted = dest_dir / f".music-{asset_id}.m4a"
    try:
        try:
            probe = probe_media(ffprobe, tmp, _run)
        except MediaProbeFailed:
            raise AssetInvalid("The file is not a readable audio file") from None
        except subprocess.TimeoutExpired:
            raise AssetInvalid("The music file took too long to read") from None
        if not probe.audio:
            raise AssetInvalid("The file has no audio")
        stream = probe.audio[0]
        duration = stream.duration_ms or probe.duration_ms
        if not MIN_MUSIC_MS <= duration <= MAX_MUSIC_MS:
            raise AssetInvalid("Music must be 1 second to 60 minutes long")
        argv = [
            *(str(ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-n"),
            *("-i", str(tmp), "-map", f"0:{stream.index}", "-map_metadata", "-1"),
            *("-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"),
            *("-movflags", "+faststart", str(converted)),
        ]
        try:
            done = _run(argv, timeout_s=CONVERT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise AssetInvalid("The music file took too long to read") from None
        if done.returncode != 0 or not converted.is_file():
            raise AssetInvalid("The file is not a readable audio file")
        dest = dest_dir / f"{asset_id}.m4a"
        os.replace(converted, dest)
        return StoredMusic(dest, sha256_file(dest), dest.stat().st_size)
    finally:
        tmp.unlink(missing_ok=True)
        converted.unlink(missing_ok=True)
