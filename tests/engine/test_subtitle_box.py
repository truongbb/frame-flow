"""B4 subtitle-box geometry and ASS parity goldens."""

import json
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
    assert fields[15:23] == ["3", "3", "0", "2", "192", "192", "60", "1"]
    # Centred in the box, so the lines sit on the blur rather than at its bottom edge.
    assert r"{\an5\pos(960,216)}" in ass
    assert r"Dòng thứ hai" in ass and r"\N" in ass
    assert "&H7F332211" in ass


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
