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
from frameflow.domain.voice_engine import ENGINE_ADAPTERS, ENGINE_SUPPORTS_SEED, VoiceEngine
from frameflow.media.models.catalog import (
    F5_MODEL_ID,
    MODEL_CATALOG,
    VIENEU_MODEL_ID,
    VIZIP_MODEL_ID,
    ModelSpec,
)

F5_ADAPTER = "f5_local"
RECIPE_VERSION = 2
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

VIZIP_ADAPTER = "vizip_local"
VIENEU_ADAPTER = "vieneu_local"

# ViZipVoice recipe v1.
VIZIP_RECIPE_VERSION = 1
VIZIP_BASE_SEED = 666
VIZIP_NUM_STEP = 16
VIZIP_GUIDANCE_SCALE = 1.0
VIZIP_T_SHIFT = 0.5
VIZIP_TARGET_RMS = 0.1
VIZIP_FEAT_SCALE = 0.1
VIZIP_DEFAULT_SPEED = 1.0
VIZIP_MIN_SPEED = 0.5
VIZIP_MAX_SPEED = 1.5
VIZIP_MAX_CHUNK_CHARS = 200
VIZIP_GAP_MS = 180
VIZIP_FADE_IN_MS = 20
VIZIP_FADE_OUT_MS = 80
VIZIP_OUTPUT_RATE = 24000

# VieNeu-TTS recipe v1.
VIENEU_RECIPE_VERSION = 1
VIENEU_BASE_SEED = 42
VIENEU_TEMPERATURE = 0.8
VIENEU_TOP_K = 25
VIENEU_TOP_P = 0.95
VIENEU_MAX_CHUNK_CHARS = 256
VIENEU_GAP_MS = 150
VIENEU_OUTPUT_RATE = 48000

_BASE_SEEDS = {VIZIP_ADAPTER: VIZIP_BASE_SEED, VIENEU_ADAPTER: VIENEU_BASE_SEED}
_ADAPTER_ENGINE = {adapter: engine for engine, adapter in ENGINE_ADAPTERS.items()}


def catalog_spec(model_id: str | None) -> ModelSpec | None:
    wanted = model_id or F5_MODEL_ID
    for spec in MODEL_CATALOG:
        if spec.model_id == wanted and spec.area == "tts":
            return spec
    return None


def f5_catalog_spec(model_id: str | None) -> ModelSpec | None:
    return catalog_spec(model_id)


def engine_seed(adapter: str, seed_variant: int) -> int | None:
    """The single owner of base seed + variant; None when the engine takes no seed (F5)."""
    engine: VoiceEngine | None = _ADAPTER_ENGINE.get(adapter)
    if engine is None or not ENGINE_SUPPORTS_SEED[engine] or adapter not in _BASE_SEEDS:
        return None
    return _BASE_SEEDS[adapter] + seed_variant


def vizip_speed(options: Mapping[str, str]) -> float:
    raw = options.get("speed")
    if raw is None:
        return VIZIP_DEFAULT_SPEED
    value = float(raw)
    if not VIZIP_MIN_SPEED <= value <= VIZIP_MAX_SPEED:
        raise ValueError("speed out of range")
    return value


def validate_vizip_options(options: Mapping[str, str]) -> dict[str, list[str]]:
    if "speed" not in options:
        return {}
    try:
        vizip_speed(options)
    except ValueError:
        return {"speed": [f"Must be a number from {VIZIP_MIN_SPEED} to {VIZIP_MAX_SPEED}"]}
    return {}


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


def _model_block(spec: ModelSpec | None) -> dict[str, object] | None:
    if spec is None:
        return None
    return {
        "model_id": spec.model_id,
        "version": spec.version,
        "files": {f.rel_path: f.sha256 for f in spec.files},
    }


def _vizip_identity(
    config: ProviderConfig, voice: VoiceSettings, seed_variant: int
) -> dict[str, object]:
    model_id = effective_model(voice.model, config.model) or VIZIP_MODEL_ID
    try:
        speed: float | None = vizip_speed(config.options)
    except ValueError:
        speed = None
    return {
        "adapter": VIZIP_ADAPTER,
        "recipe_version": VIZIP_RECIPE_VERSION,
        "model": _model_block(catalog_spec(model_id)),
        "model_id": model_id,
        "reference_sha256": voice.reference_sha256,
        "reference_text": voice.reference_text,
        "options": {"speed": speed},
        "seed": engine_seed(VIZIP_ADAPTER, seed_variant),
    }


def _vieneu_identity(
    config: ProviderConfig, voice: VoiceSettings, seed_variant: int
) -> dict[str, object]:
    model_id = effective_model(voice.model, config.model) or VIENEU_MODEL_ID
    return {
        "adapter": VIENEU_ADAPTER,
        "recipe_version": VIENEU_RECIPE_VERSION,
        "model": _model_block(catalog_spec(model_id)),
        "model_id": model_id,
        "reference_sha256": voice.reference_sha256,
        "options": {},
        "seed": engine_seed(VIENEU_ADAPTER, seed_variant),
    }


def synthesis_identity(
    config: ProviderConfig, voice: VoiceSettings, *, seed_variant: int = 0
) -> dict[str, object] | None:
    """Local adapters' content identity; None for paid adapters (their keys are unchanged).

    F5 ignores `seed_variant` so its existing cache keys and audio stay current.
    """
    if config.adapter == F5_ADAPTER:
        return f5_synthesis_identity(config, voice)
    if config.adapter == VIZIP_ADAPTER:
        return _vizip_identity(config, voice, seed_variant)
    if config.adapter == VIENEU_ADAPTER:
        return _vieneu_identity(config, voice, seed_variant)
    return None
