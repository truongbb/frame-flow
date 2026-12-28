"""B4 subtitle-box geometry and ASS parity goldens."""

import json
import random
import re
from itertools import pairwise
from types import SimpleNamespace

import pytest
from frameflow.domain.render import RenderSpecValue, SubtitleStyle, Transform
from frameflow.domain.types import NormalizedRect
from frameflow.media.render.geometry import (
    PixelRect,
    resolve_render_geometry,
    source_rect_to_output,
)
from frameflow.media.render.subtitles import place_subtitles
from frameflow.services.editor.preview import build_preview_ass


def box(x, y, w, h):
    return NormalizedRect(x=x, y=y, width=w, height=h)


@pytest.mark.parametrize(
    "src,transform,rect,expected",
    [
        ((1920, 1080), Transform(), box(0.1, 0.1, 0.8, 0.2), PixelRect(192, 108, 1536, 216)),
        ((1080, 1920), Transform(), box(0.1, 0.8, 0.8, 0.1), PixelRect(108, 1536, 864, 192)),
        (
            (1920, 1080),
            Transform(crop_preset="9:16"),
            box(0, 0.1, 0.5, 0.2),
            PixelRect(0, 108, 304, 216),
        ),
        (
            (1920, 1080),
            Transform(crop_preset="9:16", mirror=True),
            box(0, 0.1, 0.5, 0.2),
            PixelRect(304, 108, 304, 216),
        ),
        (
            (1920, 1080),
            Transform(target_width=1080, target_height=1920),
            box(0, 0, 1, 1),
            PixelRect(0, 657, 1080, 606),
        ),
    ],
)
def test_source_box_geometry_goldens(src, transform, rect, expected):
    geometry = resolve_render_geometry(*src, transform)
    assert source_rect_to_output(rect, geometry, mirror=transform.mirror) == expected


def test_box_partly_outside_crop_is_intersected_and_empty_is_discarded():
    geometry = resolve_render_geometry(1920, 1080, Transform(crop_preset="9:16"))
    assert source_rect_to_output(box(0, 0, 0.5, 1), geometry) == PixelRect(0, 0, 304, 1080)
    assert source_rect_to_output(box(0, 0, 0.1, 0.1), geometry) is None


def test_ass_box_long_vietnamese_two_line_and_background():
    cue = SimpleNamespace(
        start_ms=0, end_ms=2000, translated_text="Một dòng tiếng Việt rất dài\nDòng thứ hai"
    )
    spec = RenderSpecValue(
        subtitle_box=box(0.1, 0.1, 0.8, 0.2),
        subtitle_style=SubtitleStyle(background_rgba="#11223380"),
    )
    geometry = resolve_render_geometry(1920, 1080, spec.transform)
    ass = place_subtitles([cue], spec, geometry)
    fields = next(line for line in ass.splitlines() if line.startswith("Style: ")).split(",")
    # BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
    assert fields[15:23] == ["4", "3", "10", "2", "192", "192", "60", "1"]
    # Centred in the box, so the lines sit on the blur rather than at its bottom edge.
    assert r"{\an5\pos(960,216)}" in ass
    assert r"Dòng thứ hai" in ass and r"\N" in ass
    assert "&H7F332211" in ass


def test_multiple_regions_keep_own_styles_and_skip_disabled():
    from frameflow.domain.render import SubtitleRegion

    cues = [
        SimpleNamespace(start_ms=0, end_ms=1000, translated_text="Xin chào", region_id=None),
        SimpleNamespace(start_ms=0, end_ms=1000, translated_text="Nhãn", region_id="label"),
        SimpleNamespace(start_ms=0, end_ms=1000, translated_text="Ẩn", region_id="hidden"),
    ]
    spec = RenderSpecValue(
        subtitle_box=box(0.05, 0.7, 0.9, 0.1),
        subtitle_regions=[
            SubtitleRegion(id="label", kind="label", rect=box(0.1, 0.1, 0.3, 0.1),
                           style=SubtitleStyle(primary_color="#FF0000FF")),
            SubtitleRegion(id="hidden", kind="label", rect=box(0.5, 0.1, 0.3, 0.1), enabled=False),
        ],
    )
    ass = place_subtitles(cues, spec, resolve_render_geometry(1000, 1000, spec.transform))
    assert "Style: Region_0," in ass
    assert "&H000000FF" in ass
    assert "Xin chào" in ass and "Nhãn" in ass and "Ẩn" not in ass
    assert r"\pos(250,150)" in ass


def test_long_vietnamese_line_expands_ass_box_and_blur_rect():
    cue = SimpleNamespace(
        start_ms=0,
        end_ms=2000,
        translated_text="Mình ghé bên cạnh mua một phần bánh lương bì, rất ngon và đầy đặn",
    )
    region = box(0.35, 0.72, 0.3, 0.08)
    spec = RenderSpecValue(subtitle_box=region)
    geometry = resolve_render_geometry(1920, 1080, spec.transform)
    ass = place_subtitles([cue], spec, geometry)
    # A line box is supplied for this cue, so its placement width grows beyond
    # the narrow OCR rectangle and the translation remains inside the cover.
    pos = re.search(r"\\pos\((\d+),(\d+)\)", ass)
    assert pos and int(pos.group(1)) == 960
    assert "Mình ghé bên cạnh" in ass
    from frameflow.media.render.subtitles import expanded_subtitle_rect

    expanded = expanded_subtitle_rect(region, cue.translated_text, spec.subtitle_style, geometry)
    assert expanded.width > region.width
    assert expanded.height >= region.height


def test_preview_and_render_ass_are_byte_identical():
    cue = SimpleNamespace(
        id="draft:one",
        ordinal=0,
        start_ms=10,
        end_ms=2000,
        source_text="字幕",
        translated_text="Xin chào",
        voice_enabled=True,
    )
    spec = RenderSpecValue(subtitle_box=box(0.2, 0.05, 0.6, 0.15), transform=Transform(mirror=True))
    geometry = resolve_render_geometry(1920, 1080, spec.transform)
    rendered = place_subtitles([cue], spec, geometry)
    preview = build_preview_ass(
        [cue],
        spec.subtitle_style,
        geometry,
        subtitle_box=spec.subtitle_box,
        mirror=spec.transform.mirror,
    )
    assert preview == rendered


def test_old_render_spec_json_gets_new_defaults():
    raw = {
        "subtitle_style": {},
        "masks": [],
        "watermarks": [],
        "transform": {},
        "audio": {},
        "output": {},
    }
    parsed = RenderSpecValue.model_validate(json.loads(json.dumps(raw)))
    assert parsed.subtitle_box is None and parsed.subtitle_box_mask_id is None
    assert parsed.subtitle_style.background_rgba is None


def test_lines_stay_in_the_subtitle_box_whatever_the_caption_keyframes():
    """One region per video: caption keyframes time the blur, they never move the lines."""
    from frameflow.domain.render import Mask, MaskKeyframe
    from frameflow.domain.types import new_id

    region = box(0.05, 0.66, 0.9, 0.1)
    mask = Mask(
        id=new_id(),
        rect=region,
        mode="blur",
        blur_radius=24,
        keyframes=[MaskKeyframe(start_ms=0, end_ms=1000, rect=box(0.4, 0.2, 0.2, 0.04))],
    )
    spec = RenderSpecValue(subtitle_box=region, subtitle_box_mask_id=mask.id, masks=[mask])
    geometry = resolve_render_geometry(1000, 1000, spec.transform)
    ass = place_subtitles(
        [SimpleNamespace(start_ms=0, end_ms=900, translated_text="Một")], spec, geometry
    )
    assert r"{\an5\pos(500,710)}Một" in ass


def test_lines_follow_the_captions_when_asked():
    from frameflow.domain.render import Mask, MaskKeyframe
    from frameflow.domain.types import new_id

    region = box(0.05, 0.66, 0.9, 0.1)
    mask = Mask(
        id=new_id(),
        rect=region,
        mode="blur",
        blur_radius=24,
        captions=[
            MaskKeyframe(start_ms=0, end_ms=1000, rect=box(0.4, 0.2, 0.2, 0.04)),
            MaskKeyframe(start_ms=1000, end_ms=3000, rect=box(0.1, 0.8, 0.2, 0.04)),
        ],
    )
    spec = RenderSpecValue(
        subtitle_box=region, subtitle_box_mask_id=mask.id, masks=[mask], subtitle_cover="follow"
    )
    cues = [
        SimpleNamespace(start_ms=start, end_ms=end, translated_text=text)
        for start, end, text in ((0, 900, "Một"), (800, 2500, "Hai"), (5000, 6000, "Ba"))
    ]
    ass = place_subtitles(cues, spec, resolve_render_geometry(1000, 1000, spec.transform))
    events = [line for line in ass.splitlines() if line.startswith("Dialogue")]
    assert events[0].endswith(r",49,50,0,,{\an5\pos(499,220)}Một")  # wider than the Chinese
    assert events[1].endswith(r",1,600,0,,{\an5\pos(200,820)}Hai")  # the caption it overlaps most
    assert events[2].endswith(r",0,0,0,,{\an5\pos(500,710)}Ba")  # no caption then: in the box

    # Captions at the very edge: two lines still fit inside the frame.
    edge = [
        MaskKeyframe(start_ms=0, end_ms=900, rect=box(0.4, 0.0, 0.2, 0.02)),
        MaskKeyframe(start_ms=1000, end_ms=2000, rect=box(0.4, 0.98, 0.2, 0.02)),
    ]
    spec = spec.model_copy(update={"masks": [mask.model_copy(update={"captions": edge})]})
    cues = [
        SimpleNamespace(start_ms=start, end_ms=start + 800, translated_text="Một\nHai")
        for start in (0, 1000)
    ]
    ass = place_subtitles(cues, spec, resolve_render_geometry(1000, 1000, spec.transform))
    top, bottom = (int(y) for y in re.findall(r"\\pos\(\d+,(\d+)\)", ass))
    size = spec.subtitle_style.font_size_px
    assert size <= top < 3 * size and size <= 1000 - bottom < 3 * size


def test_caption_lookup_matches_a_full_scan():
    from frameflow.domain.render import CaptionLookup, MaskKeyframe

    rng = random.Random(7)
    spans = [(s, s + rng.choice((200, 900, 6000))) for s in rng.sample(range(60_000), 80)]
    captions = [MaskKeyframe(start_ms=a, end_ms=b, rect=box(0.1, 0.1, 0.2, 0.1)) for a, b in spans]
    lookup = CaptionLookup(captions)
    for _ in range(300):
        start = rng.randrange(66_000)
        end = start + rng.randrange(1, 4000)
        longest = max(min(b, end) - max(a, start) for a, b in spans)
        found = lookup.longest_overlap(start, end)
        if longest <= 0:
            assert found is None
        else:
            assert found is not None
            a, b = spans[found]
            assert min(b, end) - max(a, start) == longest


def _background_ass(text="Bữa cơm quê", **style):
    cue = SimpleNamespace(start_ms=0, end_ms=2000, translated_text=text)
    spec = RenderSpecValue(subtitle_style=SubtitleStyle(**style))
    return place_subtitles([cue], spec, resolve_render_geometry(1920, 1080, spec.transform))


def test_solid_background_uses_its_own_colour_and_keeps_the_outline():
    ass = _background_ass(background_rgba="#11223380", outline_color="#FF0000FF")
    fields = next(x for x in ass.splitlines() if x.startswith("Style: ")).split(",")
    # OutlineColour stays the outline; BackColour is the box (BorderStyle 4).
    assert fields[5] == "&H000000FF" and fields[6] == "&H7F332211" and fields[15] == "4"
    assert ass.count("Dialogue:") == 1


@pytest.mark.parametrize("direction", ["horizontal", "vertical"])
def test_gradient_background_covers_the_frame_from_one_colour_to_the_other(direction):
    ass = _background_ass(
        background_rgba="#FF0000FF",
        background_end_rgba="#0000FF00",
        background_direction=direction,
    )
    rows = [x for x in ass.splitlines() if x.startswith("Dialogue:")]
    boxes, words = rows[:-1], rows[-1]
    assert ",Default," in words and all(",Box," in x for x in boxes)
    clips = [[int(n) for n in re.search(r"clip\(([^)]*)\)", x)[1].split(",")] for x in boxes]
    lo, hi, limit = (0, 2, 1920) if direction == "horizontal" else (1, 3, 1080)
    assert clips[0][lo] == 0 and clips[-1][hi] == limit
    assert all(a[hi] == b[lo] for a, b in pairwise(clips))
    assert r"\3c&H0000FF&\3a&H00&" in boxes[0] and r"\3c&HFF0000&\3a&HFF&" in boxes[-1]
    # Events of one layer push each other apart, so every strip has its own.
    layers = [int(x.split(",")[0].removeprefix("Dialogue: ")) for x in rows]
    assert layers == sorted(set(layers))


def test_an_end_colour_without_a_background_draws_nothing():
    assert _background_ass(background_end_rgba="#0000FFFF") == _background_ass()


@pytest.mark.parametrize(("alignment", "side"), [(1, "left"), (2, "centre"), (3, "right")])
def test_horizontal_gradient_follows_the_text_alignment(alignment, side):
    ass = _background_ass(
        background_rgba="#FF0000FF", background_end_rgba="#0000FFFF", alignment=alignment
    )
    clips = [[int(n) for n in m.split(",")] for m in re.findall(r"clip\(([^)]*)\)", ass)]
    low, high = clips[0][2], clips[-1][0]  # the inner edges of the two outer strips
    assert {"left": high < 960, "centre": low < 960 < high, "right": low > 960}[side]
