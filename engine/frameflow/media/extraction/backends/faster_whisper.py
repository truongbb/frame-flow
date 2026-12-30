"""faster-whisper adapter (CUDA where CTranslate2 sees a GPU, int8 CPU elsewhere).

Plan default candidate; not yet benchmarked in Phase 0 (MLX Whisper was observed on Mac).
Loads only from the local model directory with hub access disabled.
"""

from __future__ import annotations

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
from frameflow.media.compute import (
    choose_accelerator,
    job_cpu_threads,
    prefer_cpu,
    release_accelerator,
)
from frameflow.media.extraction.backends import AsrCue, DevicePreference, UsedModel, asr_load_slot
from frameflow.media.models.catalog import ModelSpec

log = logging.getLogger(__name__)

# Set once GPU inference has failed for good. The next GPU call in the same process can block
# forever inside CTranslate2 (seen on Windows after a missing cuBLAS), so it is never made.
_gpu_failed = False


def _cuda_device_count() -> int:
    """CUDA devices CTranslate2 itself can use (0 on macOS, whose builds have no CUDA)."""
    try:
        import ctranslate2  # type: ignore[import-not-found]

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # noqa: BLE001 - a missing or broken runtime simply means no CUDA
        return 0


def _note_gpu_failure(exc: BaseException) -> None:
    """Disable CUDA after a model failure unless the failure was temporary."""
    global _gpu_failed
    if isinstance(exc, Exception) and not isinstance(exc, ImportError):
        _gpu_failed = _gpu_failed or "out of memory" not in str(exc).lower()


class FasterWhisperBackend:
    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        self._spec = spec
        self._model_dir = model_dir
        # Ask for the GPU only when CTranslate2 sees one and it has not already failed in this
        # process: a claim would otherwise take the single inference slot and evict Ollama for
        # a model that can only run on the CPU.
        reason: str | None = None
        source: str | None = None
        if device not in ("auto", "cuda"):
            reason = "GPU failed earlier in this session" if _gpu_failed else "CPU requested"
        elif _gpu_failed:
            reason = "GPU failed earlier in this session"
        elif _cuda_device_count() == 0:
            reason = (
                "macOS: CTranslate2 has no GPU backend" if sys.platform == "darwin"
                else "CTranslate2 sees no CUDA device (NVIDIA driver missing or too old)"
            )
        elif sys.platform == "win32":
            from frameflow.media.gpu_runtime import find_cuda_libraries

            # A pack install can make cuBLAS available while the engine runs. Check before
            # admission so a missing library does not claim the GPU or evict Ollama.
            libraries = find_cuda_libraries()
            if libraries.ok:
                source = libraries.source
            else:
                reason = libraries.reason or "cuBLAS 12 could not be loaded"
        selected = choose_accelerator("cuda") if reason is None else "cpu"
        if reason is None and selected == "cpu":
            reason = "GPU busy or low GPU memory"
        try:
            self._load(selected)
        except BaseException as exc:
            if selected == "cuda":
                release_accelerator("cuda")  # the registry retries on the CPU
                _note_gpu_failure(exc)
                log.warning("ASR: CPU (%s)", str(exc)[:300])
            raise
        if selected == "cpu":
            log.info("ASR: CPU (%s)", reason)
        else:
            log.info("ASR: cuda (cuBLAS from %s)", source or "the system")

    def _load(self, device: str) -> None:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        self._model = WhisperModel(
            str(self._model_dir),
            device=device,
            compute_type="float16" if device == "cuda" else "int8",
            local_files_only=True,
            # Only used on the CPU: this job's share, so parallel jobs do not oversubscribe.
            cpu_threads=job_cpu_threads(),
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
        # Hand over decoded samples: faster-whisper's own file decoder calls PyAV with an
        # argument newer PyAV releases removed, which fails every ASR job.
        audio = _read_16k_mono(wav_16k_mono)
        try:
            return self._run(audio, language=language, cancel=cancel, progress=progress)
        except RuntimeError as exc:  # e.g. a missing CUDA library or not enough GPU memory
            if self.used.device != "cuda":
                raise
            log.warning("ASR: CPU (Whisper failed on the GPU; starting again on the CPU: %s)", exc)
            # Full GPU memory is temporary: the next video may use the GPU again.
            _note_gpu_failure(exc)
        # Outside the handler: its traceback would keep the GPU model alive beside the CPU one.
        self._model = None
        prefer_cpu("cuda")
        with asr_load_slot():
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
