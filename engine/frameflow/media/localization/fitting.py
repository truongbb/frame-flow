"""TTS fitting: pad, speed up, borrow the following gap, or report overflow (never truncate)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Literal

from frameflow.domain.hashing import sha256_json
from frameflow.domain.localization import ProviderConfig, effective_model
from frameflow.domain.preset import FittingOptions, VoiceSettings

GAP_GUARD_MS = 150
FIT_VERSION = 1
RAW_AUDIO_FORMAT = "wav_s16le_48000_mono_v1"


@dataclass(frozen=True)
class FitPlan:
    kind: Literal["pad", "speed", "borrow", "overflow"]
    speed: float
    voice_start_ms: int
    voice_end_ms: int
    borrow_limit_ms: int | None
    overflow_ms: int

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def borrow_limit_for(seg_end_ms: int, next_start_ms: int | None, duration_ms: int) -> int:
    """Furthest end a voice may reach: 150 ms before the next cue (or the source end)."""
    if next_start_ms is None:
        return max(seg_end_ms, duration_ms)
    return max(seg_end_ms, min(next_start_ms - GAP_GUARD_MS, duration_ms))


def plan_fit(
    *, raw_ms: int, start_ms: int, end_ms: int, borrow_limit_ms: int, options: FittingOptions
) -> FitPlan:
    slot = end_ms - start_ms
    s = options.max_speed
    limit = borrow_limit_ms if options.allow_gap_borrow else None
    if raw_ms <= slot:
        return FitPlan("pad", 1.0, start_ms, end_ms, limit, 0)
    if raw_ms <= slot * s + 1e-9:
        return FitPlan("speed", raw_ms / slot, start_ms, end_ms, limit, 0)
    need = math.ceil(raw_ms / s - 1e-9)
    if options.allow_gap_borrow and start_ms + need <= borrow_limit_ms:
        return FitPlan("borrow", s, start_ms, start_ms + need, limit, 0)
    available_end = borrow_limit_ms if options.allow_gap_borrow else end_ms
    return FitPlan(
        "overflow", s, start_ms, start_ms + need, limit, need - (available_end - start_ms)
    )


def raw_tts_key(
    *, text: str, config: ProviderConfig, voice: VoiceSettings, seed_variant: int = 0
) -> str:
    """Raw voice cache key; local adapters add their static content identity (R2-4)."""
    from frameflow.media.tts_local.identity import synthesis_identity

    value: dict[str, object] = {
        "text": text,
        "provider_id": config.provider_id,
        "adapter": config.adapter,
        "model": effective_model(voice.model, config.model),
        "options": dict(config.options),
        "voice_id": voice.voice_id,
        "format": RAW_AUDIO_FORMAT,
    }
    identity = synthesis_identity(config, voice, seed_variant=seed_variant)
    if identity is not None:
        value["synthesis_identity"] = identity
    return sha256_json(value)


def fit_key(
    *,
    raw_sha256: str,
    start_ms: int,
    end_ms: int,
    borrow_limit_ms: int | None,
    options: FittingOptions,
) -> str:
    return sha256_json(
        {
            "raw_sha256": raw_sha256,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "borrow_limit_ms": borrow_limit_ms if options.allow_gap_borrow else None,
            "max_speed": options.max_speed,
            "allow_gap_borrow": options.allow_gap_borrow,
            "fit_version": FIT_VERSION,
        }
    )
