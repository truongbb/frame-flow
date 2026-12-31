"""Spatial tracking helpers for multi-region burned-in caption OCR.

OCR proposes tracks only.  Callers still need an AI/user decision before a track
is activated or covered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import hypot
from statistics import median
from typing import Any

from frameflow.domain.types import NormalizedRect
from frameflow.media.extraction.backends import OcrResult
from frameflow.media.extraction.cues import Cue


@dataclass(frozen=True)
class CaptionLine:
    """One reading row of a band: its text, place and glyph height (normalized)."""

    text: str
    rect: NormalizedRect
    glyph_height: float


@dataclass(frozen=True)
class CaptionBand:
    """One OCR text band in normalized display coordinates.

    ``lines`` are its rows when the backend reports them (empty: the band is one line), so a
    static overlay line joined to a caption row can be taken out of the band alone."""

    text: str
    confidence: float | None
    rect: NormalizedRect
    glyph_height: float
    lines: tuple[CaptionLine, ...] = ()


# A band scoring below this is not taken for the subtitle at all.
MIN_SUBTITLE_SCORE = 2.0


def subtitle_score(rect: NormalizedRect, confidence: float | None, region: NormalizedRect) -> float:
    """How much a text band looks like the subtitle: wide, centred, in the lower part of the
    frame, near the setup's caption region and confidently read."""
    left, right = rect.x, rect.x + rect.width
    y = rect.y + rect.height / 2
    center = (left + right) / 2
    coverage = min(1.0, (right - left) / 0.6)
    return float(
        coverage * 2
        + (1 - abs(center - 0.5) * 2)
        + (0.6 if y >= 0.4 else 0)
        - abs(y - (region.y + region.height / 2)) * 0.5
        + (confidence or 0) * 0.2
    )


@dataclass(frozen=True)
class BandObservation:
    t_ms: int
    band: CaptionBand


def _union(rects: list[NormalizedRect]) -> NormalizedRect:
    left, top = min(r.x for r in rects), min(r.y for r in rects)
    right, bottom = max(r.x + r.width for r in rects), max(r.y + r.height for r in rects)
    return NormalizedRect(x=left, y=top, width=max(1e-6, right - left), height=max(1e-6, bottom - top))


@dataclass
class CaptionTrack:
    id: str
    observations: list[BandObservation] = field(default_factory=list)

    @property
    def last(self) -> CaptionBand:
        return self.observations[-1].band

    def on_line(self, band: CaptionBand) -> bool:
        """The band is at the track's usual height in the frame, in text about as tall.

        Comparing with the last band alone let a track drift: one sign read between two captions
        joined it, then the next sign near that one, and the region grew over all of them.
        """
        rects = [o.band.rect for o in self.observations]
        centre = median(r.y + r.height / 2 for r in rects)
        typical = median(r.height for r in rects)
        glyph = median(o.band.glyph_height for o in self.observations)
        if band.glyph_height > 2 * glyph or band.rect.height > 3.5 * typical:
            return False
        if abs(band.rect.y + band.rect.height / 2 - centre) <= max(0.02, 0.75 * typical):
            return True
        # Two or three lines grow up or down from the usual line: one edge stays where it was.
        top = median(r.y for r in rects)
        bottom = median(r.y + r.height for r in rects)
        edge = min(abs(band.rect.y - top), abs(band.rect.y + band.rect.height - bottom))
        return edge <= 0.4 * typical and band.rect.height >= 1.5 * typical

    def accepts(self, band: CaptionBand) -> bool:
        if not self.on_line(band):
            return False
        previous = self.last.rect
        x_overlap = max(0.0, min(previous.x + previous.width, band.rect.x + band.rect.width) - max(previous.x, band.rect.x))
        y_overlap = max(0.0, min(previous.y + previous.height, band.rect.y + band.rect.height) - max(previous.y, band.rect.y))
        intersection = x_overlap * y_overlap
        union = previous.width * previous.height + band.rect.width * band.rect.height - intersection
        if union > 0 and intersection / union >= 0.12:
            return True
        pcx, pcy = previous.x + previous.width / 2, previous.y + previous.height / 2
        bcx, bcy = band.rect.x + band.rect.width / 2, band.rect.y + band.rect.height / 2
        # A text band can resize as glyphs change.  Centre distance in glyph-height
        # units is more stable than a fixed pixel threshold.
        scale = max(previous.height, band.glyph_height, 0.01)
        return hypot(pcx - bcx, pcy - bcy) <= max(0.06, scale * 2.5)

    def append(self, t_ms: int, band: CaptionBand) -> None:
        self.observations.append(BandObservation(t_ms, band))

    @staticmethod
    def _place(found: list[BandObservation]) -> dict[str, Any]:
        """Where one cue's text was: the extent of its readings, and one line's glyph height."""
        if not found:
            return {}
        rects = [o.band.rect for o in found]
        usual = median(r.height for r in rects)
        return {
            # One reading much taller than the cue's others is a misreading.
            "rect": _union([r for r in rects if r.height <= 1.5 * usual]).model_dump(),
            "glyph_height": median(o.band.glyph_height for o in found),
        }

    def as_candidate(self, *, fps: float, duration_ms: int | None, merge_gap_ms: int) -> dict[str, Any] | None:
        if len(self.observations) < 2:
            return None
        times = [o.t_ms for o in self.observations]
        step = round(1000 / fps)
        on_screen = sum(min(step, max(0, duration_ms - t)) if duration_ms is not None else step for t in times)
        if on_screen < 300:
            return None
        from frameflow.media.extraction.ocr import OcrSample, classify_ocr_result, merge_ocr_samples

        samples: list[OcrSample] = []
        for index, observation in enumerate(self.observations):
            if index and observation.t_ms - self.observations[index - 1].t_ms > step * 1.5:
                samples.append(OcrSample(self.observations[index - 1].t_ms + step, "blank", "", None))
            samples.append(classify_ocr_result(observation.t_ms, OcrResult(observation.band.text, observation.band.confidence)))
        cues = merge_ocr_samples(samples, fps=fps, merge_gap_ms=merge_gap_ms, duration_ms=duration_ms, min_duration_ms=0)
        # Each cue keeps its own place: that is what its cover hides. The track's box, where the
        # translated lines go, leaves out boxes much taller than its usual line (misreadings).
        placed = [
            self._place([o for o in self.observations if cue.start_ms <= o.t_ms < cue.end_ms])
            for cue in cues
        ]
        rects = [o.band.rect for o in self.observations]
        typical = median(r.height for r in rects)
        box = _union([r for r in rects if r.height <= 1.5 * typical])
        left, top, right, bottom = box.x, box.y, box.x + box.width, box.y + box.height
        # Mean absolute movement from the extent centre, useful for AI review.
        cx, cy = (left + right) / 2, (top + bottom) / 2
        jitter = sum(hypot((r.x + r.width / 2) - cx, (r.y + r.height / 2) - cy) for r in rects) / len(rects)
        confidence_values = [o.band.confidence for o in self.observations if o.band.confidence is not None]
        glyph_heights = [o.band.glyph_height for o in self.observations]
        distinct = {o.band.text.strip() for o in self.observations if o.band.text.strip()}
        # Frequent changes at a stable position are a useful dialogue pre-classifier;
        # this is only a hint and never authorizes covering the source.
        changes = sum(1 for a, b in zip(self.observations, self.observations[1:]) if a.band.text.strip() != b.band.text.strip())
        classification = "dialogue_candidate" if len(self.observations) >= 3 and changes >= max(1, len(self.observations) // 4) and jitter <= 0.04 else "unknown"
        return {
            "id": self.id,
            "rect": NormalizedRect(x=left, y=top, width=max(1e-6, right - left), height=max(1e-6, bottom - top)).model_dump(),
            "cues": [
                {"start_ms": cue.start_ms, "end_ms": cue.end_ms, "text": cue.text, "confidence": cue.confidence, "flags": list(cue.flags), **place}
                for cue, place in zip(cues, placed, strict=True)
            ],
            "features": {
                "on_screen_ms": on_screen,
                "distinct_texts": len(distinct),
                "position_jitter": jitter,
                "mean_glyph_height": sum(glyph_heights) / len(glyph_heights),
                # One line's height for the region's cover padding (robust to two-line frames).
                "median_glyph_height": sorted(glyph_heights)[len(glyph_heights) // 2],
                "mean_confidence": sum(confidence_values) / len(confidence_values) if confidence_values else None,
            },
            "samples": [{"t_ms": o.t_ms, "text": o.band.text} for o in self.observations[:3]],
            "classification": classification,
        }


def track_bands(
    observations: list[tuple[int, list[CaptionBand]]],
    *,
    fps: float,
    duration_ms: int | None,
    merge_gap_ms: int,
) -> tuple[list[dict[str, Any]], dict[str, list[Cue]]]:
    tracks: list[CaptionTrack] = []
    next_id = 1
    for t_ms, bands in observations:
        # A band is assigned once per frame; process wide bands first to avoid
        # small overlapping OCR boxes stealing a stable track.
        assigned: set[int] = set()
        for band in sorted(bands, key=lambda b: b.rect.width * b.rect.height, reverse=True):
            matches = [(i, tracks[i]) for i in range(len(tracks)) if i not in assigned and tracks[i].accepts(band)]
            if matches:
                index = min(matches, key=lambda item: abs(item[1].last.rect.y - band.rect.y))[0]
                tracks[index].append(t_ms, band)
                assigned.add(index)
            else:
                track = CaptionTrack(f"track_{next_id}")
                next_id += 1
                track.append(t_ms, band)
                tracks.append(track)
                assigned.add(len(tracks) - 1)
    candidates: list[dict[str, Any]] = []
    cues_by_id: dict[str, list[Cue]] = {}
    for track in tracks:
        candidate = track.as_candidate(fps=fps, duration_ms=duration_ms, merge_gap_ms=merge_gap_ms)
        if candidate is None:
            continue
        candidates.append(candidate)
        cues_by_id[track.id] = [
            Cue(int(c["start_ms"]), int(c["end_ms"]), str(c["text"]), c["confidence"], tuple(c["flags"]))
            for c in candidate["cues"]
        ]
    return candidates, cues_by_id
