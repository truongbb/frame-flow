"""Content identity of local synthesis: static catalog data only, never file I/O (R2-4).

The identity is what a raw voice cache key, ``check_voice_dependencies``, refits and assembly
recompute from the source's frozen voice settings: adapter, recipe version, the catalog
``ModelSpec`` content (model_id, version, every file sha256), the reference voice hash and
transcript, the effective options and the seed. Reinstalling identical files keeps it; a catalog
version change gives a new identity for future synthesis only. The generation directory (the
executable locator) is resolved only when synthesis runs.
"""

from __future__ import annotations

from collections.abc import Mapping

from frameflow.domain.localization import ProviderConfig, effective_model
from frameflow.domain.preset import VoiceSettings
from frameflow.media.models.catalog import F5_MODEL_ID, MODEL_CATALOG, ModelSpec

F5_ADAPTER = "f5_local"
RECIPE_VERSION = 1
SEED = 42
DEFAULT_SPEED = 0.65
MIN_SPEED = 0.3
MAX_SPEED = 2.0
NFE_STEP = 32
CFG_STRENGTH = 2.0
SWAY_SAMPLING_COEF = -1.0
PEAK_LIMIT = 0.95
MAX_CHUNK_CHARS = 120
OUTPUT_RATE = 24000


def f5_catalog_spec(model_id: str | None) -> ModelSpec | None:
    wanted = model_id or F5_MODEL_ID
    for spec in MODEL_CATALOG:
        if spec.model_id == wanted and spec.area == "tts":
            return spec
    return None


def f5_model_id(config: ProviderConfig, voice: VoiceSettings) -> str:
    return effective_model(voice.model, config.model) or F5_MODEL_ID


def effective_speed(options: Mapping[str, str]) -> float:
    raw = options.get("speed")
    if raw is None:
        return DEFAULT_SPEED
    value = float(raw)
    if not MIN_SPEED <= value <= MAX_SPEED:
        raise ValueError("speed out of range")
    return value


def validate_f5_options(options: Mapping[str, str]) -> dict[str, list[str]]:
    if "speed" not in options:
        return {}
    try:
        effective_speed(options)
    except ValueError:
        return {"speed": [f"Must be a number from {MIN_SPEED} to {MAX_SPEED}"]}
    return {}


def f5_synthesis_identity(config: ProviderConfig, voice: VoiceSettings) -> dict[str, object]:
    model_id = f5_model_id(config, voice)
    spec = f5_catalog_spec(model_id)
    try:
        speed: float | None = effective_speed(config.options)
    except ValueError:
        speed = None
    return {
        "adapter": F5_ADAPTER,
        "recipe_version": RECIPE_VERSION,
        "model": None
        if spec is None
        else {
            "model_id": spec.model_id,
            "version": spec.version,
            "files": {f.rel_path: f.sha256 for f in spec.files},
        },
        "model_id": model_id,
        "reference_sha256": voice.reference_sha256,
        "reference_text": voice.reference_text,
        "options": {"speed": speed},
        "seed": SEED,
    }


def synthesis_identity(config: ProviderConfig, voice: VoiceSettings) -> dict[str, object] | None:
    """Local adapters' content identity; None for paid adapters (their keys are unchanged)."""
    if config.adapter == F5_ADAPTER:
        return f5_synthesis_identity(config, voice)
    return None
