"""Pixel geometry for rendering: normalized rects to pixels, crop, scale and pad.

Source-space rects (masks, crop) are normalized to the orientation-correct
source display frame; watermark rects to the final output frame. All math is
exact (``Fraction``) so the same inputs always give the same pixels.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from frameflow.domain.render import Transform
from frameflow.domain.types import NormalizedRect

PREVIEW_MAX_SIDE = 640

_RATIOS: dict[str, tuple[int, int]] = {
    "9:16": (9, 16),
    "16:9": (16, 9),
    "1:1": (1, 1),
    "4:5": (4, 5),
}


@dataclass(frozen=True)
class PixelRect:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class RenderGeometry:
    source_width: int
    source_height: int
    crop_x: int
    crop_y: int
    crop_width: int
    crop_height: int
    output_width: int
    output_height: int
    content_x: int
    content_y: int
    content_width: int
    content_height: int


def _f(value: float) -> Fraction:
    # Decimal-string conversion keeps 0.1 as 1/10 instead of its binary approximation.
    return Fraction(repr(value))


def _floor_even(value: Fraction | int) -> int:
    return 2 * math.floor(Fraction(value) / 2)


def _round_even(value: Fraction) -> int:
    """Nearest even integer, halves upward."""
    return 2 * math.floor(value / 2 + Fraction(1, 2))


def rect_to_pixels(rect: NormalizedRect, frame_w: int, frame_h: int) -> PixelRect | None:
    """Outward rounding (floor left/top, ceil right/bottom), intersected with the frame."""
    x0 = max(0, math.floor(_f(rect.x) * frame_w))
    y0 = max(0, math.floor(_f(rect.y) * frame_h))
    x1 = min(frame_w, math.ceil((_f(rect.x) + _f(rect.width)) * frame_w))
    y1 = min(frame_h, math.ceil((_f(rect.y) + _f(rect.height)) * frame_h))
    if x1 <= x0 or y1 <= y0:
        return None
    return PixelRect(x0, y0, x1 - x0, y1 - y0)


def _even_span(start: int, size: int, limit: int) -> tuple[int, int]:
    """Make ``size`` even by growing outward when possible, else shrinking."""
    if size % 2 == 0:
        return start, size
    if start + size < limit:
        return start, size + 1
    if start > 0:
        return start - 1, size + 1
    return start, max(2, size - 1)


def crop_to_pixels(rect: NormalizedRect | None, frame_w: int, frame_h: int) -> PixelRect:
    """Source crop in pixels with even width/height; None -> the full (even) frame."""
    full = PixelRect(0, 0, _floor_even(frame_w), _floor_even(frame_h))
    if rect is None:
        return full
    px = rect_to_pixels(rect, frame_w, frame_h)
    if px is None:
        return full
    x, w = _even_span(px.x, px.w, frame_w)
    y, h = _even_span(px.y, px.h, frame_h)
    return PixelRect(x, y, w, h)


def output_rect_to_pixels(rect: NormalizedRect, out_w: int, out_h: int) -> PixelRect:
    """A watermark rect in output pixels (outward rounding, at least 1x1)."""
    px = rect_to_pixels(rect, out_w, out_h)
    if px is None:
        x = min(out_w - 1, math.floor(_f(rect.x) * out_w))
        y = min(out_h - 1, math.floor(_f(rect.y) * out_h))
        return PixelRect(x, y, 1, 1)
    return px


def _ratio_crop(source_w: int, source_h: int, rw: int, rh: int) -> PixelRect:
    max_w, max_h = _floor_even(source_w), _floor_even(source_h)
    ratio = Fraction(rw, rh)
    if Fraction(source_w, source_h) > ratio:
        ideal_w, ideal_h = source_h * ratio, Fraction(source_h)
    else:
        ideal_w, ideal_h = Fraction(source_w), source_w / ratio
    w = max(2, min(max_w, _round_even(ideal_w)))
    h = max(2, min(max_h, _round_even(ideal_h)))
    return PixelRect((source_w - w) // 2, (source_h - h) // 2, w, h)


def _resolve_crop(source_w: int, source_h: int, transform: Transform) -> PixelRect:
    preset = str(transform.crop_preset)
    if preset == "custom":
        return crop_to_pixels(transform.crop_rect, source_w, source_h)
    if preset in _RATIOS:
        return _ratio_crop(source_w, source_h, *_RATIOS[preset])
    return crop_to_pixels(None, source_w, source_h)


def _fit(crop_w: int, crop_h: int, out_w: int, out_h: int) -> tuple[int, int, int, int]:
    scale = min(Fraction(out_w, crop_w), Fraction(out_h, crop_h))
    w = max(2, min(out_w, _floor_even(crop_w * scale)))
    h = max(2, min(out_h, _floor_even(crop_h * scale)))
    return (out_w - w) // 2, (out_h - h) // 2, w, h


def _zoomed(
    crop: PixelRect, box: tuple[int, int, int, int], zoom: Fraction, source_w: int, source_h: int
) -> tuple[PixelRect, tuple[int, int, int, int]]:
    """Zoom about the crop's centre: the source part that shows, and where it lands in the output.

    ``box`` is where the unzoomed crop goes. It always shows the crop's window scaled by ``1/zoom``;
    the part of that window outside the source stays black.
    """

    def axis(start: int, size: int, limit: int, at: int, length: int) -> tuple[int, int, int, int]:
        window = Fraction(size) / zoom
        origin = start + Fraction(size) / 2 - window / 2
        low = 2 * math.ceil(max(Fraction(0), origin) / 2)
        high = _floor_even(min(Fraction(limit), origin + window))
        if high - low < 2:
            low = min(max(0, _floor_even(origin)), _floor_even(limit) - 2)
            high = low + 2
        scale = length / window
        shown = max(2, min(length, _round_even((high - low) * scale)))
        # A window inside the source fills the box exactly, whatever the even rounding did.
        if origin >= 0 and origin + window <= limit:
            return low, high - low, at, length
        offset = _floor_even(max(Fraction(0), (low - origin) * scale))
        return low, high - low, at + min(offset, length - shown), shown

    x, w, cx, cw = axis(crop.x, crop.w, source_w, box[0], box[2])
    y, h, cy, ch = axis(crop.y, crop.h, source_h, box[1], box[3])
    return PixelRect(x, y, w, h), (cx, cy, cw, ch)


def resolve_render_geometry(
    source_width: int, source_height: int, transform: Transform, *, preview: bool = False
) -> RenderGeometry:
    """Crop (source px), output size and the scaled content box inside the padded output.

    ``source_width``/``source_height`` are the display (rotation-applied) dimensions.
    ``preview=True`` shrinks the output proportionally to a longest side of at most
    640 px (for UI and preview encoding only; composition uses the final geometry).
    """
    if source_width < 2 or source_height < 2:
        raise ValueError("Source frame is too small to render")
    crop = _resolve_crop(source_width, source_height, transform)
    if transform.target_width is not None and transform.target_height is not None:
        out_w, out_h = transform.target_width, transform.target_height
    else:
        out_w, out_h = crop.w, crop.h
    if preview and max(out_w, out_h) > PREVIEW_MAX_SIDE:
        factor = Fraction(PREVIEW_MAX_SIDE, max(out_w, out_h))
        out_w, out_h = max(2, _floor_even(out_w * factor)), max(2, _floor_even(out_h * factor))
    cx, cy, cw, ch = _fit(crop.w, crop.h, out_w, out_h)
    if transform.zoom != 1.0:
        crop, (cx, cy, cw, ch) = _zoomed(
            crop, (cx, cy, cw, ch), _f(transform.zoom), source_width, source_height
        )
    return RenderGeometry(
        source_width=source_width,
        source_height=source_height,
        crop_x=crop.x,
        crop_y=crop.y,
        crop_width=crop.w,
        crop_height=crop.h,
        output_width=out_w,
        output_height=out_h,
        content_x=cx,
        content_y=cy,
        content_width=cw,
        content_height=ch,
    )


def source_rect_to_output(
    rect: NormalizedRect, geometry: RenderGeometry, *, mirror: bool = False
) -> PixelRect | None:
    """Map a source-display normalized rectangle through crop, mirror, fit and pad."""
    src = rect_to_pixels(rect, geometry.source_width, geometry.source_height)
    if src is None:
        return None
    ix0 = max(src.x, geometry.crop_x)
    iy0 = max(src.y, geometry.crop_y)
    ix1 = min(src.x + src.w, geometry.crop_x + geometry.crop_width)
    iy1 = min(src.y + src.h, geometry.crop_y + geometry.crop_height)
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    x, y, w, h = ix0 - geometry.crop_x, iy0 - geometry.crop_y, ix1 - ix0, iy1 - iy0
    if mirror:
        x = geometry.crop_width - x - w
    sx = Fraction(geometry.content_width, geometry.crop_width)
    sy = Fraction(geometry.content_height, geometry.crop_height)
    ox = geometry.content_x + int(Fraction(x) * sx)
    oy = geometry.content_y + int(Fraction(y) * sy)
    ow = max(1, int(Fraction(w) * sx))
    oh = max(1, int(Fraction(h) * sy))
    x1, y1 = min(geometry.output_width, ox + ow), min(geometry.output_height, oy + oh)
    ox, oy = max(0, ox), max(0, oy)
    return PixelRect(ox, oy, max(1, x1 - ox), max(1, y1 - oy)) if x1 > ox and y1 > oy else None
