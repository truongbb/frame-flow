"""Subtitle serialization: source-time ASS (burned in, shared with JASSUB) and
output-time SRT/VTT exports.

ASS events stay in source time because the subtitles filter runs before the
global speed step; only the exported SRT/VTT divide times by the speed.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import accumulate, pairwise
from pathlib import Path
from typing import Protocol

from frameflow.domain.render import (
    CaptionLookup,
    RenderSpecValue,
    SubtitleRegion,
    SubtitleStyle,
    followed_captions,
)
from frameflow.domain.types import NormalizedRect
from frameflow.media.render import fonts as bundled_fonts
from frameflow.media.render.caption_cover import (
    CAPTION_SAMPLE_STEP_MS,
    CaptionCover,
    DrawnLines,
    caption_windows,
    clipped_pieces,
    cover_pad,
    glyph_of,
    has_own_rect,
    lined_region_ids,
    lineless_dialogue_captions,
    lineless_dialogue_masks,
    main_captions,
    median_caption,
    region_caption,
)
from frameflow.media.render.fonts import DEFAULT_FONT_FAMILY
from frameflow.media.render.geometry import PixelRect, RenderGeometry, source_rect_to_output
from frameflow.media.render.text_layout import (
    Measure,
    corner_radius,
    estimate_measure,
    font_measure,
    rounded_rect_path,
    wrap_lines,
)

WORD_JOINER = "⁠"
_HEX_COLOR = re.compile(r"^#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?$")
_NEWLINES = re.compile(r"\r\n|\r|\n")
_BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
# Colour steps of a gradient subtitle background.
GRADIENT_STRIPS = 24


@dataclass(frozen=True)
class BoxSpan:
    """A part of the time a line's background box is on, and the caption covers it must hold."""

    start_ms: int
    end_ms: int
    covers: tuple[PixelRect, ...] = ()
    # Before or after the line itself, while the caption it replaces is still on screen.
    beyond_line: bool = False


@dataclass(frozen=True)
class _OtherCover(PixelRect):
    """The blur of another mask (a tracked face or plate may be one, not a caption): a line holds
    it only where it is under the line's own box, not merely at its height."""


def _on_line(c: PixelRect, box: tuple[int, int, int, int]) -> bool:
    """Whether ``c`` is on the line whose box is ``box`` (left, top, right, bottom): at its height
    and, for another mask's blur, across its width too."""
    if not (c.y < box[3] and c.y + c.h > box[1]):
        return False
    return not isinstance(c, _OtherCover) or (c.x < box[2] and c.x + c.w > box[0])


class SubtitleCue(Protocol):
    """The read-only cue fields shared by persisted snapshots and draft previews."""

    @property
    def start_ms(self) -> int: ...

    @property
    def end_ms(self) -> int: ...

    @property
    def translated_text(self) -> str | None: ...


def _round_half_up(value: Fraction) -> int:
    return int((value + Fraction(1, 2)).__floor__())


def to_output_ms(source_ms: int, speed: float) -> int:
    """Source-time milliseconds to output time at global speed ``speed``."""
    return _round_half_up(Fraction(source_ms) / Fraction(str(speed)))


def ass_color(css: str, *, opacity: float = 1.0) -> str:
    """``#RRGGBB`` / ``#RRGGBBAA`` to ASS ``&HAABBGGRR`` (ASS alpha 00 = opaque)."""
    match = _HEX_COLOR.match(css)
    if match is None:
        raise ValueError(f"Invalid color {css!r}")
    rgb = match.group(1).upper()
    alpha = Fraction(int(match.group(2), 16), 255) if match.group(2) else Fraction(1)
    transparency = 1 - Fraction(str(opacity)) * alpha
    aa = min(255, max(0, _round_half_up(transparency * 255)))
    return f"&H{aa:02X}{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}"


def _cues(segments: Sequence[SubtitleCue]) -> Iterator[tuple[SubtitleCue, str]]:
    for seg in segments:
        text = seg.translated_text
        if text is None or not text.strip():
            continue
        yield seg, text


def _normalize_text(text: str) -> str:
    """LF line breaks, no blank lines (a blank line ends an SRT/VTT cue)."""
    text = _NEWLINES.sub("\n", text)
    return _BLANK_LINES.sub("\n", text).strip("\n")


def _escape_ass_text(text: str) -> str:
    # Backslashes first so the \N inserted below stays an escape; a word joiner
    # after every user backslash keeps \N, \n, \h and override tags literal.
    text = text.replace("\\", "\\" + WORD_JOINER)
    text = text.replace("{", "｛").replace("}", "｝")
    return _NEWLINES.sub(r"\\N", text)


def _ass_field(value: str) -> str:
    """A Style-line field: no separators or line breaks."""
    return _NEWLINES.sub(" ", value).replace(",", " ").strip()


def _ass_time(ms: int, *, minimum_cs: int = 0) -> tuple[str, int]:
    cs = max(minimum_cs, _round_half_up(Fraction(ms, 10)))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}", cs


def _num(value: float) -> str:
    return f"{value:g}"


def _text_width(line: str, font_size: int) -> float:
    """Rough width of one line: only places the gradient, so the font is not measured."""
    return sum(0.95 if ord(c) >= 0x2E80 else 0.47 for c in line) * font_size


def _gradient_events(
    seg_times: str,
    body: str,
    text: str,
    style: SubtitleStyle,
    *,
    area: tuple[int, int],
    column: int,
    baseline: tuple[int, int],
    play_res: tuple[int, int],
    margins: str,
) -> list[str]:
    """The cue's background box once per strip, each clipped to its strip and in its colour.

    ``area`` is the horizontal span the text wraps in, ``column`` where its lines sit there
    (0 left, 1 centre, 2 right); ``baseline`` is (anchor y, vertical third:
    0 bottom, 1 middle, 2 top). The outer strips run to the frame's edge, so an estimate that is
    off still paints the whole box.
    """
    assert style.background_rgba is not None and style.background_end_rgba is not None
    size = style.font_size_px
    left, right = area
    room = max(1, right - left)
    widths = [_text_width(line, size) for line in _NEWLINES.sub("\n", text).split("\n")]
    vertical = style.background_direction == "vertical"
    if vertical:
        total = sum(max(1, math.ceil(w / room)) for w in widths) * size
        anchor, third = baseline
        low = anchor - (total if third == 0 else total // 2 if third == 1 else 0)
        high = low + total
    else:
        pad = _box_padding(style)
        line = min(room, max(widths))
        start = left + (0, (room - line) / 2, room - line)[column]
        low, high = round(start - pad), round(start + line + pad)
    return _strip_events(
        style,
        low=low,
        high=high,
        vertical=vertical,
        play_res=play_res,
        dialogue=lambda i, clip, bgr, transparency: (
            f"Dialogue: {i},{seg_times},Box,,{margins},0,,"
            f"{{\\clip({clip})\\3c&H{bgr}&\\3a&H{transparency}&}}{body}"
        ),
    )


def _strip_events(
    style: SubtitleStyle,
    *,
    low: int,
    high: int,
    vertical: bool,
    play_res: tuple[int, int],
    dialogue: Callable[[int, str, str, str], str],
) -> list[str]:
    """One event per colour strip of a gradient spanning ``low``..``high`` (along the gradient's
    axis), built by ``dialogue(layer, clip, "BBGGRR", "AA")``. The outer strips run to the
    frame's edge."""
    assert style.background_rgba is not None and style.background_end_rgba is not None
    width, height = play_res
    limit = height if vertical else width
    first = [int(style.background_rgba[i : i + 2], 16) for i in (1, 3, 5, 7)]
    last = [int(style.background_end_rgba[i : i + 2], 16) for i in (1, 3, 5, 7)]
    events = []
    for i in range(GRADIENT_STRIPS):
        a = 0 if i == 0 else round(low + (high - low) * i / GRADIENT_STRIPS)
        final = i == GRADIENT_STRIPS - 1
        b = limit if final else round(low + (high - low) * (i + 1) / GRADIENT_STRIPS)
        # Even edges: an odd one blends into the neighbouring strip's 4:2:0 chroma.
        a = max(0, min(limit, a // 2 * 2))
        b = limit if final else max(0, min(limit, b // 2 * 2))
        if b <= a:
            continue
        k = i / (GRADIENT_STRIPS - 1)
        r, g, bl, alpha = (round(x + (y - x) * k) for x, y in zip(first, last, strict=True))
        clip = f"0,{a},{width},{b}" if vertical else f"{a},0,{b},{height}"
        # One layer per strip: libass moves overlapping events of one layer apart.
        events.append(dialogue(i, clip, f"{bl:02X}{g:02X}{r:02X}", f"{255 - alpha:02X}"))
    return events


def _lines_height(text: str, style: SubtitleStyle, room: int) -> int:
    """Estimated height of a cue wrapped to ``room``, with its outline or background."""
    size = style.font_size_px
    rows = _NEWLINES.sub("\n", text).split("\n")
    count = sum(max(1, math.ceil(_text_width(row, size) / max(1, room))) for row in rows)
    return math.ceil(count * size * 1.2) + 2 * _box_padding(style)


def _box_padding(style: SubtitleStyle) -> int:
    """Room between the text and the edge of its background."""
    return max(round(style.outline_px), round(style.font_size_px * 0.2))


def _ass_face(style: SubtitleStyle, family: str) -> tuple[str, str]:
    """ASS ``Fontname`` and ``Bold`` field for the style's weight.

    libass's ``Bold`` field is a flag (any value but 0 means 700: a numeric weight there
    changes nothing), and only a family's regular and bold faces answer to the family name. So
    the bundled family is addressed face by face, by the full name of the face nearest the
    weight. A font the user uploaded is one file: from 600 up its regular face is emboldened by
    libass (synthetic bold), and lighter weights cannot be had.
    """
    if style.font_artifact_id is None:
        try:
            return bundled_fonts.bundled_face(family, style.font_weight).ass_name, "0"
        except KeyError:
            pass
    return family, "-1" if style.font_weight >= 600 else "0"


def _font_file_for(style: SubtitleStyle, family: str, font_path: Path | None) -> Path | None:
    """The readable font file libass draws with (the custom font's, else the bundled face of
    the style's weight); None when there is none."""
    path = font_path
    if path is None and style.font_artifact_id is None:
        try:
            path = bundled_fonts.bundled_font_path(family, style.font_weight)
        except KeyError:
            path = None
    return path if font_measure(path, style.font_size_px) is not None else None


def _measure_for(style: SubtitleStyle, family: str, font_path: Path | None) -> Measure:
    """Line widths from the font file libass draws with, or an estimate when none can be read."""
    path = _font_file_for(style, family, font_path)
    return font_measure(path, style.font_size_px) or estimate_measure(style.font_size_px)


def _side_padding(style: SubtitleStyle, pad: int, radius: float) -> int:
    """Horizontal padding of a rounded box: ``pad``, or more where the corner arc would cross the
    first line's ink (which starts a little inside the line box, ``pad`` + 15% of the font size
    from the top)."""
    inset = pad + 0.15 * style.font_size_px
    rest = max(0.0, radius - inset)
    clear = radius - math.sqrt(max(0.0, radius * radius - rest * rest))
    return max(pad, math.ceil(clear))


def _box_radius(style: SubtitleStyle, width: float, height: float) -> float:
    """The corner radius of a hand-drawn background: none for a square one."""
    if style.background_shape == "square":
        return 0.0
    return corner_radius(style.background_shape, style.background_radius_px, width, height)


def _box_events(
    times: str,
    edges: tuple[int, int, int, int],
    style: SubtitleStyle,
    play_res: tuple[int, int],
) -> list[str]:
    """The background box (left, top, right, bottom) as drawings: one, or a gradient's strips."""
    assert style.background_rgba is not None
    left, top, right, bottom = edges
    width, height = right - left, bottom - top
    shape = rounded_rect_path(width, height, _box_radius(style, width, height))
    place = f"\\an7\\pos({left},{top})\\p1\\bord0\\shad0"
    if style.background_end_rgba is None:
        colour = ass_color(style.background_rgba)
        return [
            (
                f"Dialogue: 0,{times},Default,,0,0,0,,"
                f"{{{place}\\1c&H{colour[4:]}&\\1a&H{colour[2:4]}&}}{shape}"
            )
        ]
    vertical = style.background_direction == "vertical"
    return _strip_events(
        style,
        low=top if vertical else left,
        high=bottom if vertical else right,
        vertical=vertical,
        play_res=play_res,
        dialogue=lambda i, clip, bgr, transparency: (
            f"Dialogue: {i},{times},Default,,0,0,0,,"
            f"{{{place}\\clip({clip})\\1c&H{bgr}&\\1a&H{transparency}&}}{shape}"
        ),
    )


def _hold_covers(
    box: tuple[int, int, int, int],
    covers: Sequence[PixelRect],
    style: SubtitleStyle,
    play_res: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """``box`` (left, top, right, bottom) grown just enough to hold the caption covers on its
    line, corners included; None when none of them is on its line."""
    held = [c for c in covers if _on_line(c, box)]
    return _grown(box, held, style, play_res) if held else None


def _grown(
    box: tuple[int, int, int, int],
    held: Sequence[PixelRect],
    style: SubtitleStyle,
    play_res: tuple[int, int],
) -> tuple[int, int, int, int]:
    """``box`` (left, top, right, bottom) grown just enough to hold all of ``held``, corners
    included."""
    left, top, right, bottom = box
    x0, y0 = min(c.x for c in held), min(c.y for c in held)
    x1, y1 = max(c.x + c.w for c in held), max(c.y + c.h for c in held)
    top, bottom = min(top, y0), max(bottom, y1)
    left, right = min(left, x0), max(right, x1)
    # A round corner must not cut into the cover either: room for its arc at the cover's edge.
    radius = _box_radius(style, right - left, bottom - top)
    rest = max(0.0, radius - min(y0 - top, bottom - y1))
    arc = math.ceil(radius - math.sqrt(max(0.0, radius * radius - rest * rest)))
    left, right = min(left, x0 - arc), max(right, x1 + arc)
    return max(0, left), max(0, top), min(play_res[0], right), min(play_res[1], bottom)


# A line is shown this much longer at most, before or after its time, while the caption it
# replaces is on screen and its box is there anyway.
TEXT_HOLD_MS = 1000


def _shown_over_captions(
    seg_times: str,
    spans: Sequence[tuple[str, BoxSpan]],
    under_line: Callable[[PixelRect], bool],
) -> tuple[str, list[tuple[str, BoxSpan]]]:
    """The line's ASS times stretched over its box's spans just before and after it (while a
    caption under its box is on: up to ``TEXT_HOLD_MS``), and the spans with those parts made
    the line's own. The spans before and after a line never reach another line in the same box,
    so the stretched line overlaps none."""

    def ms(clock: str) -> int:
        h, m, s = clock.split(":")
        return round((int(h) * 3600 + int(m) * 60 + float(s)) * 1000)

    start, end = (ms(t) for t in seg_times.split(","))
    held = [b for _, b in spans if b.beyond_line and any(under_line(c) for c in b.covers)]
    first = max(min((b.start_ms for b in held if b.end_ms <= start), default=start), start - TEXT_HOLD_MS)
    last = min(max((b.end_ms for b in held if b.start_ms >= end), default=end), end + TEXT_HOLD_MS)
    if (first, last) == (start, end):
        return seg_times, list(spans)
    out: list[tuple[str, BoxSpan]] = []
    for _, b in spans:
        parts = (
            [(b.start_ms, b.end_ms, False)]
            if not b.beyond_line
            else [
                (b.start_ms, min(b.end_ms, first), True),
                (max(b.start_ms, first), min(b.end_ms, last), False),
                (max(b.start_ms, last), b.end_ms, True),
            ]
        )
        for a, z, beyond in parts:
            if z > a:
                out.append(
                    (f"{_ass_time(a)[0]},{_ass_time(z)[0]}", replace(b, start_ms=a, end_ms=z, beyond_line=beyond))
                )
    return f"{_ass_time(first)[0]},{_ass_time(last)[0]}", out


def _rounded_events(
    seg_times: str,
    text: str,
    style: SubtitleStyle,
    *,
    measure: Measure,
    play_res: tuple[int, int],
    area: tuple[int, int],
    alignment: int,
    margin_vertical: int,
    box: PixelRect | None,
    clamp: bool,
    margins: str,
    spans: Sequence[tuple[str, BoxSpan]] = (),
) -> list[str]:
    """A cue with a background drawn by hand: the box as a vector drawing under the text.

    The lines are wrapped here to the width left inside ``area`` (and libass's own wrapping is
    switched off with ``\\q2``), so the box is the measured block of lines plus the padding.
    ``box`` centres the block in a region (``clamp``: keeping it inside the frame), otherwise
    the style's alignment and margins place it, with an explicit position so the box knows
    where the text is. ``spans`` (each with its ASS times) split the box's time where the
    original captions under it change: it holds those, and is no larger than that needs.
    """
    assert style.background_rgba is not None
    height = play_res[1]
    size = style.font_size_px
    pad = _box_padding(style)
    cue = _normalize_text(text)
    side = pad
    for _ in range(3):
        lines = wrap_lines(cue, area[1] - area[0] - 2 * side, measure)
        # Big corners cut into the ends of the lines: widen the sides until the text clears them.
        radius = corner_radius(
            style.background_shape,
            style.background_radius_px,
            math.inf,
            len(lines) * size + 2 * pad,
        )
        wider = _side_padding(style, pad, radius)
        if wider == side:
            break
        side = wider
    box_w = max(measure(line) for line in lines) + 2 * side
    box_h = len(lines) * size + 2 * pad
    if box:
        anchor = 5
        px, py = box.x + box.w // 2, box.y + box.h // 2
        if clamp:
            half = min(height / 2, box_h / 2)
            py = round(max(half, min(height - half, py)))
        left, top = px - box_w / 2, py - box_h / 2
    else:
        column, row = (alignment - 1) % 3, (alignment - 1) // 3
        anchor = alignment
        px = (area[0], (area[0] + area[1]) // 2, area[1])[column]
        py = (height - margin_vertical, height // 2, margin_vertical)[row]
        left = (px - side, px - box_w / 2, px + side - box_w)[column]
        top = (py + pad - box_h, py - box_h / 2, py - pad)[row]
    left, top = round(left), round(top)
    line_box = (left, top, left + round(box_w), top + round(box_h))
    seg_times, spans = _shown_over_captions(
        seg_times,
        spans,
        lambda c: _on_line(c, line_box),
    )
    # The captions the box holds while the line is on: all of them at once, so the box stays the
    # same for the whole line (a box that changed under still text would show the text jump off
    # its middle), with the lines centred on them, so the box is centred on the lines.
    held = [
        c
        for _, span in spans
        if not span.beyond_line
        for c in span.covers
        if _on_line(c, line_box)
    ]
    if held:
        middle = (min(c.y for c in held) + max(c.y + c.h for c in held)) / 2
        shift = round(middle - (top + box_h / 2))
        lowest, highest = -top, height - round(box_h) - top  # the lines stay in the frame
        if lowest <= highest:
            shift = max(lowest, min(highest, shift))
        py, top = py + shift, top + shift
        if box:
            # Across too: a caption wider than the lines (or off their middle) leaves them in the
            # middle of the box that holds it.
            centre = (min(c.x for c in held) + max(c.x + c.w for c in held)) / 2
            across = round(centre - (left + box_w / 2))
            lowest, highest = -left, play_res[0] - round(box_w) - left
            if lowest <= highest:
                across = max(lowest, min(highest, across))
            px, left = px + across, left + across
        line_box = (left, top, left + round(box_w), top + round(box_h))
    events: list[str] = []
    boxes: list[tuple[str, tuple[int, int, int, int]]] = []
    for times, span in spans:
        if span.beyond_line and (grown := _hold_covers(line_box, span.covers, style, play_res)):
            boxes.append((times, grown))  # before or after the line, while its caption is on
    boxes.append((seg_times, _grown(line_box, held, style, play_res) if held else line_box))
    layer = 1 if style.background_end_rgba is None else GRADIENT_STRIPS
    for times, edges in boxes:
        events += _box_events(times, edges, style, play_res)
    body = _escape_ass_text("\n".join(lines))
    events.append(
        f"Dialogue: {layer},{seg_times},Default,,{margins},0,,"
        f"{{\\q2\\an{anchor}\\pos({px},{py})}}{body}"
    )
    return events


def serialize_ass(
    segments: Sequence[SubtitleCue],
    style: SubtitleStyle,
    *,
    play_res: tuple[int, int],
    font_family: str | None = None,
    subtitle_box: NormalizedRect | None = None,
    mirror: bool = False,
    subtitle_box_pixels: PixelRect | None = None,
    line_boxes: Sequence[PixelRect | None] = (),
    font_path: Path | None = None,
    box_spans: Sequence[Sequence[BoxSpan]] = (),
    extra_boxes: Sequence[tuple[int, int, PixelRect]] = (),
) -> str:
    """ASS script with source-time events; ``font_family`` None -> ``style.font_family``.

    ``line_boxes`` (one per segment) places single lines in a box of their own. ``font_path``
    is the uploaded font file the style uses, if any: rounded boxes are sized by measuring it.
    ``box_spans`` (one list per segment) are the original captions each background box hides;
    ``extra_boxes`` (source-time start, end, output rect) are captions with no line around them,
    which get a background box of their own, so no blur is ever seen without a box.
    """
    width, height = play_res
    font = _ass_field(font_family or style.font_family or "") or DEFAULT_FONT_FAMILY
    primary = ass_color(style.primary_color)
    outline = ass_color(style.outline_color)
    back = ass_color(style.background_rgba) if style.background_rgba else outline
    gradient = style.background_rgba is not None and style.background_end_rgba is not None
    # libass BorderStyle 4: one box behind the whole cue in BackColour, grown by Shadow, and the
    # text keeps its own outline. (BorderStyle 3 paints the box in the outline colour.)
    solid = style.background_rgba is not None and not gradient
    # A rounded or pill box is drawn by hand (below), not by libass: the text keeps just its outline.
    # So is a square one that has to hold the original captions.
    rounded = style.background_rgba is not None and (
        style.background_shape != "square" or any(box_spans)
    )
    border_style = 4 if solid and not rounded else 1
    shadow = (0 if rounded else _box_padding(style)) if solid else style.shadow_px
    face, bold = _ass_face(style, font)
    measure = _measure_for(style, font, font_path) if rounded else None
    box = subtitle_box_pixels or (
        source_rect_to_output(
            subtitle_box,
            RenderGeometry(width, height, 0, 0, width, height, width, height, 0, 0, width, height),
            mirror=mirror,
        )
        if subtitle_box
        else None
    )
    alignment = 2 if box else style.alignment
    ml = box.x if box else style.margin_left_px
    mr = max(0, width - box.x - box.w) if box else style.margin_right_px
    mv = style.margin_vertical_px
    fontsize = style.font_size_px
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{face},{fontsize},{primary},{primary},{outline},{back},"
            f"{bold},0,0,0,100,100,0,0,{border_style},{_num(style.outline_px)},{_num(shadow)},"
            f"{alignment},{ml},{mr},{mv},1"
        ),
        *(
            [
                (
                    f"Style: Box,{face},{fontsize},&HFFFFFFFF,&HFFFFFFFF,{back},&HFF000000,"
                    f"{bold},0,0,0,100,100,0,0,3,0,0,{alignment},{ml},{mr},{mv},1"
                )
            ]
            if gradient and not rounded
            else []
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if style.background_rgba is not None:
        for start_ms, end_ms, r in extra_boxes:
            times = f"{_ass_time(start_ms)[0]},{_ass_time(end_ms)[0]}"
            edges = (max(0, r.x), max(0, r.y), min(width, r.x + r.w), min(height, r.y + r.h))
            if edges[2] > edges[0] and edges[3] > edges[1]:
                lines += _box_events(times, edges, style, play_res)
    own = {id(seg): line for seg, line in zip(segments, line_boxes, strict=False) if line}
    spans_of = {id(seg): spans for seg, spans in zip(segments, box_spans, strict=False)}
    style_margins, common = (ml, mr), box
    for seg, text in _cues(segments):
        box = own.get(id(seg), common)
        ml, mr = style_margins
        margins = "0,0"
        if box and box is not common:
            # An event margin of 0 means the style's, so keep at least 1.
            ml, mr = max(1, box.x), max(1, width - box.x - box.w)
            margins = f"{ml},{mr}"
        start, start_cs = _ass_time(seg.start_ms)
        end, _ = _ass_time(seg.end_ms, minimum_cs=start_cs + 1)
        if rounded:
            assert measure is not None
            seg_spans = spans_of.get(id(seg), ())
            lines += _rounded_events(
                f"{start},{end}",
                text,
                style,
                measure=measure,
                play_res=play_res,
                area=(ml, width - mr),
                alignment=alignment,
                margin_vertical=mv,
                box=box,
                clamp=box is not common,
                margins=margins,
                spans=[(f"{_ass_time(b.start_ms)[0]},{_ass_time(b.end_ms)[0]}", b) for b in seg_spans],
            )
            continue
        body = _escape_ass_text(text)
        if box:
            # Centre the lines in the box: it is also the blurred region they replace.
            middle = box.y + box.h // 2
            if box is not common:
                # A caption may sit at the very edge, where taller lines would leave the frame.
                half = min(height // 2, _lines_height(text, style, box.w) // 2)
                middle = max(half, min(height - half, middle))
            body = f"{{\\an5\\pos({box.x + box.w // 2},{middle})}}" + body
        if gradient:
            row = (alignment - 1) // 3
            if not box:
                middle = height // 2
            anchor = middle if box or row == 1 else (height - mv if row == 0 else mv)
            lines += _gradient_events(
                f"{start},{end}",
                f"{{\\xbord{_box_padding(style)}\\ybord0}}{body}",
                text,
                style,
                area=(ml, width - mr),
                column=1 if box else (alignment - 1) % 3,
                baseline=(anchor, 1 if box else row),
                play_res=play_res,
                margins=margins,
            )
        layer = GRADIENT_STRIPS if gradient else 0
        lines.append(f"Dialogue: {layer},{start},{end},Default,,{margins},0,,{body}")
    return "\n".join(lines) + "\n"


def _output_span(seg: SubtitleCue, speed: float, start_ms: int = 0) -> tuple[int, int]:
    start = to_output_ms(seg.start_ms - start_ms, speed)
    return start, max(start + 1, to_output_ms(seg.end_ms - start_ms, speed))


@dataclass(frozen=True)
class _KeptCue:
    start_ms: int
    end_ms: int
    translated_text: str | None


def _kept_cues(
    segments: Sequence[SubtitleCue], window: tuple[int, int] | None
) -> Sequence[SubtitleCue]:
    """The cues inside the kept part of the video, cut at its edges (still in source time)."""
    if window is None:
        return segments
    low, high = window
    return [
        _KeptCue(max(s.start_ms, low), min(s.end_ms, high), s.translated_text)
        for s in segments
        if s.end_ms > low and s.start_ms < high
    ]


def _clock(ms: int, sep: str) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{milli:03d}"


def serialize_srt(
    segments: Sequence[SubtitleCue], *, speed: float, window: tuple[int, int] | None = None
) -> str:
    """SubRip cues in output time (source time / speed), numbered from 1. ``window``: the kept
    source time, whose start is output time zero."""
    blocks = []
    for index, (seg, text) in enumerate(_cues(_kept_cues(segments, window)), start=1):
        start, end = _output_span(seg, speed, window[0] if window else 0)
        blocks.append(
            f"{index}\n{_clock(start, ',')} --> {_clock(end, ',')}\n{_normalize_text(text)}\n"
        )
    return "\n".join(blocks)


def _escape_vtt(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def serialize_vtt(
    segments: Sequence[SubtitleCue], *, speed: float, window: tuple[int, int] | None = None
) -> str:
    """WebVTT cues in output time; markup characters (and so ``-->``) are escaped."""
    blocks = ["WEBVTT\n"]
    for seg, text in _cues(_kept_cues(segments, window)):
        start, end = _output_span(seg, speed, window[0] if window else 0)
        blocks.append(
            f"{_clock(start, '.')} --> {_clock(end, '.')}\n{_escape_vtt(_normalize_text(text))}\n"
        )
    return "\n".join(blocks)


def line_rect(rect: NormalizedRect) -> NormalizedRect:
    """Room for a line centred on the caption it replaces (placement, not the cover)."""
    centre = rect.x + rect.width / 2
    # Vietnamese lines run longer than the Chinese they replace.
    half = max(rect.width / 2, min(0.45, centre, 1 - centre))
    left, right = max(0.0, centre - half), min(1.0, centre + half)
    return NormalizedRect(x=left, y=rect.y, width=right - left, height=rect.height)


def expanded_subtitle_rect(
    rect: NormalizedRect,
    text: str | None,
    style: SubtitleStyle,
    geometry: RenderGeometry,
    font_path: Path | None = None,
) -> NormalizedRect:
    """Grow a cover to contain the translated line drawn over ``rect``.

    OCR boxes describe the burned-in source text, while a Vietnamese translation can be much
    wider.  ASS and the blur mask must use the same available width, otherwise the translation
    visibly hangs outside the area that hides the original caption.  The returned rectangle stays
    centred on the source caption and is clipped to the source frame.
    """
    if not text or not text.strip():
        return rect
    measure = _measure_for(style, style.font_family, font_path)
    longest = max((measure(line) for line in _NEWLINES.sub("\n", text).split("\n")), default=0.0)
    desired_px = longest + 2 * _box_padding(style)
    current = source_rect_to_output(rect, geometry)
    if current is None:
        return rect
    # A source-normalized width maps to output pixels by this scale after crop/fit.
    scale_x = geometry.source_width * geometry.content_width / geometry.crop_width
    width = max(rect.width, min(1.0, desired_px / max(1.0, scale_x)))
    centre = rect.x + rect.width / 2
    x = rect.x if width <= rect.width else min(max(0.0, centre - width / 2), 1.0 - width)
    available = max(1.0, width * scale_x - 2 * _box_padding(style))
    wrapped = wrap_lines(_normalize_text(text), available, measure)
    # libass line metrics vary by face; reserve extra room for ascenders, descenders and stroke.
    height_px = len(wrapped) * style.font_size_px * 1.5 + 2 * max(_box_padding(style), style.outline_px + style.shadow_px)
    scale_y = geometry.source_height * geometry.content_height / geometry.crop_height
    height = min(1.0, max(rect.height, height_px / max(1.0, scale_y)))
    cy = rect.y + rect.height / 2
    y = rect.y if height <= rect.height else min(max(0.0, cy - height / 2), 1.0 - height)
    return rect.model_copy(update={"x": x, "y": y, "width": width, "height": height})


def drawn_line_rect(
    placement: NormalizedRect,
    text: str | None,
    style: SubtitleStyle,
    geometry: RenderGeometry,
    font_path: Path | None = None,
) -> NormalizedRect | None:
    """Source-space area the translated text takes when placed in ``placement``.

    ``place_subtitles`` centres the (wrapped) lines in the placement box, widened by
    ``expanded_subtitle_rect`` when the text is wider. This is that text block with its
    outline, or its background box, not the whole placement box.
    """
    if not text or not text.strip():
        return None
    box = expanded_subtitle_rect(placement, text, style, geometry, font_path)
    if source_rect_to_output(box, geometry) is None:
        return None
    measure = _measure_for(style, style.font_family, font_path)
    scale_x = max(1.0, geometry.source_width * geometry.content_width / geometry.crop_width)
    scale_y = max(1.0, geometry.source_height * geometry.content_height / geometry.crop_height)
    size = style.font_size_px
    pad = _box_padding(style)
    cue = _normalize_text(text)
    area = box.width * scale_x
    side = pad
    lines = wrap_lines(cue, max(1.0, area - 2 * side), measure)
    if style.background_rgba is not None and style.background_shape != "square":
        # As ``_rounded_events``: big corners push the text in from the box's sides.
        for _ in range(3):
            radius = corner_radius(
                style.background_shape, style.background_radius_px, math.inf, len(lines) * size + 2 * pad
            )
            wider = _side_padding(style, pad, radius)
            if wider == side:
                break
            side = wider
            lines = wrap_lines(cue, max(1.0, area - 2 * side), measure)
    if style.background_rgba is None:
        edge_x = edge_y = style.outline_px + style.shadow_px  # bare text: its outline and shadow
    else:
        edge_x, edge_y = side, pad
    # libass makes a font's ascent + descent the font size; without the font's metrics, allow
    # for Vietnamese marks above and descenders below.
    cell = size if _font_file_for(style, style.font_family, font_path) is not None else 1.3 * size
    longest = max((measure(line) for line in lines), default=0.0)
    width = min(box.width, 1.0, (longest + 2 * edge_x) / scale_x)
    height = min(1.0, (len(lines) * cell + 2 * edge_y) / scale_y)
    cx, cy = box.x + box.width / 2, box.y + box.height / 2
    x = min(max(0.0, cx - width / 2), 1.0 - width)
    y = min(max(0.0, cy - height / 2), 1.0 - height)
    return NormalizedRect(x=x, y=y, width=width, height=height)


# Without caption positions, a subtitle line's burned-in caption may outlast its timing.
LINE_TAIL_MS = 500


def drawn_lines(
    placement: NormalizedRect,
    segments: Sequence[SubtitleCue],
    style: SubtitleStyle,
    geometry: RenderGeometry,
    font_path: Path | None = None,
) -> DrawnLines:
    """Where each translated line is drawn in ``placement``, by time."""
    spans = []
    for s in segments:
        rect = drawn_line_rect(placement, s.translated_text, style, geometry, font_path)
        if rect is not None and s.end_ms > s.start_ms:
            spans.append((s.start_ms, s.end_ms, rect))
    return DrawnLines(spans)


def unplaced_covers(
    spec: RenderSpecValue,
    segments: Sequence[SubtitleCue],
    geometry: RenderGeometry,
    *,
    font_path: Path | None = None,
    duration_ms: int | None = None,
    aspect: float,
) -> list[CaptionCover]:
    """Under a line with a background, the covers of captions whose place in the subtitle box is
    unknown: each a piece of the box cut to the background of the line drawn over it then (or
    the nearest line's), so the box can hold it. Shared by the blur (``plan``) and the boxes.

    A keyframe without its own place covers its window; with no line in it, a caption-sized band
    in the middle of the box. A box without keyframes covers each line from one sample before
    to 0.5 s after it. Bare text, follow mode or no linked cover: none.
    """
    style = spec.subtitle_style
    mask = next((m for m in spec.masks if m.id == spec.subtitle_box_mask_id), None)
    if style.background_rgba is None or mask is None or not mask.enabled or followed_captions(spec):
        return []
    placement = spec.subtitle_box or mask.rect
    main = [s for s in segments if getattr(s, "region_id", None) is None]
    translated = [s for s in main if (s.translated_text or "").strip()]
    drawn = drawn_lines(placement, translated, style, geometry, font_path)

    def clamp(t: int) -> int:
        return min(t, duration_ms) if duration_ms else t

    covers: list[CaptionCover] = []
    if mask.keyframes:
        own = [has_own_rect(k, spec, mask) for k in mask.keyframes]
        band = median_caption(
            [cover_pad(k.rect, glyph_of(k), aspect) for k, o in zip(mask.keyframes, own, strict=True) if o]
        )
        windows = caption_windows(mask.keyframes, duration_ms)
        for k, is_own, (start, end) in zip(mask.keyframes, own, windows, strict=True):
            if not is_own and end > start:
                covers += clipped_pieces(
                    k.rect, start, end, drawn.spans_during(start, end), band(k.rect) if band else k.rect
                )
        return covers
    around: list[list[int]] = []
    for a, b, _ in drawn.spans:
        start, end = max(0, a - CAPTION_SAMPLE_STEP_MS), clamp(b + LINE_TAIL_MS)
        if around and start <= around[-1][1]:
            around[-1][1] = max(around[-1][1], end)
        elif end > start:
            around.append([start, end])
    for start, end in around:
        covers += clipped_pieces(mask.rect, start, end, drawn.spans_during(start, end), None)
    return covers


def _box_spans(
    segments: Sequence[SubtitleCue],
    captions: Sequence[CaptionCover],
    geometry: RenderGeometry,
    *,
    mirror: bool,
    optional: Sequence[CaptionCover] = (),
) -> tuple[list[list[BoxSpan]], list[tuple[int, int, PixelRect]]]:
    """For each line, the captions its background box has to hold, and when; and the captions no
    line's box holds (no line on screen around them), which get a box of their own. ``optional``
    covers are held by the lines on screen with them, but get no box of their own.

    The box changes only where a caption under it comes or goes. While a caption is on screen
    just before or after its line, the line's box is already or still there, so that the blur
    under it never shows on its own. No two boxes cover the same moment for that.
    """
    # libass counts centiseconds: spans that start and end on them neither overlap nor gap.
    def cs(ms: int) -> int:
        return 10 * _round_half_up(Fraction(ms, 10))

    def cs_down(ms: int) -> int:
        return 10 * (ms // 10)

    def cs_up(ms: int) -> int:
        return -10 * (-ms // 10)

    grow = math.ceil(max(1.0, geometry.content_width / geometry.crop_width)) + 1
    placed: list[tuple[int, int, PixelRect]] = []
    alone_ok: set[int] = set()
    for number, c in enumerate([*captions, *optional]):
        px = source_rect_to_output(c.rect, geometry, mirror=mirror)
        # The box is there from before the blur comes on until after it goes: libass counts
        # centiseconds, so its start is rounded down and its end up.
        if px is not None and cs_up(c.end_ms) > cs_down(c.start_ms):
            # The blur grows to even source pixels: hold those as well.
            make = PixelRect if number < len(captions) else _OtherCover
            held = make(px.x - grow, px.y - grow, px.w + 2 * grow, px.h + 2 * grow)
            placed.append((cs_down(c.start_ms), cs_up(c.end_ms), held))
            if number < len(captions):
                alone_ok.add(id(placed[-1]))
    if not placed:
        return [], []
    placed.sort(key=lambda p: p[:2])
    starts = [start for start, _, _ in placed]
    latest = list(accumulate((end for _, end, _ in placed), max))

    def under(start: int, end: int) -> list[tuple[int, int, PixelRect]]:
        found = placed[bisect_right(latest, start) : bisect_left(starts, end)]
        return [p for p in found if p[1] > start]

    def split(
        start: int, end: int, active: list[tuple[int, int, PixelRect]], *, beyond: bool = False
    ) -> list[BoxSpan]:
        cuts = sorted({start, end, *(t for a, b, _ in active for t in (a, b) if start < t < end)})
        out: list[BoxSpan] = []
        for a, b in pairwise(cuts):
            covers = tuple(r for x, y, r in active if x < b and y > a)
            if out and out[-1].covers == covers:
                out[-1] = replace(out[-1], end_ms=b)
            elif covers or not beyond:
                out.append(BoxSpan(a, b, covers, beyond))
        return out

    spans: list[list[BoxSpan]] = [[] for _ in segments]
    captions_of: dict[int, list[tuple[int, int, PixelRect]]] = {}
    # Stretches of time with a line on screen: (start, end, first line, last line).
    busy: list[tuple[int, int, int, int]] = []
    order = sorted(range(len(segments)), key=lambda i: (segments[i].start_ms, segments[i].end_ms))
    for i in order:
        if not (segments[i].translated_text or "").strip():
            continue
        start = cs(segments[i].start_ms)
        end = max(start + 10, cs(segments[i].end_ms))
        captions_of[i] = under(start, end)
        if captions_of[i]:
            spans[i] = split(start, end, captions_of[i])
        if busy and start < busy[-1][1]:
            since, until, first, last = busy[-1]
            busy[-1] = (since, max(until, end), first, i if end > until else last)
        else:
            busy.append((start, end, i, i))
    # The time between lines: the next line's box from when its caption comes on, before that
    # the previous line's while its caption stays.
    for prior, following in pairwise([None, *busy, None]):
        gap_start = prior[1] if prior else 0
        gap_end = following[0] if following else latest[-1]
        lead = gap_end
        if following and (coming := [p for p in captions_of[following[2]] if p[0] < gap_end]):
            lead = max(gap_start, min(p[0] for p in coming))
            if lead < gap_end:
                spans[following[2]][:0] = split(lead, gap_end, coming, beyond=True)
        if prior and (staying := [p for p in captions_of[prior[3]] if p[1] > gap_start]):
            tail = min(lead, max(p[1] for p in staying))
            if gap_start < tail:
                spans[prior[3]] += split(gap_start, tail, staying, beyond=True)
    kept = {id(p) for found in captions_of.values() for p in found}
    return spans, [p for p in placed if id(p) not in kept and id(p) in alone_ok]


def _other_covers(spec: RenderSpecValue, aspect: float) -> list[CaptionCover]:
    """The timed blurs of the other masks (neither the subtitle box's nor a region's), where and
    when the render blurs them (``plan``): a line's box over one of them holds it too, so no
    blurred caption sticks out of the box. A mask without keyframes is not a caption: none."""
    linked = {spec.subtitle_box_mask_id, *(r.mask_id for r in spec.subtitle_regions)}
    return [
        CaptionCover(cover_pad(k.rect, glyph_of(k), aspect), start, end)
        for m in spec.masks
        if m.enabled and m.id not in linked and str(m.mode) == "blur"
        for k, (start, end) in zip(m.keyframes, caption_windows(m.keyframes), strict=True)
        if end > start
    ]


def _region_spans(
    group: Sequence[SubtitleCue], region: SubtitleRegion, spec: RenderSpecValue, geometry: RenderGeometry
) -> list[list[BoxSpan]]:
    """As ``_box_spans`` for a secondary region: each line holds the caption it replaces."""
    mask = next((m for m in spec.masks if m.id == region.mask_id), None)
    style = region.style or spec.subtitle_style
    if mask is None or not mask.enabled or style.background_rgba is None or not geometry.source_width:
        return []
    aspect = geometry.source_height / geometry.source_width
    covers = [
        CaptionCover(
            cover_pad(*region_caption(region, mask, s.start_ms, s.end_ms), aspect), s.start_ms, s.end_ms
        )
        for s in group
        if s.end_ms > s.start_ms
    ]
    return _box_spans(
        group, covers, geometry, mirror=spec.transform.mirror, optional=_other_covers(spec, aspect)
    )[0]


def place_subtitles(
    segments: Sequence[SubtitleCue],
    spec: RenderSpecValue,
    geometry: RenderGeometry,
    *,
    font_path: Path | None = None,
    lined_regions: Collection[str] | None = None,
) -> str:
    """Canonical ASS placement shared by preview and render: every line in the subtitle box, or on
    the caption it replaces when the setup follows the captions. ``lined_regions``: the regions
    with lines of their own (by default, those of ``segments``); the main lines replace the
    captions of the other dialogue regions, so their boxes hold those too."""
    if lined_regions is None:
        lined_regions = lined_region_ids(segments)
    regions = {r.id: r for r in spec.subtitle_regions}
    regional = [s for s in segments if getattr(s, "region_id", None) is not None]
    if regional:
        main = [s for s in segments if getattr(s, "region_id", None) is None]
        # Without main lines too: the captions of dialogue regions without lines still get boxes.
        scripts = (
            [place_subtitles(main, spec, geometry, font_path=font_path, lined_regions=lined_regions)]
            if main or lineless_dialogue_masks(spec, lined_regions)
            else []
        )
        for number, (region_id, region) in enumerate(regions.items()):
            if not region.enabled:
                continue
            group = [s for s in regional if getattr(s, "region_id", None) == region_id]
            if not group:
                continue
            style = region.style or spec.subtitle_style
            lines = [
                source_rect_to_output(
                    expanded_subtitle_rect(region.rect, s.translated_text, style, geometry, font_path),
                    geometry,
                    mirror=spec.transform.mirror,
                )
                for s in group
            ]
            region_ass = serialize_ass(
                group,
                style,
                play_res=(geometry.output_width, geometry.output_height),
                subtitle_box_pixels=source_rect_to_output(
                    region.rect, geometry, mirror=spec.transform.mirror
                ),
                line_boxes=lines,
                font_path=font_path,
                box_spans=_region_spans(group, region, spec, geometry),
            )
            style_name = f"Region_{number}"
            scripts.append(
                region_ass.replace("Style: Default,", f"Style: {style_name},")
                .replace(",Default,,", f",{style_name},,")
                .replace("Style: Box,", f"Style: {style_name}_Box,")
                .replace(",Box,,", f",{style_name}_Box,,")
            )
        if scripts:
            marker = "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
            head = scripts[0].split("[Events]", 1)[0]
            for script in scripts[1:]:
                styles = script.split("[V4+ Styles]", 1)[1].split("[Events]", 1)[0]
                head += "\n".join(line for line in styles.splitlines() if line.startswith("Style:")) + "\n"
            head += "\n[Events]\n" + marker
            events = [part.split(marker, 1)[1] for part in scripts]
            return head + "".join(events)
        if regional:
            return serialize_ass([], spec.subtitle_style, play_res=(geometry.output_width, geometry.output_height))
    captions = followed_captions(spec)
    lookup = CaptionLookup(captions)
    found = [lookup.longest_overlap(s.start_ms, s.end_ms) for s in segments] if captions else []
    placement_boxes: list[NormalizedRect | None] = []
    for segment, index in zip(segments, found if captions else [None] * len(segments), strict=True):
        base = line_rect(captions[index].rect) if index is not None else spec.subtitle_box
        expanded = expanded_subtitle_rect(base, segment.translated_text, spec.subtitle_style, geometry, font_path) if base is not None else None
        if index is None and base is not None and all(
            abs(getattr(expanded, field) - getattr(base, field)) <= 1e-6
            for field in ("x", "y", "width", "height")
        ):
            placement_boxes.append(None)
        else:
            placement_boxes.append(expanded)
    box = (
        source_rect_to_output(spec.subtitle_box, geometry, mirror=spec.transform.mirror)
        if spec.subtitle_box
        else None
    )
    aspect = geometry.source_height / geometry.source_width if geometry.source_width else 1.0
    boxed = spec.subtitle_style.background_rgba is not None
    spans, alone = (
        _box_spans(
            segments,
            main_captions(spec, aspect=aspect)
            + unplaced_covers(spec, segments, geometry, font_path=font_path, aspect=aspect)
            + lineless_dialogue_captions(spec, lined_regions, aspect=aspect),
            geometry,
            mirror=spec.transform.mirror,
            optional=_other_covers(spec, aspect),
        )
        if boxed
        else ([], [])
    )
    return serialize_ass(
        segments,
        spec.subtitle_style,
        play_res=(geometry.output_width, geometry.output_height),
        subtitle_box_pixels=box,
        box_spans=spans,
        extra_boxes=alone,
        line_boxes=[
            source_rect_to_output(line, geometry, mirror=spec.transform.mirror) if line else None
            for line in placement_boxes
        ],
        font_path=font_path,
    )
