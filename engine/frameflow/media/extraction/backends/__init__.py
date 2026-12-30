"""OCR/ASR/separation backend protocols and the loader.

Engines are loaded only from an installed local model directory; library imports
happen inside factories so a missing optional extra never breaks ``import frameflow``.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from frameflow.api.capabilities import BackendAvailability
from frameflow.errors import BackendUnavailable, FrameFlowError
from frameflow.jobs.handlers import CancelToken
from frameflow.media.models.catalog import ModelSpec

if TYPE_CHECKING:
    import numpy as np

    from frameflow.media.models.registry import ModelRegistry
    from frameflow.media.separation.backends import SeparationBackend

log = logging.getLogger(__name__)

DevicePreference = Literal["auto", "cpu", "cuda", "mps"]
Area = Literal["ocr", "asr", "separation"]
LANGUAGE = "zh"


@dataclass(frozen=True)
class UsedModel:
    area: str
    backend: str
    model_id: str
    version: str
    device: str


@dataclass(frozen=True)
class OcrResult:
    text: str  # lines joined top-to-bottom with "\n"; "" = no text
    confidence: float | None


class OcrBackend(Protocol):
    used: UsedModel

    def recognize(self, image: np.ndarray) -> OcrResult: ...  # 2-D uint8 grayscale


@dataclass(frozen=True)
class AsrCue:
    start_ms: int
    end_ms: int
    text: str
    confidence: float | None  # normalized to 0..1


class AsrBackend(Protocol):
    used: UsedModel

    def transcribe(
        self,
        wav_16k_mono: Path,
        *,
        language: str | None,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> list[AsrCue]: ...


BackendFactory = Callable[[ModelSpec, Path, DevicePreference], object]

# At most two speech models load at the same time (each load peaks at its full size in RAM).
ASR_LOAD_SLOTS = 2
# A load that never returns (seen with CTranslate2 on Windows) must not hold the others forever.
ASR_LOAD_WAIT_S = 300.0
_ASR_LOADS = threading.BoundedSemaphore(ASR_LOAD_SLOTS)


@contextmanager
def model_loading() -> Iterator[None]:
    """Tell the worker this job is loading a model (its memory is not visible yet)."""
    from frameflow.media.compute import current_task

    task = current_task()
    if task is not None:
        task.models_loading += 1
    loaded = False
    try:
        yield
        loaded = True
    finally:
        if task is not None:
            task.models_loading -= 1
            task.models_loaded = task.models_loaded or loaded


@contextmanager
def asr_load_slot() -> Iterator[None]:
    """A turn to load a speech model. The wait stays cancellable and is bounded."""
    from frameflow.media.compute import current_task

    task = current_task()
    cancel = task.cancel if task is not None else None
    with model_loading():
        deadline = time.monotonic() + ASR_LOAD_WAIT_S
        acquired = False
        while not (acquired := _ASR_LOADS.acquire(timeout=0.25)):
            if cancel is not None:
                cancel.raise_if_cancelled()  # type: ignore[attr-defined]
            if time.monotonic() >= deadline:
                log.warning("Speech model loads still busy after %.0f s; loading anyway", ASR_LOAD_WAIT_S)
                break
        try:
            yield
        finally:
            if acquired:
                _ASR_LOADS.release()


@dataclass(frozen=True)
class _Entry:
    factory: BackendFactory
    import_name: str
    parallel_factory: BackendFactory | None


class BackendRegistry:
    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], _Entry] = {}

    def register(
        self, area: Area, backend_id: str, factory: BackendFactory, *, import_name: str,
        parallel_factory: BackendFactory | None = None,
    ) -> None:
        self._entries[(area, backend_id)] = _Entry(factory, import_name, parallel_factory)

    def _build(
        self, area: Area, spec: ModelSpec, model_dir: Path, device: DevicePreference, *, parallel: bool = False
    ) -> object:
        from frameflow.optional_runtime import unavailable_reason

        if reason := unavailable_reason():
            raise BackendUnavailable(reason)
        entry = self._entries.get((area, spec.backend))
        if entry is None or spec.area != area:
            raise BackendUnavailable(f"No {area} backend named {spec.backend}")
        try:
            factory = entry.parallel_factory if parallel and entry.parallel_factory else entry.factory
            return factory(spec, model_dir, device)
        except FrameFlowError:
            raise
        except ImportError as exc:
            raise BackendUnavailable(f"The {area} library is not installed") from exc
        except Exception as exc:
            from frameflow.logging.redaction import redact

            log.warning(
                "Backend %s failed to initialise: %s: %s",
                spec.backend,
                type(exc).__name__,
                redact(str(exc))[:500],
            )
            raise BackendUnavailable(f"The {area} backend failed to start") from exc

    def load_ocr(self, spec: ModelSpec, model_dir: Path, *, parallel: bool = False) -> OcrBackend:
        with model_loading():
            return self._build("ocr", spec, model_dir, "auto", parallel=parallel)  # type: ignore[return-value]

    def load_asr(
        self, spec: ModelSpec, model_dir: Path, *, device: DevicePreference = "auto"
    ) -> tuple[AsrBackend, list[str]]:
        # Loading reads the whole model into memory at once: parallel videos take turns.
        with asr_load_slot():
            try:
                return self._build("asr", spec, model_dir, device), []  # type: ignore[return-value]
            except BackendUnavailable:
                if device not in ("auto", "cuda"):
                    raise
                from frameflow.media.compute import prefer_cpu

                prefer_cpu()  # the failed backend already returned its GPU claim
                backend = self._build("asr", spec, model_dir, "cpu")
                return backend, ["cuda_fallback_cpu"]  # type: ignore[return-value]

    def load_separation(
        self, spec: ModelSpec, model_dir: Path, *, device: DevicePreference = "auto"
    ) -> SeparationBackend:
        with model_loading():
            return self._build("separation", spec, model_dir, device)  # type: ignore[return-value]

    def availability(self, area: str, models: ModelRegistry) -> BackendAvailability:
        from frameflow.optional_runtime import unavailable_reason

        if reason := unavailable_reason():
            return BackendAvailability(status="unavailable", detail=reason)
        entries = {bid: e for (a, bid), e in self._entries.items() if a == area}
        importable = [bid for bid, e in entries.items() if importlib.util.find_spec(e.import_name)]
        if not importable:
            return BackendAvailability(status="unavailable", detail="not installed")
        for state in models.list_states():
            if state.area == area and state.status == "installed" and state.backend in importable:
                # Health never claims "available" for a model it has not loaded.
                return BackendAvailability(status="unverified", backend=state.backend)
        return BackendAvailability(
            status="unavailable", detail="model not installed", backend=importable[0]
        )


def default_backend_registry() -> BackendRegistry:
    """Adapters for the Phase-0 candidates; unverified until the ledger pins their models."""
    from frameflow.media.extraction.backends.faster_whisper import create_faster_whisper
    from frameflow.media.extraction.backends.rapidocr import create_rapidocr
    from frameflow.media.separation.backends import create_torchaudio_hdemucs

    reg = BackendRegistry()
    reg.register(
        "ocr", "rapidocr", create_rapidocr, import_name="rapidocr_onnxruntime",
        parallel_factory=partial(create_rapidocr, parallel=True),
    )
    reg.register("asr", "faster-whisper", create_faster_whisper, import_name="faster_whisper")
    reg.register(
        "separation", "torchaudio-hdemucs", create_torchaudio_hdemucs, import_name="torchaudio"
    )
    return reg
