"""Audio operations used by the TTS handler (FFmpeg in production, fakes in tests)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from frameflow.errors import FfmpegUnavailable, MediaTranscodeFailed
from frameflow.media.tools import FfmpegTools

SubprocessRunner = Callable[[list[str]], subprocess.CompletedProcess[bytes]]


class AudioOps(Protocol):
    def ensure_available(self) -> None:
        """Raise before any paid call when the audio toolchain is missing."""
        ...

    def normalize(self, src: Path, dst: Path, *, run: SubprocessRunner) -> None:
        """Any provider container -> canonical WAV (PCM s16le, 48 kHz, mono)."""
        ...

    def time_stretch(self, src: Path, dst: Path, speed: float, *, run: SubprocessRunner) -> None:
        """Pitch-preserving speed change of a canonical WAV."""
        ...


class FfmpegAudioOps:
    """FFmpeg-backed AudioOps built from M2's FfmpegTools (R1); no second resolver."""

    def __init__(self, tools: FfmpegTools) -> None:
        self._tools = tools

    def ensure_available(self) -> None:
        self._ffmpeg()

    def _ffmpeg(self) -> Path:
        if self._tools.ffmpeg is None:
            raise FfmpegUnavailable()
        return self._tools.ffmpeg

    def _argv(self, src: Path, dst: Path, extra: list[str]) -> list[str]:
        return [
            str(self._ffmpeg()),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-map_metadata",
            "-1",
            *extra,
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            "-fflags",
            "+bitexact",
            str(dst),
        ]

    def _run(self, argv: list[str], run: SubprocessRunner) -> None:
        result = run(argv)
        if result.returncode != 0:
            raise MediaTranscodeFailed("Audio conversion failed")

    def normalize(self, src: Path, dst: Path, *, run: SubprocessRunner) -> None:
        self._run(self._argv(src, dst, []), run)

    def time_stretch(self, src: Path, dst: Path, speed: float, *, run: SubprocessRunner) -> None:
        self._run(self._argv(src, dst, ["-filter:a", f"atempo={speed:.6f}"]), run)
