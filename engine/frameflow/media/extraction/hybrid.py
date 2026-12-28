"""Hybrid mode: ASR timing and text with OCR as a per-cue cross-check, plus the on-screen
lines that nobody speaks."""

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
# A line can first be sampled this long after it appears (one frame at the default 2 FPS).
HYBRID_SAMPLE_MS = 500
# Below agreement, but still the same line read two ways (a misheard or misread one).
HYBRID_SAME_LINE_RATIO = 0.5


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


def _repeats_speech(line: Cue, touching: Sequence[Cue]) -> bool:
    """Whether the line is what is said in the cues it touches, which may split it differently."""
    if any(text_similarity(a.text, line.text) >= HYBRID_SAME_LINE_RATIO for a in touching):
        return True
    text = normalize_for_compare(line.text)
    said = "".join(normalize_for_compare(a.text) for a in touching)
    blocks = difflib.SequenceMatcher(None, said, text, autojunk=False).get_matching_blocks()
    # Single characters match by chance in a longer text; runs do not.
    shared = sum(b.size for b in blocks if b.size >= min(2, len(text)))
    return shared >= len(text) * HYBRID_SAME_LINE_RATIO


def _spoken_nearby(line: Cue, asr: Sequence[Cue], sample_ms: int) -> bool:
    """Whether the line was said around the time it was sampled, in one cue or several in a row.

    Sampling can catch a line only after it was spoken, so cues it does not touch count too;
    those must say the whole line, not just share some of its characters.
    """
    near = sorted((a for a in asr if _overlap(a, line) >= -sample_ms), key=lambda a: a.start_ms)
    # Texts that agree are close in length: 2 * shorter / (shorter + longer) >= the ratio. A caption
    # that stays on screen through a long talk is then compared with short runs of cues only.
    size = len(normalize_for_compare(line.text))
    longest = size * (2 / HYBRID_AGREEMENT_RATIO - 1) + 1
    for first in range(len(near)):
        said = ""
        for cue in near[first:]:
            said += normalize_for_compare(cue.text)
            if len(said) > longest:
                break
            if text_similarity(said, line.text) >= HYBRID_AGREEMENT_RATIO:
                return True
    return False


def _unspoken_part(line: Cue, asr: Sequence[Cue], sample_ms: int) -> Cue | None:
    """The on-screen line cut to its longest stretch without speech, or None when speech covers it.

    Sampled OCR edges often reach a little into the next spoken cue, and segments must not
    overlap. A line that is mostly spoken over, or that repeats what is said, adds nothing.
    """
    if _spoken_nearby(line, asr, sample_ms):
        return None
    touching = sorted((a for a in asr if _overlap(a, line) > 0), key=lambda a: a.start_ms)
    if not touching:
        return line
    if _repeats_speech(line, touching):
        return None
    free: list[tuple[int, int]] = []
    at = line.start_ms
    for a in touching:
        free.append((at, a.start_ms))
        at = max(at, a.end_ms)
    free.append((at, line.end_ms))
    start, end = max(free, key=lambda part: part[1] - part[0])
    if (end - start) * 2 <= line.end_ms - line.start_ms:
        return None
    return replace(line, start_ms=start, end_ms=end)


def match_hybrid(
    asr: Sequence[Cue], ocr: Sequence[Cue], sample_ms: int = HYBRID_SAMPLE_MS
) -> HybridMatch:
    """Cues in time order with one candidate each; ``unmatched_ocr`` lists the lines OCR added."""
    # A line that stands on its own is no reading of the speech beside it, so only the others
    # are compared with a spoken cue.
    spoken: list[Cue] = []
    unmatched: list[Cue] = []
    rows: list[tuple[Cue, HybridCandidate]] = []
    for line in sorted(ocr, key=lambda c: (c.start_ms, c.end_ms)):
        part = _unspoken_part(line, asr, sample_ms)
        if part is None:
            spoken.append(line)
            continue
        unmatched.append(line)
        rows.append(
            (
                part,
                HybridCandidate("", line.text, line.confidence, line.start_ms, line.end_ms, None),
            )
        )
    for cue in asr:
        best: Cue | None = None
        best_overlap = 0
        for o in spoken:  # strict ">" keeps the earlier OCR start on ties
            overlap = _overlap(cue, o)
            if overlap > best_overlap:
                best, best_overlap = o, overlap
        if best is None:
            rows.append((cue, HybridCandidate(cue.text, None, None, None, None, None)))
            continue
        agrees = text_similarity(cue.text, best.text) >= HYBRID_AGREEMENT_RATIO
        candidate = HybridCandidate(
            cue.text, best.text, best.confidence, best.start_ms, best.end_ms, agrees
        )
        kept = cue if agrees else replace(cue, flags=(*cue.flags, "hybrid_disagreement"))
        rows.append((kept, candidate))
    rows.sort(key=lambda row: (row[0].start_ms, row[0].end_ms))
    return HybridMatch(
        tuple(cue for cue, _ in rows), tuple(candidate for _, candidate in rows), tuple(unmatched)
    )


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
        warnings.append("no_speech_found")
        if not ocr_outcome.cues:
            return ModeOutcome(
                "no_content",
                (),
                warnings=tuple(warnings),
                models=models,
                asr_input=label,
                candidates=(),
                caption_tracks=ocr_outcome.caption_tracks,
            )
        warnings.append("ocr_text_without_speech")
    sample_ms = max(HYBRID_SAMPLE_MS, round(1000 / env.input.sample_fps))
    match = match_hybrid(asr_cues, ocr_outcome.cues, sample_ms)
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
        caption_tracks=ocr_outcome.caption_tracks,
    )
