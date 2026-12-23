"""Measured audio checks, distinct from a model's listening assessment."""

from __future__ import annotations

import array
import math
import sys
import wave
from pathlib import Path
from typing import Any


def analyze_wav(path: Path) -> dict[str, Any]:
    """Inspect PCM16 audio in bounded chunks; never label ASR/naturalness as measured."""
    count = silent = clipped = 0
    square_sum = 0
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getnchannels() != 1:
            raise ValueError("Audio must be mono PCM16")
        rate = audio.getframerate()
        while data := audio.readframes(65536):
            values = array.array("h", data)
            if sys.byteorder != "little":
                values.byteswap()
            count += len(values)
            silent += sum(abs(v) < 64 for v in values)
            clipped += sum(abs(v) >= 32760 for v in values)
            square_sum += sum(v * v for v in values)
    issues = []
    if not count:
        issues.append({"type": "empty_audio", "detail": "The audio contains no samples."})
    elif silent / count > 0.98:
        issues.append({"type": "silent_audio", "detail": "Almost all audio is silent."})
    if count and clipped / count > 0.01:
        issues.append({"type": "clipping", "detail": "More than 1% of samples clip."})
    return {
        "status": "fail" if issues else "pass",
        "duration_ms": math.ceil(count * 1000 / rate),
        "silence_fraction": silent / max(1, count),
        "clipped_fraction": clipped / max(1, count),
        "rms": math.sqrt(square_sum / max(1, count)) / 32768,
        "issues": issues,
        "audio_listened": False,
        "naturalness": "unverified",
        "transcript_match": "unverified",
    }
