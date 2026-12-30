"""Measures a text watermark the way FFmpeg's ``drawtext`` lays it out (design 7.7).

Not ``font_measure``: that measures libass cells for subtitles. ``drawtext`` puts y=0 at the top of
the tallest glyph of *this* text and advances by plain FreeType glyph advances, so the metrics are
the text's own ink extents, taken with PIL's basic layout (no shaping, like drawtext).
"""

from __future__ import annotations

from pathlib import Path

from PIL import ImageFont

from frameflow.media.render.watermark_placement import TextMetrics


def measure_drawtext(font_path: Path, text: str, font_size_px: int) -> TextMetrics:
    """Advance and glyph extents of ``text`` at ``font_size_px``, in output pixels.

    ``top`` is negative above the baseline, ``bottom`` positive below it.
    """
    if not text:
        return TextMetrics(0.0, 0.0, 0.0)
    font = ImageFont.truetype(str(font_path), font_size_px, layout_engine=ImageFont.Layout.BASIC)
    _, top, _, bottom = font.getbbox(text, anchor="ls")
    return TextMetrics(advance=float(font.getlength(text)), top=float(top), bottom=float(bottom))
