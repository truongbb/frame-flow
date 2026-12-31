"""A line's background box stays put while the line is on, and the line is in its middle.

Regression: rednote video 6b30e681…, where an OCR keyframe of half a second took in a carton label
above the caption: the region's box grew upwards for the whole line while the Vietnamese stayed on
the region's centre line, at the bottom of the box (and in the main box, a box that changed while
the line was on showed the text jump off its middle and back).
"""

import re
from dataclasses import dataclass

from frameflow.domain.enums import MaskMode
from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    SubtitleRegion,
    default_render_spec_value,
)
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.media.render.geometry import resolve_render_geometry
from frameflow.media.render.subtitles import place_subtitles

H = 1280


@dataclass(frozen=True)
class Cue:
    start_ms: int
    end_ms: int
    translated_text: str
    region_id: str | None = None


def _px(y0: float, y1: float) -> NormalizedRect:
    """A caption 500 px wide, from y0 to y1 (pixels of a 720 x 1280 frame)."""
    return NormalizedRect(x=110 / 720, y=y0 / H, width=500 / 720, height=(y1 - y0) / H)


def _style(spec):
    return spec.subtitle_style.model_copy(update={
        "font_size_px": 48, "background_rgba": "#FFFFFFFF", "background_shape": "rounded",
        "background_radius_px": 12, "outline_px": 0.0, "shadow_px": 0.0,
    })


def _events(ass: str):
    """(start, end, top, bottom) of each box, and (start, end, text y) of each line."""
    boxes, lines = [], []
    for line in ass.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line.split(",", 9)
        times, body = (fields[1], fields[2]), fields[9]
        if found := re.search(r"\\pos\((-?\d+),(-?\d+)\)\\p1[^}]*}(m .*)$", body):
            ys = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", found.group(3))][1::2]
            top = int(found.group(2))
            boxes.append((*times, top, top + max(ys)))
        elif found := re.search(r"\\an5\\pos\((-?\d+),(-?\d+)\)", body):
            lines.append((*times, int(found.group(2))))
    return boxes, lines


def _region_spec(keyframes):
    region_rect = NormalizedRect(x=0.147, y=890 / H, width=0.704, height=87 / H)
    mask = Mask(
        id=new_id(), rect=region_rect, mode=MaskMode.blur, blur_radius=20,
        keyframes=[MaskKeyframe(start_ms=a, end_ms=b, rect=r, glyph_height=g / H) for a, b, r, g in keyframes],
    )
    spec = default_render_spec_value()
    region = SubtitleRegion(id="track_3", kind="dialogue", rect=region_rect, mask_id=mask.id)
    return spec.model_copy(update={
        "subtitle_style": _style(spec), "masks": [mask], "subtitle_regions": [region],
    })


def test_a_region_line_is_centred_in_a_box_grown_by_a_taller_caption():
    """The example's numbers: one caption line at 910-954 px, a keyframe at its end also holding
    a label above (864-952 px). The box holds both, the whole line long, with the line in its
    middle (it was 23 px low)."""
    spec = _region_spec([
        (10_500, 12_000, _px(910, 954), 35),
        (12_000, 12_500, _px(864, 952), 30),
    ])
    geometry = resolve_render_geometry(720, H, spec.transform)
    ass = place_subtitles([Cue(10_500, 12_500, "Tớ cho cậu sữa nhé.", "track_3")], spec, geometry)
    boxes, lines = _events(ass)
    assert len(boxes) == 1 and len(lines) == 1  # one box: it does not change under the line
    (_, _, top, bottom), (_, _, y) = boxes[0], lines[0]
    assert abs((top + bottom) / 2 - y) <= 1
    # Still holds every caption it replaces, padded by a quarter glyph height.
    assert top <= 864 - 0.25 * 30 and bottom >= 954 + 0.25 * 35


def test_a_region_line_sits_on_its_caption_and_its_box_fits_the_line():
    """A one-line caption above the region's middle: the line is drawn on it, and the box is the
    larger of the line with its padding (48 + 2 x 10 px) and the caption's cover (48 + 2 x 9.5 px,
    and 2 px each side for the blur's even pixels), not both stacked (89 px before)."""
    spec = _region_spec([(15_000, 16_500, _px(890, 938), 38)])
    geometry = resolve_render_geometry(720, H, spec.transform)
    ass = place_subtitles([Cue(15_000, 16_500, "Sao mẹ cậu không đặt?", "track_3")], spec, geometry)
    (box,), (line,) = _events(ass)
    assert abs(line[2] - 914) <= 1  # the caption's middle (the region's is 933)
    assert 68 <= box[3] - box[2] <= 72
    assert abs((box[2] + box[3]) / 2 - line[2]) <= 1


def test_the_main_box_does_not_change_while_its_line_is_on():
    """Two captions under one line (the earlier one on before the line starts): one box for the
    line's time, holding both, with the line in its middle; and the line is shown from when its
    caption comes on (0.5 s early), not over a bare box."""
    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    first = NormalizedRect(x=0.3, y=0.80, width=0.4, height=0.03)
    second = NormalizedRect(x=0.3, y=0.835, width=0.4, height=0.03)
    mask = Mask(
        id=new_id(), rect=box, mode=MaskMode.blur, blur_radius=20,
        keyframes=[
            MaskKeyframe(start_ms=500, end_ms=1300, rect=first, glyph_height=0.025),
            MaskKeyframe(start_ms=1300, end_ms=2000, rect=second, glyph_height=0.025),
        ],
    )
    spec = default_render_spec_value()
    spec = spec.model_copy(update={
        "subtitle_style": _style(spec), "subtitle_box": box, "subtitle_box_mask_id": mask.id,
        "masks": [mask],
    })
    geometry = resolve_render_geometry(1000, 1000, spec.transform)
    ass = place_subtitles([Cue(1000, 2000, "Ừ")], spec, geometry)
    (box_event,), (line,) = _events(ass)
    assert box_event[:2] == line[:2] == ("0:00:00.50", "0:00:02.00")
    _, _, top, bottom = box_event
    assert abs((top + bottom) / 2 - line[2]) <= 1
    assert top <= 800 - 0.25 * 25 and bottom >= 865 + 0.25 * 25


def _tracked_blur_spec(blur_rect):
    """The main subtitle box (its caption under the line) and a tracked blur of another mask, at
    the subtitle's height, on ``blur_rect`` for the whole line."""
    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    caption = NormalizedRect(x=0.3, y=0.80, width=0.4, height=0.03)
    main = Mask(
        id=new_id(), rect=box, mode=MaskMode.blur, blur_radius=20,
        keyframes=[MaskKeyframe(start_ms=500, end_ms=2000, rect=caption, glyph_height=0.025)],
    )
    spec = default_render_spec_value()
    spec = spec.model_copy(update={
        "subtitle_style": _style(spec), "subtitle_box": box, "subtitle_box_mask_id": main.id,
        "masks": [main],
    })
    if blur_rect is None:
        return spec
    tracked = Mask(
        id=new_id(), rect=blur_rect, mode=MaskMode.blur, blur_radius=20,
        keyframes=[MaskKeyframe(start_ms=0, end_ms=2500, rect=blur_rect, glyph_height=None)],
    )
    return spec.model_copy(update={"masks": [main, tracked]})


def test_a_tracked_blur_beside_the_line_does_not_stretch_or_shift_its_box():
    """A face or plate blur at the subtitle's height but off to one side, not under the line's
    box: the box and the line are exactly what they are without it."""
    geometry = resolve_render_geometry(720, H, default_render_spec_value().transform)
    cues = [Cue(1000, 2000, "Ừ")]
    alone = place_subtitles(cues, _tracked_blur_spec(None), geometry)
    side = NormalizedRect(x=0.02, y=0.78, width=0.1, height=0.12)
    assert place_subtitles(cues, _tracked_blur_spec(side), geometry) == alone


def test_a_tracked_blur_under_the_line_box_is_still_held():
    geometry = resolve_render_geometry(720, H, default_render_spec_value().transform)
    cues = [Cue(1000, 2000, "Ừ")]
    alone = place_subtitles(cues, _tracked_blur_spec(None), geometry)
    under = NormalizedRect(x=0.40, y=0.78, width=0.4, height=0.12)  # tall: grows the box
    held = place_subtitles(cues, _tracked_blur_spec(under), geometry)
    assert held != alone
    boxes, _ = _events(held)
    assert min(top for *_t, top, _b in boxes) <= 0.78 * H


def _title_spec(blur_keyframes):
    """The example 'Phần 4' title: the subtitle box's own cover off, the wide one-line Chinese
    title hidden by a mask of its own (0-1.5 s, no measured glyph height)."""
    spec = default_render_spec_value()
    title = Mask(
        id=new_id(), rect=NormalizedRect(x=0.11, y=0.565, width=0.73, height=0.062),
        mode=MaskMode.blur, blur_radius=20,
        keyframes=[MaskKeyframe(start_ms=a, end_ms=b, rect=r, glyph_height=None) for a, b, r in blur_keyframes],
    )
    return spec.model_copy(update={
        "subtitle_style": _style(spec),
        "subtitle_box": NormalizedRect(x=0.05, y=0.56, width=0.9, height=0.08),
        "masks": [title],
    })


def test_a_box_holds_a_wider_caption_blurred_by_another_mask_with_the_lines_in_its_middle():
    """Vietnamese wrapped to two lines narrower than the Chinese: the box grows to the whole
    blur of the title's mask (as the render pads it), and the lines stay in its middle both ways;
    while that blur is still on after the line (to 2.0 s), so are the box and the line."""
    rect = NormalizedRect(x=0.11, y=0.565, width=0.73, height=0.062)
    spec = _title_spec([(0, 1500, rect)])
    geometry = resolve_render_geometry(720, H, spec.transform)
    ass = place_subtitles([Cue(20, 1340, "Những đứa trẻ ở lại quê nhà hồi nhỏ - Phần 4")], spec, geometry)
    boxes, (line,) = _events(ass)
    (box_event,) = boxes
    assert box_event[:2] == line[:2] == ("0:00:00.00", "0:00:02.00")
    _, _, top, bottom = box_event
    # The render blurs the mask padded by 0.3 / 0.25 of its height: 55-629 x 703-822 px.
    path = re.search(r"\\pos\((\d+),\d+\)\\p1[^}]*}(m .*)$", ass, re.MULTILINE)
    left = int(path.group(1))
    right = left + max(float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path.group(2))[0::2])
    assert left <= 55 and right >= 629 and top <= 703 and bottom >= 822
    assert abs((left + right) / 2 - int(re.search(r"\\an5\\pos\((\d+),", ass).group(1))) <= 1
    assert abs((top + bottom) / 2 - line[2]) <= 1


def test_a_line_is_held_at_most_a_second_and_a_mask_under_no_line_gets_no_box():
    rect = NormalizedRect(x=0.11, y=0.565, width=0.73, height=0.062)
    far = NormalizedRect(x=0.1, y=0.1, width=0.3, height=0.05)
    spec = _title_spec([(0, 4000, rect), (6000, 7000, far)])
    geometry = resolve_render_geometry(720, H, spec.transform)
    boxes, (line,) = _events(place_subtitles([Cue(1000, 2000, "Ừ")], spec, geometry))
    assert line[:2] == ("0:00:00.00", "0:00:03.00")  # a second after; before it, only 1 s to 0
    # The rest of that blur keeps a box (no text); the mask nowhere near a line gets none.
    assert sorted(b[:2] for b in boxes) == [("0:00:00.00", "0:00:03.00"), ("0:00:03.00", "0:00:04.50")]
