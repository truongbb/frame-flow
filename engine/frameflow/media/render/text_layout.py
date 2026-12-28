"""Text measuring, line wrapping and the rounded-box path behind rounded/pill subtitle boxes.

libass cannot round its boxes, so a rounded box is an ASS vector drawing sized here from the
real text: the line widths come from the font file at the size libass draws it, and the lines
are wrapped here (the text event then turns libass's own wrapping off with ``\\q2``), so box
and text always agree.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

# Cubic-bezier constant for a quarter circle.
_KAPPA = 0.5522847498
# Measure at a large size so hinting never rounds an advance by a visible fraction of a pixel.
_PROBE_EM = 2000

Measure = Callable[[str], float]


@dataclass(frozen=True)
class _Face:
    font: ImageFont.FreeTypeFont
    # libass sizes a font so that its cell height (OS/2 win ascent + descent) is the ASS font
    # size; the em the glyphs are drawn at is this fraction of it.
    em_per_size: float


def _sfnt_tables(data: bytes) -> dict[bytes, int]:
    count = struct.unpack_from(">H", data, 4)[0]
    return {
        data[12 + 16 * i : 16 + 16 * i]: struct.unpack_from(">I", data, 20 + 16 * i)[0]
        for i in range(count)
    }


def _em_per_size(data: bytes) -> float:
    """``unitsPerEm / cell height`` the way libass derives its glyph size from the font size."""
    tables = _sfnt_tables(data)
    upem = struct.unpack_from(">H", data, tables[b"head"] + 18)[0]
    cell = 0
    if b"OS/2" in tables:
        ascent, descent = struct.unpack_from(">HH", data, tables[b"OS/2"] + 74)
        cell = ascent + descent
    if cell == 0 and b"hhea" in tables:
        ascent, descent = struct.unpack_from(">hh", data, tables[b"hhea"] + 4)
        cell = ascent - descent
    return upem / cell if cell > 0 else 1.0


@lru_cache(maxsize=32)
def _load_face(path: str, mtime_ns: int) -> _Face | None:
    del mtime_ns  # part of the cache key: a replaced file is read again
    try:
        data = Path(path).read_bytes()
        return _Face(ImageFont.truetype(path, _PROBE_EM), _em_per_size(data))
    except (OSError, ValueError, struct.error, KeyError):
        return None


def font_measure(path: Path | None, font_size: int) -> Measure | None:
    """Width in script pixels of a line drawn by libass at ``font_size``; None when the font
    cannot be read (callers then estimate)."""
    if path is None:
        return None
    try:
        face = _load_face(str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if face is None:
        return None
    scale = font_size * face.em_per_size / _PROBE_EM
    font = face.font
    return lambda line: font.getlength(line) * scale if line else 0.0


def estimate_measure(font_size: int) -> Measure:
    """Rough width for when no font file is at hand."""
    return lambda line: sum(0.95 if ord(c) >= 0x2E80 else 0.52 for c in line) * font_size


def _is_wide(char: str) -> bool:
    return ord(char) >= 0x2E80


def _tokens(paragraph: str) -> list[tuple[str, str]]:
    """(separator before it, text): words split at spaces, every CJK character on its own."""
    tokens: list[tuple[str, str]] = []
    for word in paragraph.split():
        sep = " "
        run = ""
        for char in word:
            if _is_wide(char):
                if run:
                    tokens.append((sep, run))
                    run, sep = "", ""
                tokens.append((sep, char))
                sep = ""
            else:
                run += char
        if run:
            tokens.append((sep, run))
    return tokens


def _pieces(text: str, limit: float, measure: Measure) -> list[str]:
    """A token, split between characters when it is wider than a whole line."""
    if measure(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for char in text:
        if current and measure(current + char) > limit:
            pieces.append(current)
            current = ""
        current += char
    return [*pieces, current] if current else pieces


def _fill(tokens: Sequence[tuple[str, str]], limit: float, measure: Measure) -> list[str]:
    """Greedy lines from the top, each at most ``limit`` unless one token alone is wider."""
    lines: list[str] = []
    current = ""
    for sep, text in tokens:
        for n, piece in enumerate(_pieces(text, limit, measure)):
            candidate = current + (sep if n == 0 else "") + piece if current else piece
            if current and measure(candidate) > limit:
                lines.append(current)
                current = piece
            else:
                current = candidate
    return [*lines, current] if current else lines


def _fill_from_bottom(
    tokens: Sequence[tuple[str, str]], limit: float, measure: Measure
) -> list[str]:
    """Greedy lines from the last token up, so the bottom lines are the fullest."""
    lines: list[str] = []
    current = ""
    join = ""  # what sits between the token being added and ``current``
    for sep, text in reversed(tokens):
        for piece in reversed(_pieces(text, limit, measure)):
            candidate = piece + join + current if current else piece
            if current and measure(candidate) > limit:
                lines.append(current)
                current = piece
            else:
                current = candidate
            join = ""
        join = sep
    return [current, *lines[::-1]] if current else lines[::-1]


def _wrap_paragraph(paragraph: str, limit: float, measure: Measure) -> list[str]:
    tokens = _tokens(paragraph)
    if not tokens:
        return [""]
    lines = _fill(tokens, limit, measure)
    count = len(lines)
    if count < 2:
        return lines
    # Balance: the narrowest line width that still takes the same number of lines.
    low, high = max(measure(line) for line in lines) / count, limit
    best = _fill_from_bottom(tokens, limit, measure)
    for _ in range(14):
        mid = (low + high) / 2
        trial = _fill_from_bottom(tokens, mid, measure)
        if len(trial) <= count:
            best, high = trial, mid
        else:
            low = mid
    return best


def wrap_lines(text: str, limit: float, measure: Measure) -> list[str]:
    """``text`` (LF line breaks kept) as lines no wider than ``limit`` where it can be, split at
    spaces and between CJK characters, the lines of a paragraph balanced in width."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        lines += _wrap_paragraph(paragraph, max(1.0, limit), measure)
    return lines


def corner_radius(shape: str, radius_px: int, width: float, height: float) -> float:
    """The radius of a ``rounded``/``pill`` box, never more than half of its shorter side."""
    half = min(width, height) / 2
    return half if shape == "pill" else min(float(radius_px), half)


def _n(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def rounded_rect_path(width: float, height: float, radius: float) -> str:
    """ASS drawing commands (``\\p1``) of a rounded rectangle from (0, 0), corners as beziers."""
    w, h = width, height
    r = max(0.0, min(radius, w / 2, h / 2))
    if r <= 0:
        return f"m 0 0 l {_n(w)} 0 {_n(w)} {_n(h)} 0 {_n(h)}"
    c = r * (1 - _KAPPA)
    return " ".join(
        [
            f"m {_n(r)} 0",
            f"l {_n(w - r)} 0",
            f"b {_n(w - c)} 0 {_n(w)} {_n(c)} {_n(w)} {_n(r)}",
            f"l {_n(w)} {_n(h - r)}",
            f"b {_n(w)} {_n(h - c)} {_n(w - c)} {_n(h)} {_n(w - r)} {_n(h)}",
            f"l {_n(r)} {_n(h)}",
            f"b {_n(c)} {_n(h)} 0 {_n(h - c)} 0 {_n(h - r)}",
            f"l 0 {_n(r)}",
            f"b 0 {_n(c)} {_n(c)} 0 {_n(r)} 0",
        ]
    )
