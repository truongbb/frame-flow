"""Where an anchor-placed watermark lands in an output frame (design 7.6/7.7, plan decision 5).

Pure. ``apps/desktop/src/features/editor/preview/watermark-placement.ts`` mirrors it, and both
sides are checked against ``tests/fixtures/watermark-placement.json``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from frameflow.domain.render import Watermark
from frameflow.domain.types import NormalizedRect

# drawtext's border width when a text watermark sets none (``plan.py``).
DEFAULT_TEXT_OUTLINE_PX = 2.0
# The text box adds this fraction of the font size to the width (half on each side).
TEXT_PAD_FACTOR = 0.2


@dataclass(frozen=True)
class ImageSize:
    width: int
    height: int


@dataclass(frozen=True)
class TextMetrics:
    """drawtext-compatible metrics of one text at ``font_size_px``, in output pixels.

    ``top`` and ``bottom`` are this text's own glyph extents relative to the baseline (``top`` is
    negative above it): drawtext puts y=0 at the tallest glyph's top, not at the font's ascent.
    """

    advance: float
    top: float
    bottom: float


TextMeasure = Callable[[Watermark], TextMetrics | None]

_COLUMNS = {"left": 0, "center": 1, "right": 2}
_ROWS = {"top": 0, "middle": 1, "bottom": 2}


def _anchor_parts(anchor: str) -> tuple[int, int]:
    """(row, column) of an anchor name, each 0 (start), 1 (center) or 2 (end)."""
    if anchor == "center":
        return 1, 1
    row, column = anchor.split("_")
    return _ROWS[row], _COLUMNS[column]


def _outline(w: Watermark) -> float:
    return w.outline_px if w.outline_px is not None else DEFAULT_TEXT_OUTLINE_PX


def text_box(w: Watermark, metrics: TextMetrics) -> tuple[int, int]:
    """Pixel size of a text watermark's box (decision 3); needs ``font_size_px``."""
    size = w.font_size_px or 0
    outline = _outline(w)
    width = math.ceil(metrics.advance + 2 * outline + TEXT_PAD_FACTOR * size)
    height = math.ceil((metrics.bottom - metrics.top) + 2 * outline)
    return width, height


def text_inset(w: Watermark) -> tuple[float, float]:
    """Where drawtext's (0, 0) sits inside the box, in output pixels.

    Only a placed text watermark has an inset; a legacy rect keeps drawtext at (0, 0).
    """
    if w.placement is None or w.kind != "text":
        return 0.0, 0.0
    outline = _outline(w)
    return outline + TEXT_PAD_FACTOR / 2 * (w.font_size_px or 0), outline


def _axis(start_aligned: int, out: float, margin: float, size: float) -> float:
    if start_aligned == 0:
        pos = margin
    elif start_aligned == 1:
        pos = (out - size) / 2
    else:
        pos = out - margin - size
    return min(max(pos, 0.0), out - size)


def resolve_watermark_rect(
    w: Watermark,
    out_w: int,
    out_h: int,
    *,
    image_size: ImageSize | None = None,
    measure: TextMeasure | None = None,
) -> NormalizedRect:
    """The watermark's rect in this output frame, as fractions of it.

    No ``placement``: ``w.rect``. A placement whose input is missing (image size or text metrics
    not known yet) also gives ``w.rect``, the last resolved value.
    """
    placement = w.placement
    if placement is None:
        return w.rect
    if w.kind == "image":
        if image_size is None or image_size.width <= 0 or image_size.height <= 0:
            return w.rect
        width = placement.width_pct / 100 * out_w
        height = width * image_size.height / image_size.width
    else:
        metrics = measure(w) if measure is not None else None
        if metrics is None or w.font_size_px is None:
            return w.rect
        box_w, box_h = text_box(w, metrics)
        width, height = float(box_w), float(box_h)
    width, height = min(width, out_w), min(height, out_h)
    row, column = _anchor_parts(placement.anchor)
    x = _axis(column, out_w, placement.margin_x_pct / 100 * out_w, width)
    y = _axis(row, out_h, placement.margin_y_pct / 100 * out_h, height)
    return NormalizedRect(x=x / out_w, y=y / out_h, width=width / out_w, height=height / out_h)
