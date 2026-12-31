"""Static overlay text: a line on screen, unchanged and in place, for most of a video.

Chinese short videos often carry one for their whole length: a disclaimer across the top
("视频纯属虚构，仅供娱乐，影视效果，请勿模仿"), an account handle, a text watermark. OCR reads it like
any other text, so the subtitle selection took it for the caption whenever the real caption was
short, and a cue whose samples read both got one cover from the top of the frame to the caption.
With the cover following the captions that meant a background box over most of the frame, or the
Vietnamese line drawn at the top.

Such a line is scene text: not a cue, not covered and not a place for the Vietnamese line; it
stays visible as in the source. Real subtitles change text every few seconds, so a line is static
only when the same text is read at the same place in most samples, for a long time. A stable
position alone never makes a line static.
"""

from __future__ import annotations

import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from itertools import pairwise
from statistics import median
from typing import Any

from frameflow.domain.render import MaskKeyframe
from frameflow.domain.types import NormalizedRect
from frameflow.media.extraction.caption_tracks import (
    MIN_SUBTITLE_SCORE,
    CaptionBand,
    CaptionLine,
    subtitle_score,
)

# On screen in at least this share of the sampled frames (or of the video, for stored tracks)...
STATIC_MIN_SHARE = 0.6
# ...and for this long at least: one long caption in a short clip is not an overlay.
STATIC_MIN_MS = 15_000
# A text read this often (share of frames) is checked as a possible overlay.
STATIC_SEED_SHARE = 0.1
# A reading is the overlay's when this share of its characters is found in the overlay's text
# (in runs of two or more): a partly hidden or truncated reading still counts, other text not.
STATIC_TEXT_MATCH = 0.8
STATIC_MIN_CHARS = 2
# A reading is at the overlay's place when its centre is this close vertically (of the frame
# height, or of the overlay's height when that is more) and the two overlap across.
STATIC_CENTRE_DRIFT = 0.015
STATIC_HEIGHT_DRIFT = 0.6
STATIC_MIN_X_OVERLAP = 0.5  # of the narrower one's width
# A caption keyframe holds an overlay when they share this much of the smaller one's area.
STATIC_HIT_SHARE = 0.5
# Where the captions usually are, when nothing else says (the setup's default region).
DEFAULT_CAPTION_REGION = NormalizedRect(x=0.05, y=0.6, width=0.9, height=0.2)


def text_key(text: str) -> str:
    """The text as compared: NFKC, lower case, letters and digits only."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def reads_as(key: str, overlay_key: str) -> bool:
    """Whether a reading (``text_key``) is the overlay's text, whole or in part."""
    if len(key) < STATIC_MIN_CHARS or not overlay_key:
        return False
    if key == overlay_key:
        return True
    blocks = SequenceMatcher(None, overlay_key, key, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 2) >= STATIC_TEXT_MATCH * len(key)


def _area(r: NormalizedRect) -> float:
    return r.width * r.height


def _intersection(a: NormalizedRect, b: NormalizedRect) -> float:
    x = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    y = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    return max(0.0, x) * max(0.0, y)


def _median_rect(rects: Sequence[NormalizedRect]) -> NormalizedRect:
    return NormalizedRect(
        x=median(r.x for r in rects),
        y=median(r.y for r in rects),
        width=max(1e-6, median(r.width for r in rects)),
        height=max(1e-6, median(r.height for r in rects)),
    )


@dataclass(frozen=True)
class StaticOverlay:
    """A static line: its usual text (``text_key``), usual place, and the times it was read
    (empty: the whole video)."""

    key: str
    rect: NormalizedRect
    spans: tuple[tuple[int, int], ...] = ()

    def at_place(self, rect: NormalizedRect) -> bool:
        o = self.rect
        drift = max(STATIC_CENTRE_DRIFT, STATIC_HEIGHT_DRIFT * o.height)
        if abs((rect.y + rect.height / 2) - (o.y + o.height / 2)) > drift:
            return False
        if rect.height > 2 * o.height + 2 * STATIC_CENTRE_DRIFT:
            return False
        across = min(rect.x + rect.width, o.x + o.width) - max(rect.x, o.x)
        return across >= STATIC_MIN_X_OVERLAP * min(rect.width, o.width)

    def matches(self, text: str, rect: NormalizedRect) -> bool:
        """The reading is this overlay: its text, at its place."""
        return self.at_place(rect) and reads_as(text_key(text), self.key)

    def on_during(self, start_ms: int, end_ms: int) -> bool:
        return not self.spans or any(a < end_ms and b > start_ms for a, b in self.spans)

    def held_by(self, rect: NormalizedRect) -> bool:
        """A caption box holds this overlay (it is the overlay, or a union reaching over it)."""
        shared = _intersection(rect, self.rect)
        return shared > 0 and shared >= STATIC_HIT_SHARE * min(_area(rect), _area(self.rect))


def band_lines(band: CaptionBand) -> tuple[CaptionLine, ...]:
    return band.lines or (CaptionLine(band.text, band.rect, band.glyph_height),)


def find_static_overlays(
    observations: Sequence[tuple[int, Sequence[object]]],
) -> list[StaticOverlay]:
    """The static lines among one extraction's per-frame OCR bands (line by line)."""
    frames = len(observations)
    if frames < 2:
        return []
    times = [t for t, _ in observations]
    step = median(b - a for a, b in pairwise(times))
    readings: list[tuple[int, str, NormalizedRect]] = []
    by_key: dict[str, list[tuple[int, NormalizedRect]]] = defaultdict(list)
    for i, (_, bands) in enumerate(observations):
        for band in bands:
            if not isinstance(band, CaptionBand):
                continue
            for line in band_lines(band):
                key = text_key(line.text)
                if len(key) >= STATIC_MIN_CHARS:
                    readings.append((i, key, line.rect))
                    by_key[key].append((i, line.rect))
    needed = max(STATIC_MIN_SHARE * frames, STATIC_MIN_MS / step if step > 0 else frames + 1)
    overlays: list[StaticOverlay] = []
    seeds = sorted(by_key.items(), key=lambda item: -len({i for i, _ in item[1]}))
    for key, seen in seeds:
        if len({i for i, _ in seen}) < STATIC_SEED_SHARE * frames:
            break
        candidate = StaticOverlay(key, _median_rect([r for _, r in seen]))
        if any(o.at_place(candidate.rect) and reads_as(key, o.key) for o in overlays):
            continue
        hit = {i for i, k, r in readings if candidate.at_place(r) and reads_as(k, key)}
        if len(hit) >= needed:
            overlays.append(candidate)
    return overlays


def strip_static_lines(
    bands: Sequence[object], overlays: Sequence[StaticOverlay]
) -> list[object]:
    """The frame's bands without the overlays' lines; a band of nothing else is dropped, one that
    joined an overlay line to others keeps the others (text, place and glyph height)."""
    if not overlays:
        return list(bands)
    from frameflow.media.extraction.ocr import clean_ocr_text

    kept: list[object] = []
    for band in bands:
        if not isinstance(band, CaptionBand):
            kept.append(band)
            continue
        lines = band_lines(band)
        rest = [ln for ln in lines if not any(o.matches(ln.text, ln.rect) for o in overlays)]
        if len(rest) == len(lines):
            kept.append(band)
        elif rest:
            left, top = min(ln.rect.x for ln in rest), min(ln.rect.y for ln in rest)
            right = max(ln.rect.x + ln.rect.width for ln in rest)
            bottom = max(ln.rect.y + ln.rect.height for ln in rest)
            kept.append(replace(
                band,
                text=clean_ocr_text("\n".join(ln.text for ln in rest)),
                rect=NormalizedRect(x=left, y=top, width=right - left, height=bottom - top),
                glyph_height=median(ln.glyph_height for ln in rest),
                lines=tuple(rest),
            ))
    return kept


def _rect_of(raw: object) -> NormalizedRect | None:
    try:
        return NormalizedRect.model_validate(raw)
    except ValueError:
        return None


def static_tracks(tracks: Sequence[Mapping[str, Any]]) -> list[StaticOverlay]:
    """The static lines among an extraction's stored caption tracks (``caption_tracks``): a track
    on screen most of the video whose cues mostly read one text. For data extracted before
    static lines were taken out at extraction time."""
    cues = [c for t in tracks for c in t.get("cues") or [] if isinstance(c, Mapping)]
    if not cues:
        return []
    span = max(int(c.get("end_ms") or 0) for c in cues)
    needed = max(STATIC_MIN_MS, STATIC_MIN_SHARE * span)
    overlays: list[StaticOverlay] = []
    for track in tracks:
        timed = []
        for c in track.get("cues") or []:
            rect = _rect_of(c.get("rect")) if isinstance(c, Mapping) else None
            if rect is not None:
                timed.append((int(c["start_ms"]), int(c["end_ms"]), text_key(str(c.get("text") or "")), rect))
        if not timed or sum(b - a for a, b, _, _ in timed) < needed:
            continue
        lasting: dict[str, int] = defaultdict(int)
        for a, b, key, _ in timed:
            lasting[key] += b - a
        key = max(lasting, key=lambda k: lasting[k])
        same = [(a, b, r) for a, b, k, r in timed if reads_as(k, key)]
        if len(key) >= STATIC_MIN_CHARS and sum(b - a for a, b, _ in same) >= needed:
            overlays.append(StaticOverlay(
                key, _median_rect([r for _, _, r in same]), tuple((a, b) for a, b, _ in same)
            ))
    return overlays


def _kept_whole(rect: NormalizedRect, overlays: Sequence[StaticOverlay]) -> bool:
    """Whether a caption box holding an overlay stays as it is where no other reading replaces
    it: only when the overlay sits on the same row as more text (a handle beside the caption),
    which cannot be cut off, so it is better covered with the overlay than not at all. The
    overlay alone, or a union of it and a row above or below (whose caption, if any, has its own
    reading), is dropped."""
    held = [o for o in overlays if o.held_by(rect)]
    if any(o.at_place(rect) and rect.width <= 1.5 * o.rect.width + 0.02 for o in held):
        return False
    top, bottom = rect.y, rect.y + rect.height
    return not any(
        o.rect.y <= top + STATIC_CENTRE_DRIFT or o.rect.y + o.rect.height >= bottom - STATIC_CENTRE_DRIFT
        for o in held
    ) or all(o.at_place(rect) for o in held)


def _caption_region(kept: Sequence[MaskKeyframe]) -> NormalizedRect:
    from frameflow.media.extraction.cover import main_caption_group, main_caption_region

    group = main_caption_group(tuple(kept))
    return main_caption_region(group) if group else DEFAULT_CAPTION_REGION


def without_static_captions(
    keyframes: Sequence[MaskKeyframe], tracks: object
) -> list[MaskKeyframe]:
    """Caption keyframes with the static lines of ``tracks`` (stored caption tracks) taken out.

    A keyframe holding an overlay (the overlay itself, or a union of it and a caption) is
    replaced, over its time, by the other tracks' readings the subtitle selection would have
    chosen without the overlay; where there is none, it is dropped. Unchanged when the video has
    no static line."""
    mapped = [t for t in tracks if isinstance(t, Mapping)] if isinstance(tracks, list) else []
    overlays = static_tracks(mapped)
    if not overlays:
        return list(keyframes)

    def holds(k: MaskKeyframe) -> bool:
        return any(o.on_during(k.start_ms, k.end_ms) and o.held_by(k.rect) for o in overlays)

    if not any(holds(k) for k in keyframes):
        return list(keyframes)
    kept = [k for k in keyframes if not holds(k)]
    region = _caption_region(kept)
    # The other readings on screen, as the selection would score them, from the tracks OCR took
    # for dialogue (all tracks when none was): the overlay is no reason to cover a sign or a
    # poster instead. Its own cues (and readings joined to it) hold it and are left out.
    dialogue = [t for t in mapped if t.get("classification") == "dialogue_candidate"] or mapped
    readings: list[tuple[int, int, NormalizedRect, float | None, float]] = []
    for track in dialogue:
        for c in track.get("cues") or []:
            rect = _rect_of(c.get("rect")) if isinstance(c, Mapping) else None
            if rect is None or any(o.held_by(rect) for o in overlays):
                continue
            confidence = c.get("confidence")
            score = subtitle_score(rect, confidence if isinstance(confidence, float) else None, region)
            if score >= MIN_SUBTITLE_SCORE:
                glyph = c.get("glyph_height")
                readings.append((
                    int(c["start_ms"]), int(c["end_ms"]), rect,
                    float(glyph) if isinstance(glyph, (int, float)) else None, score,
                ))
    replaced: list[MaskKeyframe] = []
    for k in keyframes:
        if not holds(k):
            continue
        whole = _kept_whole(k.rect, [o for o in overlays if o.on_during(k.start_ms, k.end_ms)])
        during = [r for r in readings if r[0] < k.end_ms and r[1] > k.start_ms]
        cuts = sorted({k.start_ms, k.end_ms, *(t for r in during for t in r[:2] if k.start_ms < t < k.end_ms)})
        for a, b in pairwise(cuts):
            shown = [r for r in during if r[0] < b and r[1] > a]
            if shown:
                _, _, rect, glyph, _ = max(shown, key=lambda r: r[4])
            elif whole:
                rect, glyph = k.rect, None
            else:
                continue
            glyph = glyph if glyph is not None else k.glyph_height
            last = replaced[-1] if replaced else None
            if last is not None and last.end_ms == a and last.rect == rect:
                replaced[-1] = last.model_copy(update={"end_ms": b})
            else:
                replaced.append(MaskKeyframe(start_ms=a, end_ms=b, rect=rect, glyph_height=glyph))
    return sorted([*kept, *replaced], key=lambda k: (k.start_ms, k.end_ms))
