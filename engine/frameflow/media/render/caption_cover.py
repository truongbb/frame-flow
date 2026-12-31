"""Where the original burned-in captions are, and when: what the subtitle covers must hide.

Shared by the FFmpeg blur (``plan``) and the subtitles' background box (``subtitles``), so the
box always holds the blur of the caption it replaces. The Studio mirrors it (preview/cover.ts).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from itertools import accumulate, pairwise

from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    RenderSpecValue,
    SubtitleRegion,
    followed_captions,
)
from frameflow.domain.types import NormalizedRect

# Captions are sampled twice a second; one saved without a glyph height has no lead time yet.
CAPTION_SAMPLE_STEP_MS = 500
COVER_PAD_X = 0.3  # of the glyph height, each side
COVER_PAD_Y = 0.25


@dataclass(frozen=True)
class CaptionCover:
    """One original caption: the area that hides its glyphs, and the source time it is on."""

    rect: NormalizedRect
    start_ms: int
    end_ms: int


def cover_pad(rect: NormalizedRect, glyph: float, aspect: float = 1.0) -> NormalizedRect:
    """Grow an OCR caption box (it hugs the glyphs) so the cover also hides stroke edges.

    ``glyph`` is one line's glyph height and ``aspect`` the frame's height over its width:
    the glyph height is a fraction of the frame height, the side padding of its width."""
    if not glyph:
        return rect
    pad_x, pad_y = COVER_PAD_X * glyph * aspect, COVER_PAD_Y * glyph
    left = max(0.0, rect.x - pad_x)
    top = max(0.0, rect.y - pad_y)
    right = min(1.0, rect.x + rect.width + pad_x)
    bottom = min(1.0, rect.y + rect.height + pad_y)
    return NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)


def glyph_of(k: MaskKeyframe) -> float:
    return k.glyph_height if k.glyph_height is not None else k.rect.height


def caption_windows(
    keyframes: Sequence[MaskKeyframe], duration_ms: int | None = None
) -> list[tuple[int, int]]:
    """When each caption's cover is on: an OCR keyframe exactly (its times already allow for the
    sampling); one without a measured glyph height up to one sample longer on each side, but
    never into the caption before or after it, whose own cover is on by then."""
    ends = sorted(k.end_ms for k in keyframes)
    starts = sorted((k.start_ms, 0 if k.glyph_height is None else 1) for k in keyframes)
    windows = []
    for k in keyframes:
        start, end = k.start_ms, k.end_ms
        if k.glyph_height is None:
            before = bisect_right(ends, k.start_ms)
            start = max(0, k.start_ms - CAPTION_SAMPLE_STEP_MS, ends[before - 1] if before else 0)
            after = bisect_left(starts, (k.end_ms, 0))
            end = k.end_ms + CAPTION_SAMPLE_STEP_MS
            if after < len(starts):
                following, measured = starts[after]
                lead = 0 if measured else CAPTION_SAMPLE_STEP_MS
                end = max(k.end_ms, min(end, following - lead))
        windows.append((start, min(end, duration_ms) if duration_ms else end))
    return windows


# The automatic subtitle box is at least this wide (extraction ``MIN_REGION_WIDTH``).
REGION_MIN_WIDTH = 0.9


def has_own_rect(k: MaskKeyframe, spec: RenderSpecValue, mask: Mask) -> bool:
    """False for a keyframe that only repeats a subtitle box, where in that (wide) box its
    caption is was never saved: an old one with the box's rect, or with the automatic box's
    (as wide as the frame nearly) after the user moved the box."""
    if k.glyph_height is not None:
        return True
    return k.rect not in (spec.subtitle_box, mask.rect) and k.rect.width < REGION_MIN_WIDTH - 1e-6


def main_captions(spec: RenderSpecValue, *, aspect: float) -> list[CaptionCover]:
    """The original captions the main Vietnamese lines replace, as far as their places are known
    (followed captions always are); none when the user switched their cover off."""
    mask = next((m for m in spec.masks if m.id == spec.subtitle_box_mask_id), None)
    if mask is None or not mask.enabled:
        return []
    followed = followed_captions(spec)
    keyframes = followed or mask.keyframes
    return [
        CaptionCover(cover_pad(k.rect, glyph_of(k), aspect), start, end)
        for k, (start, end) in zip(keyframes, caption_windows(keyframes), strict=True)
        if (followed or has_own_rect(k, spec, mask)) and end > start
    ]


def lineless_dialogue_masks(
    spec: RenderSpecValue, lined_regions: Collection[str]
) -> list[Mask]:
    """The caption masks of the shown dialogue regions with no line of their own
    (``lined_regions``: the ids of the regions that have one).

    Their lines were put back in the main track (a later retiming makes new main lines), so the
    main lines replace those captions: the render blurs each caption and the main lines' boxes
    hold it, as they would the subtitle box's own. A name region without lines keeps its text.
    """
    masks = {m.id: m for m in spec.masks}
    found = []
    for region in spec.subtitle_regions:
        mask = masks.get(region.mask_id) if region.mask_id else None
        if (
            region.enabled
            and region.kind == "dialogue"
            and region.id not in lined_regions
            and mask is not None
            and mask.enabled
            and mask.keyframes
        ):
            found.append(mask)
    return found


def lineless_dialogue_captions(
    spec: RenderSpecValue, lined_regions: Collection[str], *, aspect: float
) -> list[CaptionCover]:
    """The covers of ``lineless_dialogue_masks``' captions, where and when the render blurs
    them: each keyframe padded to hide its stroke edges, in its own window."""
    return [
        CaptionCover(cover_pad(k.rect, glyph_of(k), aspect), start, end)
        for mask in lineless_dialogue_masks(spec, lined_regions)
        for k, (start, end) in zip(mask.keyframes, caption_windows(mask.keyframes), strict=True)
        if end > start
    ]


def lined_region_ids(segments: Sequence[object]) -> set[str]:
    """The ids of the regions that have a line of their own among ``segments``."""
    return {
        region_id
        for s in segments
        if isinstance(region_id := getattr(s, "region_id", None), str)
        and getattr(s, "end_ms", 0) > getattr(s, "start_ms", 0)
    }


def region_glyph(region: SubtitleRegion, mask: Mask | None) -> float:
    """One line's glyph height in an AI-confirmed caption region: the median of its keyframes'
    measured heights (the OCR track's), else the region's height."""
    heights = sorted(
        k.glyph_height for k in (mask.keyframes if mask else []) if k.glyph_height is not None
    )
    return heights[len(heights) // 2] if heights else region.rect.height


def region_caption(
    region: SubtitleRegion, mask: Mask | None, start_ms: int, end_ms: int
) -> tuple[NormalizedRect, float]:
    """The place and glyph height of the original caption on in a region during [start, end):
    its own when OCR measured it, else the whole region's (older data, or a region the user
    moved, whose box no longer matches its mask's)."""
    if mask is not None and mask.rect == region.rect:
        found = [
            k for k in mask.keyframes
            if k.glyph_height is not None and k.start_ms < end_ms and k.end_ms > start_ms
        ]
        if found:
            left, top = min(k.rect.x for k in found), min(k.rect.y for k in found)
            right = max(k.rect.x + k.rect.width for k in found)
            bottom = max(k.rect.y + k.rect.height for k in found)
            heights = sorted(glyph_of(k) for k in found)
            return (
                NormalizedRect(x=left, y=top, width=right - left, height=bottom - top),
                heights[len(heights) // 2],
            )
    return region.rect, region_glyph(region, mask)


Span = tuple[int, int, NormalizedRect]


class DrawnLines:
    """The areas of the translated lines drawn in one placement, found by time quickly."""

    def __init__(self, spans: list[Span]) -> None:
        self.spans = sorted(spans, key=lambda t: (t[0], t[1]))
        self._starts = [a for a, _, _ in self.spans]
        self._latest = list(accumulate((b for _, b, _ in self.spans), max))

    def spans_during(self, start: int, end: int) -> list[Span]:
        found = self.spans[bisect_right(self._latest, start) : bisect_left(self._starts, end)]
        return [t for t in found if t[1] > start]

    def during(self, start: int, end: int) -> list[NormalizedRect]:
        return [r for _, _, r in self.spans_during(start, end)]


def clipped(rect: NormalizedRect, lines: Sequence[NormalizedRect]) -> NormalizedRect | None:
    """The part of ``rect`` inside the lines' extent; None when they do not meet."""
    if not lines:
        return None
    left = max(rect.x, min(r.x for r in lines))
    top = max(rect.y, min(r.y for r in lines))
    right = min(rect.x + rect.width, max(r.x + r.width for r in lines))
    bottom = min(rect.y + rect.height, max(r.y + r.height for r in lines))
    if right <= left or bottom <= top:
        return None
    return NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)


def clipped_pieces(
    base: NormalizedRect,
    start: int,
    end: int,
    spans: Sequence[Span],
    fallback: NormalizedRect | None,
) -> list[CaptionCover]:
    """``base`` cut, piece by piece of [start, end), to the lines drawn then. Between lines, to
    the earlier line's box up to the middle of the gap and to the later one's after; before the
    first or after the last, to that line's. ``fallback`` where no line is, or the cut is empty
    (None: nothing)."""
    cuts = sorted({start, end, *(t for a, b, _ in spans for t in (a, b) if start < t < end)})
    pieces: list[tuple[int, int, NormalizedRect | None]] = []
    for a, b in pairwise(cuts):
        shown = [r for s, e, r in spans if s < b and e > a]
        if shown or not spans:
            pieces.append((a, b, (clipped(base, shown) if shown else None) or fallback))
            continue
        before = [t for t in spans if t[1] <= a]
        after = [t for t in spans if t[0] >= b]
        prior = max(before, key=lambda t: t[1]) if before else None
        following = min(after, key=lambda t: t[0]) if after else None
        if prior and following:
            mid = min(b, max(a, (prior[1] + following[0]) // 2))
            for x, y, line in ((a, mid, prior), (mid, b, following)):
                if y > x:
                    pieces.append((x, y, clipped(base, [line[2]]) or fallback))
        else:
            nearest = prior or following
            assert nearest is not None
            pieces.append((a, b, clipped(base, [nearest[2]]) or fallback))
    covers: list[CaptionCover] = []
    for a, b, rect in pieces:
        if rect is None:
            continue
        if covers and covers[-1].rect == rect and covers[-1].end_ms == a:
            covers[-1] = CaptionCover(rect, covers[-1].start_ms, b)
        else:
            covers.append(CaptionCover(rect, a, b))
    return covers


def median_caption(covers: Sequence[NormalizedRect]) -> Callable[[NormalizedRect], NormalizedRect] | None:
    """A rect the size of the median caption cover, centred in a given box; None with none."""
    if not covers:
        return None
    widths = sorted(r.width for r in covers)
    heights = sorted(r.height for r in covers)
    width, height = widths[len(widths) // 2], heights[len(heights) // 2]

    def centred(box: NormalizedRect) -> NormalizedRect:
        w, h = min(width, box.width), min(height, box.height)
        x = min(max(0.0, box.x + (box.width - w) / 2), 1.0 - w)
        y = min(max(0.0, box.y + (box.height - h) / 2), 1.0 - h)
        return NormalizedRect(x=x, y=y, width=w, height=h)

    return centred
