"""Audio operations used by the TTS handler (FFmpeg in production, fakes in tests)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

SubprocessRunner = Callable[[list[str]], subprocess.CompletedProcess[bytes]]


class AudioOps(Protocol):
    def normalize(self, src: Path, dst: Path, *, run: SubprocessRunner) -> None:
        """Any provider container -> canonical WAV (PCM s16le, 48 kHz, mono)."""
        ...

    def time_stretch(self, src: Path, dst: Path, speed: float, *, run: SubprocessRunner) -> None:
        """Pitch-preserving speed change of a canonical WAV."""
        ...
