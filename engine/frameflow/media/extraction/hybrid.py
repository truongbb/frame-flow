"""Hybrid mode: ASR timing and text, OCR as a per-cue cross-check."""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass, replace

from frameflow.errors import ErrorCode
from frameflow.media.extraction.asr import asr_input_label, prepare_asr_audio, transcribe
from frameflow.media.extraction.cues import Cue, normalize_for_compare
from frameflow.media.extraction.modes import HybridCandidate, ModeEnv, ModeOutcome
from frameflow.media.extraction.ocr import run_ocr

HYBRID_AGREEMENT_RATIO = 0.8


@dataclass(frozen=True)
class HybridMatch:
    cues: tuple[Cue, ...]
    candidates: tuple[HybridCandidate, ...]
    unmatched_ocr: tuple[Cue, ...]


def text_similarity(a: str, b: str) -> float:
    left, right = normalize_for_compare(a), normalize_for_compare(b)
    if not left and not right:
        return 1.0
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio()


def _overlap(a: Cue, b: Cue) -> int:
    return min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms)


def match_hybrid(asr: Sequence[Cue], ocr: Sequence[Cue]) -> HybridMatch:
    ocr_sorted = sorted(ocr, key=lambda c: (c.start_ms, c.end_ms))
    cues: list[Cue] = []
    candidates: list[HybridCandidate] = []
    for cue in asr:
        best: Cue | None = None
        best_overlap = 0
        for o in ocr_sorted:  # strict ">" keeps the earlier OCR start on ties
            overlap = _overlap(cue, o)
            if overlap > best_overlap:
                best, best_overlap = o, overlap
        if best is None:
            candidates.append(HybridCandidate(cue.text, None, None, None, None, None))
            cues.append(cue)
            continue
        agrees = text_similarity(cue.text, best.text) >= HYBRID_AGREEMENT_RATIO
        candidates.append(
            HybridCandidate(
                cue.text, best.text, best.confidence, best.start_ms, best.end_ms, agrees
            )
        )
        cues.append(cue if agrees else replace(cue, flags=(*cue.flags, "hybrid_disagreement")))
    unmatched = tuple(o for o in ocr_sorted if not any(_overlap(a, o) > 0 for a in asr))
    return HybridMatch(tuple(cues), tuple(candidates), unmatched)


def run_hybrid(env: ModeEnv, *, load_warnings: Sequence[str] = ()) -> ModeOutcome:
    if env.input.asr_input_kind != "vocals" and not env.probe.audio:
        return ModeOutcome(
            "unsupported", (), error_code=ErrorCode.NO_AUDIO_STREAM, warnings=("use_ocr_mode",)
        )
    wav = prepare_asr_audio(env)
    if wav is None:
        return ModeOutcome(
            "unsupported", (), error_code=ErrorCode.NO_AUDIO_STREAM, warnings=("use_ocr_mode",)
        )
    asr_cues, asr_warnings = transcribe(env, wav)
    ocr_outcome = run_ocr(env)
    if ocr_outcome.status == "unsupported":
        return ocr_outcome
    assert env.asr is not None and env.ocr is not None
    models = (env.asr.used, env.ocr.used)
    label = asr_input_label(env)
    warnings = [*load_warnings, *asr_warnings]
    if not asr_cues:
        if ocr_outcome.cues:
            warnings.append("ocr_text_without_speech")
        return ModeOutcome(
            "no_content",
            (),
            warnings=(*warnings, "no_speech_found"),
            models=models,
            asr_input=label,
            candidates=(),
            unmatched_ocr=ocr_outcome.cues,
        )
    match = match_hybrid(asr_cues, ocr_outcome.cues)
    if any(c.agrees is False for c in match.candidates):
        warnings.append("hybrid_disagreement")
    if match.unmatched_ocr:
        warnings.append("unmatched_ocr_text")
    return ModeOutcome(
        "complete",
        match.cues,
        warnings=tuple(warnings),
        models=models,
        asr_input=label,
        candidates=match.candidates,
        unmatched_ocr=match.unmatched_ocr,
        subtitle_bounds=ocr_outcome.subtitle_bounds,
        subtitle_keyframes=ocr_outcome.subtitle_keyframes,
    )
