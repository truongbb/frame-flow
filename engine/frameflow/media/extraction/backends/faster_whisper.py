"""faster-whisper adapter (CUDA on Windows, int8 CPU elsewhere).

Plan default candidate; not yet benchmarked in Phase 0 (MLX Whisper was observed on Mac).
Loads only from the local model directory with hub access disabled.
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

from frameflow.jobs.handlers import CancelToken
from frameflow.media.compute import choose_accelerator, prefer_cpu
from frameflow.media.extraction.backends import AsrCue, DevicePreference, UsedModel
from frameflow.media.models.catalog import ModelSpec

log = logging.getLogger(__name__)

# The CUDA library the locked CTranslate2 opens on its first GPU computation. Its Windows wheel
# does not contain it: it comes with NVIDIA's CUDA 12 toolkit, not with the graphics driver.
CUDA_MATH_LIBRARY = "cublas64_12.dll"

# Set once GPU inference has failed for good. The next GPU call in the same process can block
# forever inside CTranslate2 (seen on Windows after a missing cuBLAS), so it is never made.
_gpu_failed = False


def _load_windows_library(name: str) -> None:
    # winmode=0 is plain LoadLibrary, which also searches PATH, as CTranslate2 does.
    ctypes.CDLL(name, winmode=0)


def _require_usable_gpu() -> None:
    """Raise before a GPU model is built when its first computation is known to fail."""
    if _gpu_failed:
        raise RuntimeError("GPU inference already failed in this session")
    if sys.platform == "win32":
        _load_windows_library(CUDA_MATH_LIBRARY)


class FasterWhisperBackend:
    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        self._spec = spec
        self._model_dir = model_dir
        self._load(choose_accelerator("cuda") if device in ("auto", "cuda") else "cpu")

    def _load(self, device: str) -> None:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        if device == "cuda":
            _require_usable_gpu()
        self._model = WhisperModel(
            str(self._model_dir),
            device=device,
            compute_type="float16" if device == "cuda" else "int8",
            local_files_only=True,
        )
        spec = self._spec
        self.used = UsedModel("asr", spec.backend, spec.model_id, spec.version, device)

    def transcribe(
        self,
        wav_16k_mono: Path,
        *,
        language: str | None,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> list[AsrCue]:
        global _gpu_failed
        # Hand over decoded samples: faster-whisper's own file decoder calls PyAV with an
        # argument newer PyAV releases removed, which fails every ASR job.
        audio = _read_16k_mono(wav_16k_mono)
        try:
            return self._run(audio, language=language, cancel=cancel, progress=progress)
        except RuntimeError as exc:  # e.g. a missing CUDA library or not enough GPU memory
            if self.used.device != "cuda":
                raise
            log.warning("Whisper failed on the GPU; starting again on the CPU: %s", exc)
            # Full GPU memory is temporary: the next video may use the GPU again.
            _gpu_failed = "out of memory" not in str(exc).lower()
        # Outside the handler: its traceback would keep the GPU model alive beside the CPU one.
        self._model = None
        prefer_cpu()
        self._load("cpu")
        return self._run(audio, language=language, cancel=cancel, progress=progress)

    def _run(
        self,
        audio: np.ndarray,
        *,
        language: str | None,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> list[AsrCue]:
        segments, info = self._model.transcribe(audio, language=language, vad_filter=True)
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
