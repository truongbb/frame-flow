# Vendored from https://github.com/iamdinhthuan/ViZipvoice/blob/7c09abc215c775ea0c6377bd018e90aa45bddcc8/zipvoice/vizipvoice.py (Apache-2.0; derived from k2-fsa/ZipVoice). Modified for FrameFlow: text helpers only; the normalizer is passed in (no import-time soe_vinorm, no torch).
"""Vietnamese text helpers of ViZipVoice (torch-free)."""

from __future__ import annotations

import re
from collections.abc import Callable

PUNCTUATION_NO_SPACE_BEFORE = r",.;:!?…%"
OPENING_QUOTES_AND_BRACKETS = r"\(\[\{«“‘"
CLOSING_QUOTES_AND_BRACKETS = r"\)\]\}»”’"


def cleanup_vietnamese_spacing(text: str) -> str:
    text = re.sub(r"\s+", " ", text.strip())
    text = re.sub(
        rf"\s+([{re.escape(PUNCTUATION_NO_SPACE_BEFORE)}])",
        r"\1",
        text,
    )
    text = re.sub(
        rf"\s+([{CLOSING_QUOTES_AND_BRACKETS}])",
        r"\1",
        text,
    )
    text = re.sub(
        rf"([{OPENING_QUOTES_AND_BRACKETS}])\s+",
        r"\1",
        text,
    )
    text = re.sub(
        rf"([{re.escape(PUNCTUATION_NO_SPACE_BEFORE)}])"
        rf"([^\s{CLOSING_QUOTES_AND_BRACKETS}])",
        r"\1 \2",
        text,
    )
    return text.strip()


def normalize_vietnamese_text(text: str, normalizer: Callable[[str], str]) -> str:
    """Upstream ``normalize_vietnamese_text`` with the soe-vinorm normalizer injected."""
    return cleanup_vietnamese_spacing(normalizer(text))


def count_sentence_words(sentence: str) -> int:
    return len(re.findall(r"\w+", sentence, flags=re.UNICODE))


def get_sentence_inference_params(
    sentence: str,
    base_num_step: int,
    base_speed: float,
) -> tuple[int, float, int]:
    word_count = count_sentence_words(sentence)
    if word_count == 1:
        return max(base_num_step, 24), 0.6, word_count
    if 2 <= word_count <= 4:
        return base_num_step, 0.8, word_count
    return base_num_step, base_speed, word_count
