"""Free local Vietnamese voice with ViZipVoice (adapter ``vizip_local``), cloned from a reference.

The chunk loop (chunks of at most 200 characters, cancellation between chunks, the
HeavyModelLease, OOM handling and CPU recovery) lives in ``tts_local_clone``; this module
supplies the ViZipVoice recipe (lease prefix ``vizip``, ``speed`` and a per-variant seed per
chunk) and runtime.
"""

from __future__ import annotations

import importlib.util
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.domain.voice_engine import VoiceEngine, not_installed_message
from frameflow.media.local_resources import LocalResourcePolicy, local_resources
from frameflow.media.models.catalog import VIZIP_MODEL_ID
from frameflow.media.tts_local.engine import LocalTtsEngine
from frameflow.media.tts_local.identity import (
    VIZIP_ADAPTER,
    VIZIP_DEFAULT_SPEED,
    VIZIP_MAX_CHUNK_CHARS,
    engine_seed,
    validate_vizip_options,
    vizip_speed,
)
from frameflow.media.tts_local.vizip_engine import ViZipEngine
from frameflow.providers.base import (
    AdapterCapabilities,
    ProviderAvailability,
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
EXTRA_HINT = "ViZipVoice libraries are still installing. Try again shortly"
_REQUIRED_MODULES = ("torch", "lhotse", "soe_vinorm", "vocos")

VIZIP_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.tts,
    billing_unit="none",
    supports_idempotency_key=False,
    option_keys=["speed"],
    option_defaults={"speed": str(VIZIP_DEFAULT_SPEED)},
    default_model=VIZIP_MODEL_ID,
    voices=[VoiceOption(voice_id=REFERENCE_VOICE_ID, label="Reference voice", gender=None)],
    max_segments_per_request=None,
    local=True,
    requires_key=False,
    requires_reference=True,
)


def _extra_installed() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in _REQUIRED_MODULES)


def _load_cpu_engine(directory: Path) -> LocalTtsEngine:
    return ViZipEngine.load(directory, device="cpu")


@dataclass
class VizipRuntime:
    models: ModelRegistry | None = None
    load_engine: Callable[[Path], LocalTtsEngine] = ViZipEngine.load
    extra_installed: Callable[[], bool] = _extra_installed
    policy: Callable[[], LocalResourcePolicy] = local_resources
    load_cpu_engine: Callable[[Path], LocalTtsEngine] = _load_cpu_engine


_lock = threading.Lock()
_runtime = VizipRuntime()


def configure_vizip_runtime(runtime: VizipRuntime) -> None:
    global _runtime
    with _lock:
        _runtime = runtime


def current_vizip_runtime() -> VizipRuntime:
    with _lock:
        return _runtime


VIZIP_RECIPE = CloneRecipe(
    lease_prefix="vizip",
    default_model_id=VIZIP_MODEL_ID,
    model_hint=not_installed_message(VoiceEngine.vizip),
    extra_hint=EXTRA_HINT,
    chunk_limit=VIZIP_MAX_CHUNK_CHARS,
    infer_kwargs=lambda r: {
        "speed": vizip_speed(r.options),
        "seed": engine_seed(VIZIP_ADAPTER, r.seed_variant),
    },
)


def vizip_availability(config: ProviderConfig) -> ProviderAvailability:
    """Cheap: import-spec lookups and the size-checked model state; never imports torch."""
    from frameflow.optional_runtime import unavailable_reason

    if reason := unavailable_reason():
        return ProviderAvailability(available=False, reason="LOCAL_PROVIDER_UNAVAILABLE", detail=reason)
    return clone_availability(config, current_vizip_runtime(), VIZIP_RECIPE)


class VizipSynthesizer(LocalCloneSynthesizer):
    capabilities = VIZIP_CAPABILITIES

    def __init__(self, config: ProviderConfig, runtime: VizipRuntime | None = None) -> None:
        super().__init__(config, VIZIP_RECIPE, runtime or current_vizip_runtime())


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> VizipSynthesizer:
    return VizipSynthesizer(config)


VIZIP_ADAPTER_SPEC = AdapterSpec(
    adapter=VIZIP_ADAPTER,
    capabilities=VIZIP_CAPABILITIES,
    build=_build,
    validate_options=validate_vizip_options,
    availability=vizip_availability,
)
