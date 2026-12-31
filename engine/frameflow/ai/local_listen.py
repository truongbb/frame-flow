"""What a run may send to its model, and local listening for connections that cannot hear.

A connection's probe records whether the model accepts image and audio input. A model that
cannot hear either rejects requests carrying audio (HTTP 400 with an empty body, seen with an
OpenAI-compatible gateway) or silently drops the clip and answers "I can't hear it". Neither is
evidence, so such a run never sends audio: excerpts are transcribed on this computer with the
app's speech-recognition model and the model reviews the transcript and the clip's metrics.

Unknown capabilities (an untested connection) are tried as before; only an explicit False
withholds a media kind.
"""

from __future__ import annotations

import logging
import math
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frameflow.errors import FrameFlowError

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)

# Shown wherever audio evidence arrives as text, so the model knows what it is looking at.
TRANSCRIPT_NOTE = (
    "This AI connection cannot hear audio, so this audio was transcribed on this computer "
    "(local speech recognition) and measured. Judge it from the transcript and metrics; "
    "do not request the same audio again to listen to it."
)
DELIVERY = "local_transcript"
# A clip shorter than this is not speech and is not worth a recognition pass.
_MIN_TRANSCRIBE_MS = 150
# The loaded speech model is released after this long without use (it holds hundreds of MB).
_IDLE_RELEASE_S = 180.0
_SILENCE_DBFS = -45.0
_CLIP_LEVEL = 32767 * 0.999


def accepts(run: dict[str, Any], kind: str) -> bool:
    """False only when the run's pinned connection probe said the model rejects ``kind``."""
    snapshot = run.get("connection_snapshot")
    if (
        isinstance(snapshot, dict) and snapshot.get("protocol") == "anthropic_messages"
        and kind in ("audio", "video")
    ):
        # Anthropic Messages takes text and images only; its probe never tests audio.
        return False
    capabilities = snapshot.get("capabilities") if isinstance(snapshot, dict) else None
    if not isinstance(capabilities, dict):
        return True
    return capabilities.get(kind) is not False


def withheld_kinds(run: dict[str, Any]) -> set[str]:
    return {kind for kind in ("image", "audio") if not accepts(run, kind)}


class _Recognizer:
    """One shared speech model, loaded on first use and released when idle."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._backend: Any = None
        self._key: str | None = None
        self._timer: threading.Timer | None = None
        self._generation = 0  # which use armed the current idle timer

    def _release(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return  # used again since this timer was armed: keep the model
            self._backend = None
            self._key = None
            self._timer = None

    def _load(self, ctx: AppContext) -> Any:
        from frameflow.media.extraction.backends import default_backend_registry

        registry = ctx.model_registry
        model_id = registry.default_model_id("asr") if registry is not None else None
        if registry is None or model_id is None:
            return None
        model_dir = registry.require_installed(model_id)
        key = str(model_dir)
        if self._backend is None or self._key != key:
            # The CPU: these threads hold no compute slot of the job worker, so they must not
            # claim a GPU the worker's jobs are scheduled on. Clips are seconds long.
            self._backend, _ = default_backend_registry().load_asr(
                registry.get_spec(model_id), model_dir, device="cpu"
            )
            self._key = key
        return self._backend

    def transcribe(self, ctx: AppContext, wav: Path, language: str | None) -> list[Any] | None:
        from frameflow.jobs.handlers import CancelToken

        with self._lock:
            self._generation += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            try:
                backend = self._load(ctx)
                if backend is None:
                    return None
                return list(backend.transcribe(
                    wav, language=language, cancel=CancelToken(), progress=lambda _p: None
                ))
            finally:
                if self._backend is not None:
                    self._timer = threading.Timer(
                        _IDLE_RELEASE_S, self._release, args=(self._generation,)
                    )
                    self._timer.daemon = True
                    self._timer.start()


_recognizer = _Recognizer()


def recognize(ctx: AppContext, wav: Path, language: str | None) -> list[Any] | None:
    """Speech segments (start_ms, end_ms, text) of a 16 kHz mono WAV; None when unavailable.

    Tests replace this function; the app uses the installed speech-recognition model.
    """
    try:
        return _recognizer.transcribe(ctx, wav, language)
    except FrameFlowError as error:  # model not installed, backend unavailable
        log.info("Local speech recognition unavailable: %s", error.message)
    except Exception as error:  # noqa: BLE001 - a broken optional model must not fail the run
        log.warning("Local speech recognition failed: %s", type(error).__name__)
    return None


def metrics(wav: Path) -> dict[str, Any]:
    """Duration, loudness, silence and clipping of a 16-bit PCM WAV (no external tools)."""
    with wave.open(str(wav), "rb") as handle:
        rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
        frames = handle.getnframes()
        data = handle.readframes(frames)
    duration_ms = round(frames * 1000 / rate) if rate else 0
    result: dict[str, Any] = {"duration_ms": duration_ms}
    if width != 2 or not data:
        return result
    import numpy as np

    samples = np.frombuffer(data, dtype="<i2").astype(np.float64)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if samples.size == 0:
        return result
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples**2)))

    def dbfs(value: float) -> float:
        return round(20 * math.log10(value / 32768), 1) if value > 0 else -120.0

    window = max(1, rate // 50)  # 20 ms of (mono) samples
    usable = samples[: samples.size // window * window]
    if usable.size:
        levels = np.sqrt(np.mean(usable.reshape(-1, window) ** 2, axis=1))
        threshold = 32768 * 10 ** (_SILENCE_DBFS / 20)
        silence = float(np.mean(levels < threshold))
    else:
        silence = 1.0
    result.update({
        "rms_dbfs": dbfs(rms),
        "peak_dbfs": dbfs(peak),
        "silence_ratio": round(silence, 3),
        "clipped_ratio": round(float(np.mean(np.abs(samples) >= _CLIP_LEVEL)), 4),
    })
    return result


def transcript(ctx: AppContext, wav: Path, *, language: str | None) -> dict[str, Any] | None:
    """The clip as text evidence; None when local speech recognition is not available."""
    measured = metrics(wav)
    if measured["duration_ms"] < _MIN_TRANSCRIBE_MS:
        return {"text": "", "segments": [], "language": language, "metrics": measured}
    segments = recognize(ctx, wav, language)
    if segments is None:
        return None
    parts: list[dict[str, Any]] = [
        {"start_ms": int(s.start_ms), "end_ms": int(s.end_ms), "text": str(s.text).strip()}
        for s in segments
        if str(s.text).strip()
    ]
    return {
        "text": " ".join(str(p["text"]) for p in parts),
        "segments": parts[:60],
        "language": language,
        "metrics": measured,
    }
