"""Subtitle serialization: source-time ASS (burned in, shared with JASSUB) and
output-time SRT/VTT exports.

ASS events stay in source time because the subtitles filter runs before the
global speed step; only the exported SRT/VTT divide times by the speed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from fractions import Fraction
from typing import Protocol

from frameflow.domain.render import RenderSpecValue, SubtitleStyle
from frameflow.domain.types import NormalizedRect
from frameflow.media.render.fonts import DEFAULT_FONT_FAMILY
from frameflow.media.render.geometry import PixelRect, RenderGeometry, source_rect_to_output

WORD_JOINER = "⁠"
_HEX_COLOR = re.compile(r"^#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?$")
_NEWLINES = re.compile(r"\r\n|\r|\n")
_BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")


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


def serialize_ass(
    segments: Sequence[SubtitleCue],
    style: SubtitleStyle,
    *,
    play_res: tuple[int, int],
    font_family: str | None = None,
    subtitle_box: NormalizedRect | None = None,
    mirror: bool = False,
    subtitle_box_pixels: PixelRect | None = None,
) -> str:
    """ASS script with source-time events; ``font_family`` None -> ``style.font_family``."""
    width, height = play_res
    font = _ass_field(font_family or style.font_family or "") or DEFAULT_FONT_FAMILY
    primary = ass_color(style.primary_color)
    outline = ass_color(style.outline_color)
    back = ass_color(style.background_rgba) if style.background_rgba else outline
    border_style = 3 if style.background_rgba else 1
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
            f"Style: Default,{font},{fontsize},{primary},{primary},{outline},{back},"
            f"0,0,0,0,100,100,0,0,{border_style},{_num(style.outline_px)},{_num(style.shadow_px)},"
            f"{alignment},{ml},{mr},{mv},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for seg, text in _cues(segments):
        start, start_cs = _ass_time(seg.start_ms)
        end, _ = _ass_time(seg.end_ms, minimum_cs=start_cs + 1)
        body = _escape_ass_text(text)
        if box:
            # Centre the lines in the box: it is also the blurred region they replace.
            body = f"{{\\an5\\pos({box.x + box.w // 2},{box.y + box.h // 2})}}" + body
        lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{body}")
    return "\n".join(lines) + "\n"


def _output_span(seg: SubtitleCue, speed: float) -> tuple[int, int]:
    start = to_output_ms(seg.start_ms, speed)
    return start, max(start + 1, to_output_ms(seg.end_ms, speed))


def _clock(ms: int, sep: str) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{milli:03d}"


def serialize_srt(segments: Sequence[SubtitleCue], *, speed: float) -> str:
    """SubRip cues in output time (source time / speed), numbered from 1."""
    blocks = []
    for index, (seg, text) in enumerate(_cues(segments), start=1):
        start, end = _output_span(seg, speed)
        blocks.append(
            f"{index}\n{_clock(start, ',')} --> {_clock(end, ',')}\n{_normalize_text(text)}\n"
        )
    return "\n".join(blocks)


def _escape_vtt(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def serialize_vtt(segments: Sequence[SubtitleCue], *, speed: float) -> str:
    """WebVTT cues in output time; markup characters (and so ``-->``) are escaped."""
    blocks = ["WEBVTT\n"]
    for seg, text in _cues(segments):
        start, end = _output_span(seg, speed)
        blocks.append(
            f"{_clock(start, '.')} --> {_clock(end, '.')}\n{_escape_vtt(_normalize_text(text))}\n"
        )
    return "\n".join(blocks)


def place_subtitles(
    segments: Sequence[SubtitleCue], spec: RenderSpecValue, geometry: RenderGeometry
) -> str:
    """Canonical ASS placement shared by preview and render: every line in the subtitle box."""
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
    )
