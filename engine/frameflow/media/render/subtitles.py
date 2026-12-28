"""Subtitle serialization: source-time ASS (burned in, shared with JASSUB) and
output-time SRT/VTT exports.

ASS events stay in source time because the subtitles filter runs before the
global speed step; only the exported SRT/VTT divide times by the speed.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Protocol

from frameflow.domain.render import (
    CaptionLookup,
    RenderSpecValue,
    SubtitleStyle,
    followed_captions,
)
from frameflow.domain.types import NormalizedRect
from frameflow.media.render import fonts as bundled_fonts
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


def _measure_for(style: SubtitleStyle, family: str, font_path: Path | None) -> Measure:
    """Line widths from the font file libass draws with (the custom font's, else the bundled
    face of the style's weight), or an estimate when none can be read."""
    path = font_path
    if path is None and style.font_artifact_id is None:
        try:
            path = bundled_fonts.bundled_font_path(family, style.font_weight)
        except KeyError:
            path = None
    return font_measure(path, style.font_size_px) or estimate_measure(style.font_size_px)


def _side_padding(style: SubtitleStyle, pad: int, radius: float) -> int:
    """Horizontal padding of a rounded box: ``pad``, or more where the corner arc would cross the
    first line's ink (which starts a little inside the line box, ``pad`` + 15% of the font size
    from the top)."""
    inset = pad + 0.15 * style.font_size_px
    rest = max(0.0, radius - inset)
    clear = radius - math.sqrt(max(0.0, radius * radius - rest * rest))
    return max(pad, math.ceil(clear))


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
) -> list[str]:
    """A cue with a rounded or pill background: the box as a vector drawing under the text.

    The lines are wrapped here to the width left inside ``area`` (and libass's own wrapping is
    switched off with ``\\q2``), so the box is the measured block of lines plus the padding.
    ``box`` centres the block in a region (``clamp``: keeping it inside the frame), otherwise
    the style's alignment and margins place it, with an explicit position so the box knows
    where the text is.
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
    box_w, box_h = round(box_w), round(box_h)
    shape = rounded_rect_path(
        box_w, box_h, corner_radius(style.background_shape, style.background_radius_px, box_w, box_h)
    )
    place = f"\\an7\\pos({left},{top})\\p1\\bord0\\shad0"
    events: list[str] = []
    if style.background_end_rgba is None:
        colour = ass_color(style.background_rgba)
        events.append(
            f"Dialogue: 0,{seg_times},Default,,0,0,0,,"
            f"{{{place}\\1c&H{colour[4:]}&\\1a&H{colour[2:4]}&}}{shape}"
        )
        layer = 1
    else:
        vertical = style.background_direction == "vertical"
        events += _strip_events(
            style,
            low=top if vertical else left,
            high=top + box_h if vertical else left + box_w,
            vertical=vertical,
            play_res=play_res,
            dialogue=lambda i, clip, bgr, transparency: (
                f"Dialogue: {i},{seg_times},Default,,0,0,0,,"
                f"{{{place}\\clip({clip})\\1c&H{bgr}&\\1a&H{transparency}&}}{shape}"
            ),
        )
        layer = GRADIENT_STRIPS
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
) -> str:
    """ASS script with source-time events; ``font_family`` None -> ``style.font_family``.

    ``line_boxes`` (one per segment) places single lines in a box of their own. ``font_path``
    is the uploaded font file the style uses, if any: rounded boxes are sized by measuring it.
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
    rounded = style.background_rgba is not None and style.background_shape != "square"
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
    own = {id(seg): line for seg, line in zip(segments, line_boxes, strict=False) if line}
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


def _line_rect(rect: NormalizedRect) -> NormalizedRect:
    """Room for a line centred on the caption it replaces."""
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


def place_subtitles(
    segments: Sequence[SubtitleCue],
    spec: RenderSpecValue,
    geometry: RenderGeometry,
    *,
    font_path: Path | None = None,
) -> str:
    """Canonical ASS placement shared by preview and render: every line in the subtitle box, or on
    the caption it replaces when the setup follows the captions."""
    regions = {r.id: r for r in spec.subtitle_regions}
    regional = [s for s in segments if getattr(s, "region_id", None) is not None]
    if regional:
        main = [s for s in segments if getattr(s, "region_id", None) is None]
        scripts = [place_subtitles(main, spec, geometry, font_path=font_path)] if main else []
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
        base = _line_rect(captions[index].rect) if index is not None else spec.subtitle_box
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
    return serialize_ass(
        segments,
        spec.subtitle_style,
        play_res=(geometry.output_width, geometry.output_height),
        subtitle_box_pixels=box,
        line_boxes=[
            source_rect_to_output(line, geometry, mirror=spec.transform.mirror) if line else None
            for line in placement_boxes
        ],
        font_path=font_path,
    )
