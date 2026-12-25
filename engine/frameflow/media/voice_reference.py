"""Reference voices for local voice cloning: upload validation and normalization (FFmpeg).

An upload is probed with ffprobe (it must contain audio, 3-15 s, any channel count) and stored
normalized to 24 kHz mono PCM16 WAV without trimming; the stored hash is the hash of that
normalized file. The transcript (1-500 characters) is required and kept verbatim (stripped).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from frameflow.errors import (
    AssetInvalid,
    FfmpegUnavailable,
    FrameFlowError,
    MediaProbeFailed,
    ValidationFailed,
)
from frameflow.media.assets import receive_upload
from frameflow.media.audio import wav_info
from frameflow.media.probe import probe_media
from frameflow.media.tools import FfmpegTools

REFERENCE_RATE = 24000
MIN_REFERENCE_MS = 3000
MAX_REFERENCE_MS = 15000
MAX_TRANSCRIPT_CHARS = 500
# Container/codec rounding: a 15.000 s clip may probe a few milliseconds longer.
DURATION_TOLERANCE_MS = 50


@dataclass(frozen=True)
class StoredReference:
    path: Path
    sha256: str
    size_bytes: int
    duration_ms: int
    transcript: str


def _run(argv: list[str], *, timeout_s: float | None = None) -> subprocess.CompletedProcess[bytes]:
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=timeout_s or 60)


def clean_transcript(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        raise ValidationFailed(
            "The reference transcript is required",
            field_errors={"transcript": ["Type exactly what the reference voice says"]},
        )
    if "\0" in text:  # SQLite's length() stops there, so the table would refuse it
        raise ValidationFailed(
            "The reference transcript is invalid",
            field_errors={"transcript": ["Remove the control characters"]},
        )
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise ValidationFailed(
            "The reference transcript is too long",
            field_errors={"transcript": [f"At most {MAX_TRANSCRIPT_CHARS} characters"]},
        )
    return text


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def store_reference_upload(
    upload: BinaryIO,
    transcript: str | None,
    dest_dir: Path,
    asset_id: str,
    tools: FfmpegTools,
    *,
    run: object = None,
) -> StoredReference:
    text = clean_transcript(transcript)
    runner = run or _run
    try:
        ffmpeg, ffprobe = tools.require()
    except FrameFlowError:
        raise FfmpegUnavailable() from None
    tmp, _, _ = receive_upload(upload, dest_dir)
    normalized = dest_dir / f".reference-{asset_id}.wav"
    try:
        try:
            probe = probe_media(ffprobe, tmp, runner)  # type: ignore[arg-type]
        except MediaProbeFailed:
            raise AssetInvalid("The file is not a readable audio file") from None
        if not probe.audio:
            raise AssetInvalid("The file has no audio")
        stream = probe.audio[0]
        duration = stream.duration_ms or probe.duration_ms
        if not MIN_REFERENCE_MS <= duration <= MAX_REFERENCE_MS + DURATION_TOLERANCE_MS:
            raise AssetInvalid("The reference voice must be 3 to 15 seconds long")
        argv = [
            str(ffmpeg),
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(tmp),
            "-map",
            f"0:a:{stream.audio_index}",
            "-vn",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            str(REFERENCE_RATE),
            "-c:a",
            "pcm_s16le",
            "-fflags",
            "+bitexact",
            "-y",
            str(normalized),
        ]
        cp = runner(argv, timeout_s=120)  # type: ignore[operator]
        if cp.returncode != 0 or not normalized.is_file():
            raise AssetInvalid("The audio could not be converted")
        info = wav_info(normalized)
        ms = info.frames * 1000 // max(1, info.sample_rate)
        if (
            info.sample_rate != REFERENCE_RATE
            or info.channels != 1
            or not MIN_REFERENCE_MS - DURATION_TOLERANCE_MS
            <= ms
            <= MAX_REFERENCE_MS + DURATION_TOLERANCE_MS
        ):
            raise AssetInvalid("The reference voice must be 3 to 15 seconds long")
        # Word rate cannot establish whether a transcript matches audio. In
        # Vietnamese, whitespace separates syllables and fast speech is valid.
        dest = dest_dir / f"{asset_id}.wav"
        if dest.exists():
            raise AssetInvalid("Asset already exists")
        sha = _sha256(normalized)
        size = normalized.stat().st_size
        os.replace(normalized, dest)
        return StoredReference(dest, sha, size, ms, text)
    finally:
        tmp.unlink(missing_ok=True)
        normalized.unlink(missing_ok=True)


def reference_duration_ms(path: Path) -> int:
    """Duration of a stored reference WAV (24 kHz mono PCM16), read from its header."""
    with wave.open(str(path), "rb") as f:
        return f.getnframes() * 1000 // max(1, f.getframerate())


REFERENCE_TOO_LONG_MESSAGE = (
    "The reference voice must be 3 to 15 seconds long. Replace it in Video setup → Voice."
)


def reference_is_usable(path: Path) -> bool:
    """True when the stored WAV exists and lasts 3-15 s (within the upload tolerance)."""
    try:
        ms = reference_duration_ms(path)
    except (OSError, EOFError, wave.Error):
        return False
    return (
        MIN_REFERENCE_MS - DURATION_TOLERANCE_MS <= ms <= MAX_REFERENCE_MS + DURATION_TOLERANCE_MS
    )


def require_usable_reference(path: Path) -> None:
    """Raise AssetInvalid when the reference is outside the 3-15 s limit (never trims)."""
    if not reference_is_usable(path):
        raise AssetInvalid(REFERENCE_TOO_LONG_MESSAGE)
