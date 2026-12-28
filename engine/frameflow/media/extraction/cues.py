"""Timed text cues and the segments built from them."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace

from frameflow.domain.enums import ReviewStatus
from frameflow.domain.segment import Segment, segment_content_hash, validate_active_segments
from frameflow.domain.types import new_id

LOW_CONFIDENCE_THRESHOLD = 0.6
_WS = re.compile(r"\s+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


@dataclass(frozen=True)
class Cue:
    start_ms: int
    end_ms: int
    text: str
    confidence: float | None = None
    flags: tuple[str, ...] = ()


def normalize_for_compare(text: str) -> str:
    """NFKC with all whitespace removed (used to compare OCR/ASR/subtitle text)."""
    return _WS.sub("", unicodedata.normalize("NFKC", text))


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    joined = "\n".join(lines).strip()
    return _BLANK_LINES.sub("\n", joined)


def is_low_confidence(cue: Cue) -> bool:
    return cue.confidence is not None and cue.confidence < LOW_CONFIDENCE_THRESHOLD


def review_flags(cue: Cue) -> tuple[str, ...]:
    """Cue flags plus ``low_confidence`` when applicable (as written to the document)."""
    if is_low_confidence(cue) and "low_confidence" not in cue.flags:
        return (*cue.flags, "low_confidence")
    return cue.flags


def clip_cues(cues: Sequence[Cue], duration_ms: int | None) -> list[Cue]:
    out: list[Cue] = []
    for cue in cues:
        if duration_ms is not None:
            if cue.start_ms >= duration_ms:
                continue
            if cue.end_ms > duration_ms:
                cue = replace(cue, end_ms=duration_ms)
        if cue.end_ms > cue.start_ms:
            out.append(cue)
    return out


def build_segments(
    cues: Sequence[Cue],
    *,
    extraction_id: str,
    source_video_id: str,
    duration_ms: int | None,
    now_iso: str,
    region_id: str | None = None,
) -> list[Segment]:
    segments: list[Segment] = []
    for ordinal, cue in enumerate(clip_cues(cues, duration_ms)):
        needs_review = bool(cue.flags) or is_low_confidence(cue)
        segments.append(
            Segment(
                id=new_id(),
                extraction_id=extraction_id,
                source_video_id=source_video_id,
                ordinal=ordinal,
                start_ms=cue.start_ms,
                end_ms=cue.end_ms,
                source_text=cue.text,
                translated_text=None,
                source_confidence=cue.confidence,
                review_status=ReviewStatus.needs_review if needs_review else ReviewStatus.untouched,
                content_hash=segment_content_hash(cue.text, None, cue.start_ms, cue.end_ms, True),
                voice_enabled=region_id is None,
                region_id=region_id,
                updated_at=now_iso,
                user_edited_at=None,
            )
        )
    validate_active_segments(segments, duration_ms)
    return segments


def confidence_summary(cues: Sequence[Cue]) -> dict[str, object]:
    scores = [c.confidence for c in cues if c.confidence is not None]
    return {
        "segment_count": len(cues),
        "mean": sum(scores) / len(scores) if scores else None,
        "min": min(scores) if scores else None,
        "low_confidence_count": sum(1 for c in cues if is_low_confidence(c)),
        "threshold": LOW_CONFIDENCE_THRESHOLD,
    }
