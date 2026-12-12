"""Vietnamese length budget for translations (a heuristic, never a guarantee)."""

from __future__ import annotations

import math

DEFAULT_SPEAKING_RATE_SPS = 4.5


def count_syllables(text: str) -> int:
    """Vietnamese is written one syllable per whitespace-separated token."""
    return sum(1 for token in text.split() if any(c.isalnum() for c in token))


def target_syllables(duration_ms: int, speaking_rate_sps: float) -> int:
    return max(1, math.floor(duration_ms * speaking_rate_sps / 1000 + 1e-9))


def shortened_target_syllables(
    current_syllables: int, raw_ms: int, available_ms: int, max_speed: float
) -> int:
    scaled = math.floor(current_syllables * available_ms * max_speed / max(1, raw_ms) + 1e-9)
    return max(1, min(current_syllables - 1, scaled))
