"""faster-whisper adapter (CUDA on Windows, int8 CPU elsewhere).

Plan default candidate; not yet benchmarked in Phase 0 (MLX Whisper was observed on Mac).
Loads only from the local model directory with hub access disabled.
"""

from __future__ import annotations

import math
import os
import wave
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

from frameflow.jobs.handlers import CancelToken
from frameflow.media.extraction.backends import AsrCue, DevicePreference, UsedModel
from frameflow.media.models.catalog import ModelSpec


class FasterWhisperBackend:
    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        resolved = "cuda" if device in ("auto", "cuda") else "cpu"
        self._model = WhisperModel(
            str(model_dir),
            device=resolved,
            compute_type="float16" if resolved == "cuda" else "int8",
            local_files_only=True,
        )
        self.used = UsedModel("asr", spec.backend, spec.model_id, spec.version, resolved)

    def transcribe(
        self,
        wav_16k_mono: Path,
        *,
        language: str,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> list[AsrCue]:
        # Hand over decoded samples: faster-whisper's own file decoder calls PyAV with an
        # argument newer PyAV releases removed, which fails every ASR job.
        segments, info = self._model.transcribe(
            _read_16k_mono(wav_16k_mono), language=language, vad_filter=True
        )
        duration = max(float(getattr(info, "duration", 0.0) or 0.0), 1e-6)
        cues: list[AsrCue] = []
        for seg in segments:
            cancel.raise_if_cancelled()
            confidence = min(1.0, max(0.0, math.exp(float(seg.avg_logprob))))
            cues.append(
                AsrCue(round(seg.start * 1000), round(seg.end * 1000), seg.text.strip(), confidence)
            )
            progress(min(1.0, float(seg.end) / duration))
        return cues


def _read_16k_mono(path: Path) -> np.ndarray:
    """The 16 kHz mono PCM16 WAV the extraction step writes, as float32 samples in [-1, 1]."""
    import numpy as np

    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 1 or w.getframerate() != 16000 or w.getsampwidth() != 2:
            raise ValueError(
                f"ASR input must be 16 kHz mono 16-bit PCM, got {w.getframerate()} Hz, "
                f"{w.getnchannels()} channel(s), {8 * w.getsampwidth()}-bit"
            )
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


def create_faster_whisper(
    spec: ModelSpec, model_dir: Path, device: DevicePreference
) -> FasterWhisperBackend:
    return FasterWhisperBackend(spec, model_dir, device)
