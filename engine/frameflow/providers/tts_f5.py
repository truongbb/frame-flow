"""Free local Vietnamese voice with F5-TTS (adapter ``f5_local``), cloned from a reference.

The chunk loop (chunks of at most 120 characters, cancellation between chunks, the
HeavyModelLease, OOM handling and CPU recovery) lives in ``tts_local_clone``; this module
supplies the F5 recipe (lease prefix ``f5``, the ``speed`` option per chunk) and runtime.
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
from frameflow.media.local_resources import LocalResourcePolicy, local_resources
from frameflow.media.models.catalog import F5_MODEL_ID
from frameflow.media.tts_local.engine import F5Engine, LocalTtsEngine
from frameflow.media.tts_local.identity import (
    DEFAULT_SPEED,
    F5_ADAPTER,
    MAX_CHUNK_CHARS,
    effective_speed,
    validate_f5_options,
)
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
EXTRA_HINT = "Local voice needs the tts-local package of FrameFlow"
MODEL_HINT = "Install the F5-TTS Vietnamese model in Models"

F5_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.tts,
    billing_unit="none",
    supports_idempotency_key=False,
    option_keys=["speed"],
    option_defaults={"speed": str(DEFAULT_SPEED)},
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


F5_RECIPE = CloneRecipe(
    lease_prefix="f5",
    default_model_id=F5_MODEL_ID,
    model_hint=MODEL_HINT,
    extra_hint=EXTRA_HINT,
    chunk_limit=MAX_CHUNK_CHARS,
    infer_kwargs=lambda r: {"speed": effective_speed(r.options)},
)


def f5_availability(config: ProviderConfig) -> ProviderAvailability:
    """Cheap: an import-spec lookup and the size-checked model state; never imports torch."""
    from frameflow.optional_runtime import unavailable_reason

    if reason := unavailable_reason():
        return ProviderAvailability(available=False, reason="LOCAL_PROVIDER_UNAVAILABLE", detail=reason)
    return clone_availability(config, current_f5_runtime(), F5_RECIPE)


class F5Synthesizer(LocalCloneSynthesizer):
    capabilities = F5_CAPABILITIES

    def __init__(self, config: ProviderConfig, runtime: F5Runtime | None = None) -> None:
        super().__init__(config, F5_RECIPE, runtime or current_f5_runtime())


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> F5Synthesizer:
    return F5Synthesizer(config)


F5_ADAPTER_SPEC = AdapterSpec(
    adapter=F5_ADAPTER,
    capabilities=F5_CAPABILITIES,
    build=_build,
    validate_options=validate_f5_options,
    availability=f5_availability,
)
