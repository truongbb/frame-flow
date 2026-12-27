"""Shared synthesis loop for local voice-clone engines (F5, ViZipVoice, VieNeu).

Text is split into chunks of at most ``recipe.chunk_limit`` characters, each chunk is one
sequential native call, and ``cancel.raise_if_cancelled()`` runs between chunks (R2-7). A
single native call is not interruptible; a wedged inference is recovered by restarting the
engine. The model generation directory is resolved only here, when synthesis actually runs,
through ``require_pinned`` (never from dependency checks). The loaded engine is the resident
holder of the process-wide HeavyModelLease; out-of-memory releases it and is reported as
``TTS_LOCAL_OOM``. Worker jobs can recover on CPU while preserving completed chunks.

Each engine supplies a :class:`CloneRecipe` (lease prefix, default model, hints, chunk limit,
per-chunk keyword options) and a :class:`CloneRuntime` (model registry, loaders, policy).
"""

from __future__ import annotations

import gc
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig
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
    resource_progress,
    resource_recovery_enabled,
)
from frameflow.media.tts_local.chunking import split_text
from frameflow.media.tts_local.engine import LocalTtsEngine, is_out_of_memory
from frameflow.media.voice_reference import require_usable_reference
from frameflow.providers.base import ProviderAvailability, TTSAudio, TTSRequest

if TYPE_CHECKING:
    from frameflow.jobs.handlers import CancelToken
    from frameflow.media.models.registry import ModelRegistry

log = logging.getLogger(__name__)


class CloneRuntime(Protocol):
    """Read-only view of an engine runtime (``F5Runtime`` and its siblings satisfy it)."""

    @property
    def models(self) -> ModelRegistry | None: ...

    @property
    def load_engine(self) -> Callable[[Path], LocalTtsEngine]: ...

    @property
    def load_cpu_engine(self) -> Callable[[Path], LocalTtsEngine]: ...

    @property
    def extra_installed(self) -> Callable[[], bool]: ...

    @property
    def policy(self) -> Callable[[], LocalResourcePolicy]: ...


@dataclass(frozen=True)
class CloneRecipe:
    lease_prefix: str
    default_model_id: str
    model_hint: str
    extra_hint: str
    chunk_limit: int
    infer_kwargs: Callable[[TTSRequest], dict[str, object]]


def clone_availability(
    config: ProviderConfig, runtime: CloneRuntime, recipe: CloneRecipe
) -> ProviderAvailability:
    """Cheap: an import-spec lookup and the size-checked model state; never imports torch."""
    if not runtime.extra_installed():
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_PROVIDER_UNAVAILABLE, detail=recipe.extra_hint
        )
    if runtime.models is None:
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=recipe.model_hint
        )
    model_id = config.model or recipe.default_model_id
    try:
        state = runtime.models.state(model_id)
    except FrameFlowError:
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=recipe.model_hint
        )
    if state.status != "installed":
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_MODEL_MISSING, detail=recipe.model_hint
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


class LocalCloneSynthesizer:
    def __init__(self, config: ProviderConfig, recipe: CloneRecipe, runtime: CloneRuntime) -> None:
        self._config = config
        self._recipe = recipe
        self._runtime = runtime
        self._directory: tuple[str, str, Path] | None = None  # (model_id, lease name, dir)

    def billing_units(self, request: TTSRequest) -> float:
        return 0.0  # local: never billed

    def _model_dir(self, model_id: str) -> tuple[str, Path]:
        """Pin the installed generation (full hashes) once per job; executable locator."""
        if self._directory is not None and self._directory[0] == model_id:
            return self._directory[1], self._directory[2]
        models = self._runtime.models
        if models is None:
            raise LocalModelMissing(self._recipe.model_hint)
        try:
            pinned = models.pin(model_id)
            directory = models.require_pinned(pinned)
        except ModelNotInstalled:
            raise LocalModelMissing(self._recipe.model_hint) from None
        lease_name = f"{self._recipe.lease_prefix}:{model_id}:{pinned.generation_rel_path}"
        self._directory = (model_id, lease_name, directory)
        return lease_name, directory

    def synthesize(
        self,
        request: TTSRequest,
        *,
        idempotency_key: str | None,
        cancel: CancelToken | None = None,
    ) -> TTSAudio:
        recipe = self._recipe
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
            raise LocalProviderUnavailable(recipe.extra_hint)
        infer_kwargs = recipe.infer_kwargs(request)
        chunks = split_text(request.text, recipe.chunk_limit)
        if not chunks:
            raise TtsLocalFailed("Nothing to synthesize")
        lease_name, directory = self._model_dir(request.model or recipe.default_model_id)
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
                        parts.append(engine.infer_chunk(chunk, ref, **infer_kwargs))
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
                raise LocalProviderUnavailable(recipe.extra_hint) from None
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
            from frameflow.media.compute import prefer_cpu

            prefer_cpu()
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
