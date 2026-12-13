"""WAV extraction/normalization shared by ASR and separation (argv-only FFmpeg)."""

from __future__ import annotations

import subprocess
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from frameflow.errors import MediaTranscodeFailed

RunFn = Callable[..., subprocess.CompletedProcess[bytes]]


@dataclass(frozen=True)
class WavInfo:
    sample_rate: int
    channels: int
    frames: int


def wav_info(path: Path) -> WavInfo:
    with wave.open(str(path), "rb") as w:
        return WavInfo(w.getframerate(), w.getnchannels(), w.getnframes())


def _audio_filters(
    source_start_ms: int, source_duration_ms: int | None, sample_rate: int | None
) -> str:
    if source_start_ms > 0:
        filters = f"asetpts=PTS-STARTPTS,adelay={source_start_ms}:all=1"
    elif source_start_ms < 0:
        # atrim works on timestamps: rebase first so the pre-roll is measured from this
        # stream's own first sample even when another stream starts earlier in the file.
        filters = (
            f"asetpts=PTS-STARTPTS,atrim=start={abs(source_start_ms) / 1000:.3f},"
            "asetpts=PTS-STARTPTS"
        )
    else:
        filters = "asetpts=PTS-STARTPTS"
    if source_duration_ms is not None:
        if not sample_rate:
            raise ValueError("source_duration_ms requires sample_rate")
        frames = round(source_duration_ms * sample_rate / 1000)
        filters += f",aresample={sample_rate},apad,atrim=end_sample={frames}"
    return filters


def extract_wav(
    ffmpeg: Path,
    run: RunFn,
    src: Path,
    dest: Path,
    *,
    audio_index: int,
    sample_rate: int | None,
    channels: int | None,
    source_start_ms: int = 0,
    source_duration_ms: int | None = None,
) -> Path:
    """Source-aligned pcm_s16le: audio frame zero equals displayed video source zero."""
    argv = [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(src),
        "-map",
        f"0:a:{audio_index}",
        "-vn",
        "-sn",
        "-map_metadata",
        "-1",
        "-af",
        _audio_filters(source_start_ms, source_duration_ms, sample_rate),
        *(["-ar", str(sample_rate)] if sample_rate else []),
        *(["-ac", str(channels)] if channels else []),
        "-c:a",
        "pcm_s16le",
        "-y",
        str(dest),
    ]
    cp = run(argv, timeout_s=600)
    if cp.returncode != 0 or not dest.is_file():
        raise MediaTranscodeFailed("Audio extraction failed")
    return dest


def normalize_wav(
    ffmpeg: Path, run: RunFn, src: Path, dest: Path, *, sample_rate: int, frames: int
) -> WavInfo:
    argv = [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(src),
        "-af",
        f"aresample={sample_rate},apad,atrim=end_sample={frames}",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        "-y",
        str(dest),
    ]
    cp = run(argv, timeout_s=600)
    if cp.returncode != 0 or not dest.is_file():
        raise MediaTranscodeFailed("Audio normalization failed")
    info = wav_info(dest)
    if info.frames != frames or info.sample_rate != sample_rate:
        raise MediaTranscodeFailed("Normalized audio has the wrong length")
    return info
