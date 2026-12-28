"""Subtitle weight and rounded/pill background boxes: model bounds, ASS output, text layout."""

from __future__ import annotations

import re

import pytest
from frameflow.domain.render import SnapshotSegment, SubtitleStyle
from frameflow.media.render import bundled_font_path, serialize_ass
from frameflow.media.render.geometry import PixelRect
from frameflow.media.render.subtitles import GRADIENT_STRIPS
from frameflow.media.render.text_layout import (
    corner_radius,
    estimate_measure,
    font_measure,
    rounded_rect_path,
    wrap_lines,
)
from pydantic import ValidationError

PLAY = (720, 1280)
WHITE = "#FFFFFFFF"


def seg(text, i=1, start=0, end=1000):
    return SnapshotSegment(
        id=f"00000000-0000-4000-8000-00000000000{i}",
        ordinal=i,
        start_ms=start,
        end_ms=end,
        source_text="中",
        translated_text=text,
        voice_enabled=True,
        content_hash="0" * 64,
    )


def style(**kw):
    return SubtitleStyle(**{"font_size_px": 50, "outline_px": 0.0, **kw})


def events(ass):
    return [line for line in ass.splitlines() if line.startswith("Dialogue:")]


def style_line(ass, name="Default"):
    return next(line for line in ass.splitlines() if line.startswith(f"Style: {name},"))


def drawing(event):
    """(left, top, width, height, radius) of a rounded-box event."""
    pos = re.search(r"\\pos\((-?\d+),(-?\d+)\)", event)
    path = event.split("}", 1)[1]
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path)]
    r, width_less_r = nums[0], nums[2]
    height_less_r = nums[11]
    return int(pos[1]), int(pos[2]), width_less_r + r, height_less_r + r, r


# --- model --------------------------------------------------------------------------------


def test_new_fields_default_to_no_visual_change():
    s = SubtitleStyle()
    assert (s.font_weight, s.background_shape, s.background_radius_px) == (400, "square", 12)
    # a stored spec from before these fields still loads
    old = SubtitleStyle.model_validate({"font_size_px": 40})
    assert old.font_weight == 400 and old.background_shape == "square"


@pytest.mark.parametrize("weight", [100, 400, 700, 900])
def test_weight_accepts_steps_of_hundred(weight):
    assert SubtitleStyle(font_weight=weight).font_weight == weight


@pytest.mark.parametrize("weight", [0, 50, 450, 1000, -100])
def test_weight_rejects_out_of_range_or_odd_steps(weight):
    with pytest.raises(ValidationError):
        SubtitleStyle(font_weight=weight)


@pytest.mark.parametrize("radius", [0, 12, 200])
def test_radius_accepts_zero_to_200(radius):
    assert SubtitleStyle(background_radius_px=radius).background_radius_px == radius


@pytest.mark.parametrize("radius", [-1, 201])
def test_radius_rejects_out_of_range(radius):
    with pytest.raises(ValidationError):
        SubtitleStyle(background_radius_px=radius)


def test_shape_is_one_of_three():
    for shape in ("square", "rounded", "pill"):
        assert SubtitleStyle(background_shape=shape).background_shape == shape
    with pytest.raises(ValidationError):
        SubtitleStyle(background_shape="oval")


# --- weight in the ASS style ---------------------------------------------------------------


def test_default_weight_keeps_the_style_line_as_before():
    ass = serialize_ass([seg("a")], SubtitleStyle(), play_res=(320, 240))
    assert style_line(ass).startswith("Style: Default,Noto Sans,48,&H00FFFFFF,&H00FFFFFF,&H00000000,")
    assert ",0,0,0,0,100,100,0,0,1,3,0,2,40,40,60,1" in style_line(ass)


@pytest.mark.parametrize(
    ("weight", "name"),
    [
        (100, "Noto Sans Thin"),
        (200, "Noto Sans ExtraLight"),
        (300, "Noto Sans Light"),
        (400, "Noto Sans"),
        (500, "Noto Sans Medium"),
        (600, "Noto Sans SemiBold"),
        (700, "Noto Sans Bold"),
        (800, "Noto Sans ExtraBold"),
        (900, "Noto Sans Black"),
    ],
)
def test_bundled_weight_picks_the_face_by_its_full_name(weight, name):
    """libass takes no numeric weight in ``Bold``, so each face is addressed by its own name."""
    line = style_line(serialize_ass([seg("a")], style(font_weight=weight), play_res=PLAY))
    fields = line.removeprefix("Style: ").split(",")
    assert fields[1] == name and fields[7] == "0"


def test_custom_font_weight_is_a_bold_flag_only_from_600():
    custom = "11111111-1111-4111-8111-111111111111"
    fam = "Be Vietnam Pro"
    for weight, bold in [(300, "0"), (400, "0"), (500, "0"), (600, "-1"), (900, "-1")]:
        s = style(font_weight=weight, font_artifact_id=custom, font_family=fam)
        fields = style_line(serialize_ass([seg("a")], s, play_res=PLAY)).split(",")
        assert fields[1] == fam and fields[7] == bold, weight


def test_gradient_box_style_uses_the_same_face_so_the_strips_match_the_text():
    s = style(background_rgba="#FF0000FF", background_end_rgba="#0000FFFF", font_weight=700)
    ass = serialize_ass([seg("a")], s, play_res=PLAY)
    assert style_line(ass, "Box").split(",")[1] == "Noto Sans Bold"


# --- square boxes stay byte-for-byte --------------------------------------------------------


def test_square_solid_box_output_is_unchanged():
    s = style(background_rgba="#112233CC", outline_px=2.0)
    ass = serialize_ass([seg("Xin chào")], s, play_res=PLAY)
    assert style_line(ass) == (
        "Style: Default,Noto Sans,50,&H00FFFFFF,&H00FFFFFF,&H00000000,&H33332211,"
        "0,0,0,0,100,100,0,0,4,2,10,2,40,40,60,1"
    )
    assert events(ass) == ["Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Xin chào"]


def test_radius_without_rounded_shape_changes_nothing():
    base = serialize_ass([seg("a b")], style(background_rgba=WHITE), play_res=PLAY)
    same = serialize_ass(
        [seg("a b")], style(background_rgba=WHITE, background_radius_px=80), play_res=PLAY
    )
    assert base == same


def test_shape_without_a_background_changes_nothing():
    base = serialize_ass([seg("a b")], style(), play_res=PLAY)
    assert base == serialize_ass([seg("a b")], style(background_shape="pill"), play_res=PLAY)


# --- rounded and pill boxes -----------------------------------------------------------------


def measured(text, weight=400, size=50):
    measure = font_measure(bundled_font_path("Noto Sans", weight), size)
    assert measure is not None
    return measure(text)


def test_rounded_box_is_a_drawing_below_the_text_sized_from_the_measured_line():
    s = style(background_rgba=WHITE, background_shape="rounded", background_radius_px=20)
    ass = serialize_ass([seg("Xin chào Việt Nam")], s, play_res=PLAY)
    assert style_line(ass).split(",")[15] == "1"  # BorderStyle: libass draws no box itself
    box, text = events(ass)
    assert box.startswith("Dialogue: 0,") and text.startswith("Dialogue: 1,")
    assert "\\p1" in box and "\\bord0\\shad0" in box and "\\1c&HFFFFFF&\\1a&H00&" in box
    pad = 10  # max(outline 0, round(50 * 0.2))
    left, top, width, height, radius = drawing(box)
    assert radius == 20
    assert width == pytest.approx(measured("Xin chào Việt Nam") + 2 * pad, abs=1)
    assert height == 50 + 2 * pad
    # bottom-centre alignment, margin 60: the text block sits on y = 1280 - 60
    assert "{\\q2\\an2\\pos(360,1220)}Xin chào Việt Nam" in text
    assert top + height == 1220 + pad
    assert left + width / 2 == pytest.approx(360, abs=1)


def test_weight_changes_the_box_width():
    def width(weight):
        s = style(
            background_rgba=WHITE, background_shape="rounded", font_weight=weight
        )
        return drawing(events(serialize_ass([seg("Xin chào Việt Nam")], s, play_res=PLAY))[0])[2]

    assert width(900) > width(400) > width(100)


def test_pill_radius_is_half_the_box_height():
    s = style(background_rgba=WHITE, background_shape="pill", background_radius_px=3)
    box = events(serialize_ass([seg("Xin chào")], s, play_res=PLAY))[0]
    _, _, _, height, radius = drawing(box)
    assert radius == height / 2


def test_rounded_radius_never_exceeds_half_the_shorter_side():
    s = style(background_rgba=WHITE, background_shape="rounded", background_radius_px=200)
    _, _, _, height, radius = drawing(
        events(serialize_ass([seg("Xin chào")], s, play_res=PLAY))[0]
    )
    assert radius == height / 2


def test_tall_pill_widens_its_sides_so_the_text_clears_the_curve():
    text = "Hôm nay chúng ta\ncùng làm bánh mì"
    pill = style(background_rgba=WHITE, background_shape="pill")
    plain = style(background_rgba=WHITE, background_shape="rounded", background_radius_px=4)
    wide = drawing(events(serialize_ass([seg(text)], pill, play_res=PLAY))[0])[2]
    narrow = drawing(events(serialize_ass([seg(text)], plain, play_res=PLAY))[0])[2]
    assert wide > narrow + 10
    # a one-line pill needs no more than the usual padding
    one = style(background_rgba=WHITE, background_shape="pill")
    w1 = drawing(events(serialize_ass([seg("Xin chào")], one, play_res=PLAY))[0])[2]
    assert w1 == pytest.approx(measured("Xin chào") + 20, abs=1)


def test_rounded_radius_zero_draws_a_plain_rectangle():
    s = style(background_rgba=WHITE, background_shape="rounded", background_radius_px=0)
    box = events(serialize_ass([seg("Xin chào")], s, play_res=PLAY))[0]
    assert "}m 0 0 l " in box and " b " not in box


def test_box_colour_and_alpha_come_from_the_background():
    s = style(background_rgba="#11223380", background_shape="rounded")
    box = events(serialize_ass([seg("a")], s, play_res=PLAY))[0]
    assert "\\1c&H332211&\\1a&H7F&" in box


def test_text_event_keeps_outline_and_drops_the_square_box_padding_shadow():
    s = style(background_rgba=WHITE, background_shape="rounded", outline_px=3.0, shadow_px=4.0)
    fields = style_line(serialize_ass([seg("a")], s, play_res=PLAY)).split(",")
    assert fields[15] == "1" and fields[16] == "3" and fields[17] == "0"


def test_long_cue_is_wrapped_by_us_with_explicit_breaks_inside_the_margins():
    text = "Hôm nay chúng ta sẽ cùng nhau tìm hiểu về cách làm bánh mì Việt Nam rất ngon"
    s = style(background_rgba=WHITE, background_shape="rounded")
    box, line = events(serialize_ass([seg(text)], s, play_res=PLAY))
    body = line.split("}", 1)[1]
    rows = body.split("\\N")
    assert len(rows) >= 2 and " ".join(rows) == text
    room = 720 - 40 - 40 - 2 * 10
    assert all(measured(row) <= room for row in rows)
    _, _, width, height, _ = drawing(box)
    assert width == pytest.approx(max(measured(row) for row in rows) + 20, abs=1)
    assert height == len(rows) * 50 + 20
    assert "\\q2" in line  # libass does not wrap again


def test_hostile_text_stays_escaped_in_rounded_cues():
    s = style(background_rgba=WHITE, background_shape="rounded")
    line = events(serialize_ass([seg("a{\\b1}b\\Nc")], s, play_res=PLAY))[1]
    assert "{\\b1}" not in line.split("}", 1)[1] and "｛" in line


@pytest.mark.parametrize(
    ("alignment", "pos", "an"),
    [
        (1, (40, 1220), 1),
        (3, (680, 1220), 3),
        (5, (360, 640), 5),
        (7, (40, 60), 7),
        (9, (680, 60), 9),
    ],
)
def test_alignment_places_text_and_box_together(alignment, pos, an):
    s = style(background_rgba=WHITE, background_shape="rounded", alignment=alignment)
    box, text = events(serialize_ass([seg("Xin chào")], s, play_res=PLAY))
    assert f"\\an{an}\\pos({pos[0]},{pos[1]})" in text
    left, top, width, height, _ = drawing(box)
    pad = 10
    column, row = (alignment - 1) % 3, (alignment - 1) // 3
    assert left == pytest.approx((pos[0] - pad, pos[0] - width / 2, pos[0] + pad - width)[column], abs=1)
    assert top == pytest.approx((pos[1] + pad - height, pos[1] - height / 2, pos[1] - pad)[row], abs=1)


def test_subtitle_box_centres_the_block_in_the_region():
    s = style(background_rgba=WHITE, background_shape="rounded")
    box, text = events(
        serialize_ass(
            [seg("Xin chào")], s, play_res=PLAY, subtitle_box_pixels=PixelRect(100, 500, 400, 200)
        )
    )
    assert "\\an5\\pos(300,600)" in text
    left, top, width, height, _ = drawing(box)
    assert left + width / 2 == pytest.approx(300, abs=1) and top + height / 2 == pytest.approx(600, abs=1)
    # the cue wraps inside the region's 400px, not the frame's
    long = serialize_ass(
        [seg("Hôm nay chúng ta sẽ cùng nhau tìm hiểu")],
        s,
        play_res=PLAY,
        subtitle_box_pixels=PixelRect(100, 500, 400, 200),
    )
    _, _, width, _, _ = drawing(events(long)[0])
    assert width <= 400


def test_line_box_is_kept_inside_the_frame():
    s = style(background_rgba=WHITE, background_shape="pill")
    box, text = events(
        serialize_ass(
            [seg("Xin chào")], s, play_res=PLAY, line_boxes=[PixelRect(100, 1270, 400, 20)]
        )
    )
    _, top, _, height, _ = drawing(box)
    assert top >= 0 and top + height <= 1280
    assert "\\an5" in text


def test_each_cue_gets_its_own_box_and_text():
    s = style(background_rgba=WHITE, background_shape="rounded")
    ass = serialize_ass([seg("một", 1, 0, 1000), seg("hai", 2, 2000, 3000)], s, play_res=PLAY)
    layers = [e.split(",")[0] for e in events(ass)]
    assert layers == ["Dialogue: 0", "Dialogue: 1", "Dialogue: 0", "Dialogue: 1"]


def test_blank_cues_draw_no_box():
    s = style(background_rgba=WHITE, background_shape="rounded")
    assert events(serialize_ass([seg("  ")], s, play_res=PLAY)) == []


def test_unreadable_font_falls_back_to_an_estimate(tmp_path):
    bogus = tmp_path / "x.ttf"
    bogus.write_bytes(b"not a font")
    s = style(background_rgba=WHITE, background_shape="rounded", font_artifact_id="1" * 8 + "-1111-4111-8111-" + "1" * 12)
    ass = serialize_ass([seg("Xin chào")], s, play_res=PLAY, font_path=bogus)
    assert len(events(ass)) == 2


def test_custom_font_is_measured_from_its_own_file():
    narrow = bundled_font_path("Noto Sans", 100)
    wide = bundled_font_path("Noto Sans", 900)
    custom = "11111111-1111-4111-8111-111111111111"

    def width(path):
        s = style(background_rgba=WHITE, background_shape="rounded", font_artifact_id=custom)
        ass = serialize_ass([seg("Xin chào Việt Nam")], s, play_res=PLAY, font_path=path)
        return drawing(events(ass)[0])[2]

    assert width(wide) > width(narrow)


# --- gradient + rounded ---------------------------------------------------------------------


def test_rounded_gradient_clips_the_same_rounded_shape_per_strip():
    s = style(
        background_rgba="#FF0000FF",
        background_end_rgba="#0000FFFF",
        background_shape="rounded",
        background_radius_px=16,
    )
    ass = serialize_ass([seg("Xin chào")], s, play_res=PLAY)
    assert "Style: Box," not in ass  # no libass boxes
    strips, text = events(ass)[:-1], events(ass)[-1]
    assert len(strips) == GRADIENT_STRIPS
    assert [e.split(",")[0] for e in strips] == [f"Dialogue: {i}" for i in range(GRADIENT_STRIPS)]
    assert all("\\clip(" in e and "\\p1" in e for e in strips)
    assert len({e.split("}", 1)[1] for e in strips}) == 1  # one shape, only the clip moves
    assert text.startswith(f"Dialogue: {GRADIENT_STRIPS},")
    # first and last strip colours are the gradient's ends
    assert "\\1c&H0000FF&" in strips[0] and "\\1c&HFF0000&" in strips[-1]


def test_rounded_vertical_gradient_clips_rows():
    s = style(
        background_rgba="#FF0000FF",
        background_end_rgba="#0000FFFF",
        background_direction="vertical",
        background_shape="pill",
    )
    strips = events(serialize_ass([seg("Xin chào")], s, play_res=PLAY))[:-1]
    assert all(re.search(r"\\clip\(0,\d+,720,\d+\)", e) for e in strips)


# --- text layout helpers ----------------------------------------------------------------------


def test_wrap_balances_lines_and_keeps_explicit_breaks():
    measure = estimate_measure(10)
    lines = wrap_lines("aaaa bbbb cccc dddd", 60, measure)
    assert lines == ["aaaa bbbb", "cccc dddd"]
    assert wrap_lines("một\nhai", 1000, measure) == ["một", "hai"]
    assert wrap_lines("", 100, measure) == [""]


def test_wrap_splits_a_word_wider_than_the_line_and_cjk_between_characters():
    measure = estimate_measure(10)
    pieces = wrap_lines("x" * 60, 100, measure)
    assert "".join(pieces) == "x" * 60 and all(measure(p) <= 100 for p in pieces)
    cjk = wrap_lines("你好世界你好世界", 38, measure)
    assert "".join(cjk) == "你好世界你好世界" and len(cjk) > 1


def test_corner_radius():
    assert corner_radius("rounded", 12, 200, 60) == 12
    assert corner_radius("rounded", 100, 200, 60) == 30
    assert corner_radius("pill", 3, 200, 60) == 30
    assert corner_radius("pill", 3, 40, 60) == 20


def test_rounded_rect_path_is_closed_and_inside_its_box():
    path = rounded_rect_path(100, 40, 12)
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path)]
    xs, ys = nums[0::2], nums[1::2]
    assert min(xs) == 0 and max(xs) == 100 and min(ys) == 0 and max(ys) == 40
    assert path.startswith("m 12 0") and path.endswith("12 0") and path.count(" b ") == 4
