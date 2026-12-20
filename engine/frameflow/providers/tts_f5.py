"""Free local Vietnamese voice with F5-TTS (adapter ``f5_local``), cloned from a reference.

The adapter drives the chunk loop: text is split into chunks of at most 120 characters, each
chunk is one sequential native call, and ``cancel.raise_if_cancelled()`` runs between chunks
(R2-7). A single native call is not interruptible; a wedged inference is recovered by restarting
the engine. The model generation directory is resolved only here, when synthesis actually runs,
through ``require_pinned`` (never from dependency checks). The loaded engine is the resident
holder of the process-wide HeavyModelLease; out-of-memory releases it and is reported as
``TTS_LOCAL_OOM``. Worker jobs can recover on CPU while preserving completed chunks.
"""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.errors import (
    ArtifactMissing,
    ErrorCode,
    FrameFlowError,
    LocalModelMissing,
    LocalProviderUnavailable,
    ModelNotInstalled,
    TtsLocalFailed,
    TtsLocalOom,
)
from frameflow.jobs.handlers import JobCancelled
from frameflow.media.local_resources import (
    LocalResourcePolicy,
    empty_device_cache,
    local_resources,
    resource_progress,
    resource_recovery_enabled,
)
from frameflow.media.models.catalog import F5_MODEL_ID
from frameflow.media.tts_local.chunking import split_text
from frameflow.media.tts_local.engine import F5Engine, LocalTtsEngine, is_out_of_memory
from frameflow.media.tts_local.identity import (
    F5_ADAPTER,
    effective_speed,
    validate_f5_options,
)
from frameflow.media.voice_reference import require_usable_reference
from frameflow.providers.base import (
    AdapterCapabilities,
    ProviderAvailability,
    TTSAudio,
    TTSRequest,
    VoiceOption,
)
from frameflow.providers.registry import AdapterSpec

if TYPE_CHECKING:
    from frameflow.jobs.handlers import CancelToken
    from frameflow.media.models.registry import ModelRegistry

log = logging.getLogger(__name__)

REFERENCE_VOICE_ID = "reference"
EXTRA_HINT = "Local voice needs the tts-local package of FrameFlow"
MODEL_HINT = "Install the F5-TTS Vietnamese model in Models"

F5_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.tts,
    billing_unit="none",
    supports_idempotency_key=False,
    option_keys=["speed"],
    default_model=F5_MODEL_ID,
    voices=[VoiceOption(voice_id=REFERENCE_VOICE_ID, label="Reference voice", gender=None)],
    max_segments_per_request=None,
    local=True,
    requires_key=False,
    requires_reference=True,
)


def _extra_installed() -> bool:
    return importlib.util.find_spec("f5_tts") is not None


def _load_cpu_engine(directory: Path) -> LocalTtsEngine:
    return F5Engine.load(directory, device="cpu")


@dataclass
class F5Runtime:
    models: ModelRegistry | None = None
    load_engine: Callable[[Path], LocalTtsEngine] = F5Engine.load
    extra_installed: Callable[[], bool] = _extra_installed
    policy: Callable[[], LocalResourcePolicy] = local_resources
    load_cpu_engine: Callable[[Path], LocalTtsEngine] = _load_cpu_engine


_lock = threading.Lock()
_runtime = F5Runtime()


def configure_f5_runtime(runtime: F5Runtime) -> None:
    global _runtime
    with _lock:
        _runtime = runtime


def current_f5_runtime() -> F5Runtime:
    with _lock:
        return _runtime


def f5_availability(config: ProviderConfig) -> ProviderAvailability:
    """Cheap: an import-spec lookup and the size-checked model state; never imports torch."""
    runtime = current_f5_runtime()
    if not runtime.extra_installed():
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_PROVIDER_UNAVAILABLE, detail=EXTRA_HINT
        )
    if runtime.models is None:
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=MODEL_HINT
        )
    model_id = config.model or F5_MODEL_ID
    try:
        state = runtime.models.state(model_id)
    except FrameFlowError:
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=MODEL_HINT
        )
    if state.status != "installed":
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=MODEL_HINT
        )
    return ProviderAvailability(available=True)


def _file_sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


class F5Synthesizer:
    capabilities = F5_CAPABILITIES

    def __init__(self, config: ProviderConfig, runtime: F5Runtime | None = None) -> None:
        self._config = config
        self._runtime = runtime or current_f5_runtime()
        self._directory: tuple[str, str, Path] | None = None  # (model_id, lease name, dir)

    def billing_units(self, request: TTSRequest) -> float:
        return 0.0  # local: never billed

    def _model_dir(self, model_id: str) -> tuple[str, Path]:
        """Pin the installed generation (full hashes) once per job; executable locator."""
        if self._directory is not None and self._directory[0] == model_id:
            return self._directory[1], self._directory[2]
        models = self._runtime.models
        if models is None:
            raise LocalModelMissing(MODEL_HINT)
        try:
            pinned = models.pin(model_id)
            directory = models.require_pinned(pinned)
        except ModelNotInstalled:
            raise LocalModelMissing(MODEL_HINT) from None
        lease_name = f"f5:{model_id}:{pinned.generation_rel_path}"
        self._directory = (model_id, lease_name, directory)
        return lease_name, directory

    def synthesize(
        self,
        request: TTSRequest,
        *,
        idempotency_key: str | None,
        cancel: CancelToken | None = None,
    ) -> TTSAudio:
        reference = request.reference
        if reference is None:
            raise TtsLocalFailed(
                "Local voice needs a reference audio clip. Select and save one in this video's Setup → Voice, then retry the voice step."
            )
        if cancel is not None:
            cancel.raise_if_cancelled()
        ref_path = Path(reference.path)
        if _file_sha256(ref_path) != reference.sha256:
            raise ArtifactMissing("The reference voice file is missing or changed")
        require_usable_reference(ref_path)
        if not self._runtime.extra_installed():
            raise LocalProviderUnavailable(EXTRA_HINT)
        speed = effective_speed(request.options)
        chunks = split_text(request.text)
        if not chunks:
            raise TtsLocalFailed("Nothing to synthesize")
        lease_name, directory = self._model_dir(request.model or F5_MODEL_ID)
        policy = self._runtime.policy()
        load = self._runtime.load_engine

        def close_engine(engine: object) -> None:
            getattr(engine, "close", lambda: None)()

        def before_load() -> None:
            if cancel is not None:
                cancel.raise_if_cancelled()
            policy.before_heavy_load()
            policy.require_tts_capacity(directory, loading=True)

        stage = "loading the voice model"
        parts: list[object] = []
        recoveries = 0
        while True:
            oom_detail: str | None = None
            try:
                with policy.lease.use(
                    lease_name,
                    partial(load, directory),
                    before_load=before_load,
                    close=close_engine,
                    evict_on_error=True,
                ) as engine:
                    policy.require_tts_capacity(directory, loading=False)
                    stage = "reading the reference voice"
                    ref = engine.load_reference(ref_path, reference.transcript)
                    for chunk in chunks[len(parts) :]:
                        if cancel is not None:
                            cancel.raise_if_cancelled()
                        policy.require_tts_capacity(directory, loading=False)
                        stage = "generating voice"
                        resource_progress(f"Generating voice · {len(parts)} / {len(chunks)} chunks")
                        parts.append(engine.infer_chunk(chunk, ref, speed=speed))
                    policy.require_tts_capacity(directory, loading=False)
                    stage = "encoding voice audio"
                    data = engine.encode(parts)
                break
            except TtsLocalOom as exc:
                oom_detail = str(exc)
                if "Initialization timed out" in oom_detail:
                    raise
            except (FrameFlowError, JobCancelled):
                raise
            except ImportError:
                raise LocalProviderUnavailable(EXTRA_HINT) from None
            except Exception as exc:
                if not is_out_of_memory(exc):
                    log.warning(
                        "Local voice generation failed while %s (%s)",
                        stage,
                        type(exc).__name__,
                        exc_info=True,
                    )
                    raise TtsLocalFailed(
                        f"Local voice failed while {stage} ({type(exc).__name__}). Completed audio is kept. See this video's Logs for details, then retry the voice step."
                    ) from None
                memory = (
                    "Metal device memory budget"
                    if "mps" in str(exc).lower()
                    else "available memory"
                )
                oom_detail = f"Local voice exceeded the {memory} while {stage}. Free more memory or select another voice provider, then retry."
                log.warning(
                    "Local voice memory limit reached while %s (%s)", stage, type(exc).__name__
                )
            # The failed native frame has unwound before releasing caches or loading
            # CPU weights. Completed chunk arrays stay on the host and are not repeated.
            policy.lease.release(lease_name)
            gc.collect()
            empty_device_cache()
            if resource_recovery_enabled() and recoveries < 2:
                recoveries += 1
                if not lease_name.endswith(":cpu"):
                    lease_name += ":cpu"
                load = self._runtime.load_cpu_engine
                stage = "loading the voice model on CPU"
                resource_progress("Initializing · Switching voice generation to CPU")
                continue
            raise TtsLocalOom(oom_detail)
        return TTSAudio(data=data, container="wav", body_sha256=sha256_bytes(data))


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> F5Synthesizer:
    return F5Synthesizer(config)


F5_ADAPTER_SPEC = AdapterSpec(
    adapter=F5_ADAPTER,
    capabilities=F5_CAPABILITIES,
    build=_build,
    validate_options=validate_f5_options,
    availability=f5_availability,
)
