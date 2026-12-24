"""Free local Vietnamese voice with VieNeu-TTS (adapter ``vieneu_local``), cloned from a reference.

The chunk loop (chunks of at most 256 characters, cancellation between chunks, the
HeavyModelLease, OOM handling and CPU recovery) lives in ``tts_local_clone``; this module
supplies the VieNeu-TTS recipe (lease prefix ``vieneu`` and a per-variant seed per
chunk) and runtime.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Never

import httpx

from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.domain.voice_engine import VoiceEngine, not_installed_message
from frameflow.errors import LocalModelMissing, LocalProviderUnavailable
from frameflow.jobs.handlers import CancelToken
from frameflow.media.local_resources import LocalResourcePolicy, local_resources
from frameflow.media.models.catalog import VIENEU_MODEL_ID
from frameflow.media.tts_local.engine import LocalTtsEngine
from frameflow.media.tts_local.identity import (
    VIENEU_ADAPTER,
    VIENEU_MAX_CHUNK_CHARS,
    engine_seed,
)
from frameflow.media.tts_local.vieneu_engine import VieneuEngine
from frameflow.media.tts_local.vieneu_runtime import (
    platform_supported,
    vieneu_packages_dir,
    vieneu_runtime_installed,
)
from frameflow.providers.base import (
    AdapterCapabilities,
    ProviderAvailability,
    TTSAudio,
    TTSRequest,
    VoiceOption,
)
from frameflow.providers.registry import AdapterSpec
from frameflow.providers.tts_local_clone import (
    CloneRecipe,
    LocalCloneSynthesizer,
    clone_availability,
)

if TYPE_CHECKING:
    from frameflow.media.models.registry import ModelRegistry

REFERENCE_VOICE_ID = "reference"
EXTRA_HINT = not_installed_message(VoiceEngine.vieneu)


VIENEU_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.tts,
    billing_unit="none",
    supports_idempotency_key=False,
    option_keys=[],
    default_model=VIENEU_MODEL_ID,
    voices=[VoiceOption(voice_id=REFERENCE_VOICE_ID, label="Reference voice", gender=None)],
    max_segments_per_request=None,
    local=True,
    requires_key=False,
    requires_reference=True,
)


def _unconfigured(*args: object, **kwargs: object) -> Never:
    raise RuntimeError("VieNeu runtime is not configured")


@dataclass
class VieneuRuntime:
    models: ModelRegistry | None = None
    app_data_dir: Path | None = None
    lock: Path | None = None
    load_engine: Callable[[Path], LocalTtsEngine] = _unconfigured
    extra_installed: Callable[[], bool] = _unconfigured
    policy: Callable[[], LocalResourcePolicy] = local_resources
    load_cpu_engine: Callable[[Path], LocalTtsEngine] = _unconfigured

    def __post_init__(self) -> None:
        if self.load_engine is _unconfigured:
            self.load_engine = self._load
        if self.load_cpu_engine is _unconfigured:
            self.load_cpu_engine = self.load_engine
        if self.extra_installed is _unconfigured:
            self.extra_installed = self._installed

    def _installed(self) -> bool:
        return (platform_supported() and self.app_data_dir is not None
                and vieneu_runtime_installed(self.app_data_dir, self.lock))

    def _load(self, directory: Path) -> LocalTtsEngine:
        assert self.app_data_dir is not None
        return VieneuEngine.load(directory, packages=vieneu_packages_dir(self.app_data_dir))


_lock = threading.Lock()
_runtime = VieneuRuntime()


def configure_vieneu_runtime(runtime: VieneuRuntime) -> None:
    global _runtime
    with _lock:
        _runtime = runtime


def current_vieneu_runtime() -> VieneuRuntime:
    with _lock:
        return _runtime


VIENEU_RECIPE = CloneRecipe(
    lease_prefix="vieneu",
    default_model_id=VIENEU_MODEL_ID,
    model_hint=not_installed_message(VoiceEngine.vieneu),
    extra_hint=EXTRA_HINT,
    chunk_limit=VIENEU_MAX_CHUNK_CHARS,
    infer_kwargs=lambda r: {
        "seed": engine_seed(VIENEU_ADAPTER, r.seed_variant),
    },
)


def vieneu_availability(config: ProviderConfig) -> ProviderAvailability:
    """Cheap: import-spec lookups and the size-checked model state; never imports torch."""
    if not platform_supported():
        return ProviderAvailability(available=False, reason="LOCAL_PROVIDER_UNAVAILABLE",
                                    detail="VieNeu-TTS runs only on macOS with Apple Silicon")
    runtime = current_vieneu_runtime()
    if not runtime.extra_installed():
        return ProviderAvailability(available=False, reason="LOCAL_MODEL_MISSING", detail=EXTRA_HINT)
    return clone_availability(config, runtime, VIENEU_RECIPE)


class VieneuSynthesizer(LocalCloneSynthesizer):
    capabilities = VIENEU_CAPABILITIES

    def __init__(self, config: ProviderConfig, runtime: VieneuRuntime | None = None) -> None:
        super().__init__(config, VIENEU_RECIPE, runtime or current_vieneu_runtime())

    def synthesize(
        self, request: TTSRequest, *, idempotency_key: str | None,
        cancel: CancelToken | None = None,
    ) -> TTSAudio:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if not platform_supported():
            raise LocalProviderUnavailable("VieNeu-TTS runs only on macOS with Apple Silicon")
        if not self._runtime.extra_installed():
            raise LocalModelMissing(EXTRA_HINT)
        return super().synthesize(request, idempotency_key=idempotency_key, cancel=cancel)


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> VieneuSynthesizer:
    return VieneuSynthesizer(config)


VIENEU_ADAPTER_SPEC = AdapterSpec(
    adapter=VIENEU_ADAPTER,
    capabilities=VIENEU_CAPABILITIES,
    build=_build,
    validate_options=lambda options: {k: ["Unknown option"] for k in options},
    availability=vieneu_availability,
)
