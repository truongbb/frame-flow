"""Canonical WAV (PCM s16le, 48 kHz, mono) checks, padding and voice-track assembly."""

from __future__ import annotations

import math
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 48000
FRAMES_PER_MS = SAMPLE_RATE // 1000
SAMPLE_WIDTH = 2


@dataclass(frozen=True)
class WavInfo:
    sample_rate: int
    channels: int
    sample_width: int
    frames: int


def read_wav_info(path: Path) -> WavInfo:
    """ValueError when the file is not a readable PCM WAV."""
    try:
        with wave.open(str(path), "rb") as w:
            return WavInfo(w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("Not a PCM WAV file") from exc


def is_canonical(info: WavInfo) -> bool:
    return (info.sample_rate, info.channels, info.sample_width) == (SAMPLE_RATE, 1, SAMPLE_WIDTH)


def wav_duration_ms(info: WavInfo) -> int:
    return math.ceil(info.frames / FRAMES_PER_MS)


def _read_canonical(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        info = WavInfo(w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes())
        if not is_canonical(info):
            raise ValueError("WAV is not canonical")
        return w.readframes(info.frames)


def _write(dst: Path, frames: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(frames)


def write_fitted(src: Path, dst: Path, *, target_ms: int, max_trim_ms: int = 20) -> None:
    """Pad trailing silence to exactly target_ms; trim only resampling slack (<= max_trim_ms)."""
    data = _read_canonical(src)
    target = target_ms * FRAMES_PER_MS * SAMPLE_WIDTH
    if len(data) > target:
        if len(data) - target > max_trim_ms * FRAMES_PER_MS * SAMPLE_WIDTH:
            raise ValueError("Fitted audio is longer than its slot; refusing to truncate")
        data = data[:target]
    _write(dst, data + b"\x00" * (target - len(data)))


@dataclass(frozen=True)
class TrackEntry:
    start_ms: int
    path: Path


def assemble_voice_track(entries: Sequence[TrackEntry], *, duration_ms: int, dst: Path) -> None:
    """Silence-filled source-length track with each voice at its start; no overlap allowed."""
    total = duration_ms * FRAMES_PER_MS * SAMPLE_WIDTH
    buf = bytearray(total)
    previous_end = -1
    for entry in sorted(entries, key=lambda e: e.start_ms):
        data = _read_canonical(entry.path)
        offset = entry.start_ms * FRAMES_PER_MS * SAMPLE_WIDTH
        if entry.start_ms < 0 or offset + len(data) > total:
            raise ValueError("Voice outside the source duration")
        if offset < previous_end:
            raise ValueError("Voices overlap")
        buf[offset : offset + len(data)] = data
        previous_end = offset + len(data)
    _write(dst, bytes(buf))
