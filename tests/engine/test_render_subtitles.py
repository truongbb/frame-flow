import subprocess

import pytest
from frameflow.domain.hashing import sha256_bytes, sha256_file
from frameflow.domain.render import SnapshotSegment, SubtitleStyle, default_render_spec_value
from frameflow.media.render import (
    BUNDLED_FONTS,
    DEFAULT_FONT_FAMILY,
    BundledFont,
    ass_color,
    bundled_face,
    bundled_faces,
    bundled_font_path,
    serialize_ass,
    serialize_srt,
    serialize_vtt,
    to_output_ms,
    verify_bundled_face,
    verify_bundled_font,
)
from frameflow.media.render import fonts as fonts_module

STYLE = default_render_spec_value().subtitle_style


def seg(i, s, e, vi, zh="中"):
    return SnapshotSegment(
        id=f"00000000-0000-4000-8000-00000000000{i}",
        ordinal=i,
        start_ms=s,
        end_ms=e,
        source_text=zh,
        translated_text=vi,
        voice_enabled=True,
        content_hash="0" * 64,
    )


def dialogue_lines(ass):
    return [line for line in ass.splitlines() if line.startswith("Dialogue:")]


@pytest.mark.parametrize(
    "ms,speed,out", [(10_000, 2.0, 5_000), (1_001, 2.0, 501), (1_000, 0.5, 2_000), (333, 1.5, 222)]
)
def test_to_output_ms(ms, speed, out):
    assert to_output_ms(ms, speed) == out


def test_srt_and_vtt_use_output_time_at_speed_two():
    segs = [seg(1, 0, 1_500, "Xin chào"), seg(2, 8_000, 10_000, "Tạm biệt")]
    srt = serialize_srt(segs, speed=2.0)
    assert "00:00:00,000 --> 00:00:00,750\nXin chào" in srt
    assert "00:00:04,000 --> 00:00:05,000\nTạm biệt" in srt
    assert srt.startswith("1\n") and "\n\n2\n" in srt
    vtt = serialize_vtt(segs, speed=2.0)
    assert vtt.startswith("WEBVTT\n\n") and "00:00:04.000 --> 00:00:05.000" in vtt


def test_ass_uses_source_time_and_output_play_res():
    ass = serialize_ass(
        [seg(1, 2_000, 3_500, "Xin chào")],
        default_render_spec_value().subtitle_style,
        play_res=(1080, 1920),
    )
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    assert "Dialogue: 0,0:00:02.00,0:00:03.50,Default,,0,0,0,,Xin chào" in ass
    for header in (
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
    ):
        assert header in ass


def test_ass_escapes_override_braces_and_backslashes_but_srt_keeps_them():
    text = 'Anh nói: "{\\b1}đi\\N" C:\\path'
    ass = serialize_ass([seg(1, 0, 1000, text)], STYLE, play_res=(320, 240))
    line = dialogue_lines(ass)[0]
    body = line.split(",,", 2)[2]
    assert "{" not in body and "}" not in body
    assert "\\b1" not in line.replace("\\\u2060", "") and "\\N" not in body
    assert body.replace("\u2060", "").replace("\uff5b", "{").replace("\uff5d", "}") == text
    assert text in serialize_srt([seg(1, 0, 1000, text)], speed=1.0)


def test_ass_font_family_defaults_to_style_then_bundled():
    blank = STYLE.model_copy(update={"font_family": ""})
    assert "Style: Default,Noto Sans," in serialize_ass([], blank, play_res=(320, 240))
    custom = STYLE.model_copy(update={"font_family": "Be Vietnam Pro"})
    assert "Style: Default,Be Vietnam Pro," in serialize_ass([], custom, play_res=(320, 240))
    assert "Style: Default,Roboto," in serialize_ass(
        [], custom, play_res=(320, 240), font_family="Roboto"
    )
    hostile = STYLE.model_copy(update={"font_family": "Evil,Font\nName"})
    style_line = next(
        line
        for line in serialize_ass([], hostile, play_res=(320, 240)).splitlines()
        if line.startswith("Style:")
    )
    assert style_line.count(",") == 22


def test_ass_style_line_maps_subtitle_style():
    style = SubtitleStyle(
        font_size_px=52,
        primary_color="#FFFF00FF",
        outline_color="#00000080",
        outline_px=2.5,
        shadow_px=1.0,
        alignment=8,
        margin_left_px=10,
        margin_right_px=20,
        margin_vertical_px=30,
    )
    ass = serialize_ass([], style, play_res=(320, 240))
    assert (
        "Style: Default,Noto Sans,52,&H0000FFFF,&H0000FFFF,&H7F000000,&H7F000000,"
        "0,0,0,0,100,100,0,0,1,2.5,1,8,10,20,30,1"
    ) in ass


def test_ass_multiline_uses_hard_break():
    ass = serialize_ass(
        [seg(1, 0, 1000, "dòng 1\ndòng 2"), seg(2, 1000, 2000, "a\r\nb")],
        STYLE,
        play_res=(320, 240),
    )
    lines = dialogue_lines(ass)
    assert lines[0].endswith(",,dòng 1\\Ndòng 2") and lines[1].endswith(",,a\\Nb")


def test_ass_times_round_to_centiseconds_and_never_collapse():
    ass = serialize_ass(
        [seg(1, 1_004, 1_005, "x"), seg(2, 3_725_005, 3_725_999, "y")], STYLE, play_res=(320, 240)
    )
    lines = dialogue_lines(ass)
    assert lines[0].startswith("Dialogue: 0,0:00:01.00,0:00:01.01,")
    assert lines[1].startswith("Dialogue: 0,1:02:05.01,1:02:06.00,")


def test_vtt_escapes_markup_and_arrow():
    vtt = serialize_vtt([seg(1, 0, 1000, "a --> <b>&")], speed=1.0)
    assert "\na --&gt; &lt;b&gt;&amp;\n" in vtt and "<b>" not in vtt


def test_srt_and_vtt_collapse_blank_lines_inside_text():
    text = "một\n\n\nhai\r\n  \r\nba"
    assert "\nmột\nhai\nba\n" in serialize_srt([seg(1, 0, 1000, text)], speed=1.0)
    assert "\nmột\nhai\nba\n" in serialize_vtt([seg(1, 0, 1000, text)], speed=1.0)


def test_untranslated_segments_are_omitted():
    segs = [
        seg(1, 0, 1000, "một"),
        seg(2, 1000, 2000, None),
        seg(3, 2000, 3000, "  "),
        seg(4, 3000, 4000, "bốn"),
    ]
    srt = serialize_srt(segs, speed=1.0)
    assert srt.startswith("1\n") and "\n2\n00:00:03,000 --> 00:00:04,000\nbốn" in srt
    assert "3\n" not in srt.split("bốn")[1]
    assert serialize_vtt(segs, speed=1.0).count(" --> ") == 2
    assert len(dialogue_lines(serialize_ass(segs, STYLE, play_res=(320, 240)))) == 2


def test_ass_color_conversion():
    assert ass_color("#FF8000") == "&H000080FF"
    assert ass_color("#FF800080") == "&H7F0080FF"
    assert ass_color("#000000", opacity=0.5) == "&H80000000"
    assert ass_color("#ffffff00") == "&HFFFFFFFF"
    with pytest.raises(ValueError):
        ass_color("red")


WEIGHT_FACES = {
    100: ("Thin", "Noto Sans Thin"),
    200: ("ExtraLight", "Noto Sans ExtraLight"),
    300: ("Light", "Noto Sans Light"),
    400: ("Regular", "Noto Sans"),
    500: ("Medium", "Noto Sans Medium"),
    600: ("SemiBold", "Noto Sans SemiBold"),
    700: ("Bold", "Noto Sans Bold"),
    800: ("ExtraBold", "Noto Sans ExtraBold"),
    900: ("Black", "Noto Sans Black"),
}


def test_bundled_font_registry_shape():
    assert DEFAULT_FONT_FAMILY == "Noto Sans"
    assert [f.weight for f in BUNDLED_FONTS] == list(WEIGHT_FACES)
    for font in BUNDLED_FONTS:
        style, ass_name = WEIGHT_FACES[font.weight]
        assert font == BundledFont("Noto Sans", f"NotoSans-{style}.ttf", font.sha256, font.weight, ass_name)
        assert len(font.sha256) == 64
    assert len({f.sha256 for f in BUNDLED_FONTS}) == len(BUNDLED_FONTS)
    assert bundled_font_path("Noto Sans").name == "NotoSans-Regular.ttf"
    assert bundled_font_path("noto sans", 700).name == "NotoSans-Bold.ttf"
    assert bundled_font_path("Noto Sans").parent.name == "fonts"
    with pytest.raises(KeyError):
        bundled_font_path("Comic Sans")


def test_bundled_face_is_the_nearest_weight():
    assert bundled_face("Noto Sans", 400).weight == 400
    assert bundled_face("Noto Sans", 650).weight == 600  # a tie goes to the lighter face
    assert bundled_face("Noto Sans", 1000).weight == 900
    assert [f.weight for f in bundled_faces("Noto Sans")] == list(WEIGHT_FACES)
    assert bundled_faces("Comic Sans") == ()


def test_verify_bundled_font_checks_presence_licence_and_hash(tmp_path, monkeypatch):
    payload = b"not-a-real-font-only-hash-input"
    monkeypatch.setattr(fonts_module, "FONTS_DIR", tmp_path)
    monkeypatch.setattr(
        fonts_module,
        "BUNDLED_FONTS",
        (BundledFont("Test Sans", "Test.ttf", sha256_bytes(payload)),),
    )
    with pytest.raises(FileNotFoundError):
        verify_bundled_font("Test Sans")
    (tmp_path / "Test.ttf").write_bytes(payload)
    with pytest.raises(FileNotFoundError):
        verify_bundled_font("Test Sans")
    (tmp_path / "OFL.txt").write_text("licence")
    assert verify_bundled_font("Test Sans") == tmp_path / "Test.ttf"
    (tmp_path / "Test.ttf").write_bytes(payload + b"!")
    with pytest.raises(ValueError):
        verify_bundled_font("Test Sans")
    with pytest.raises(KeyError):
        verify_bundled_font("Comic Sans")


def test_bundled_fonts_present_hashed_and_licensed():
    """Every shipped weight is the pinned file from the notofonts release, next to its licence."""
    for f in BUNDLED_FONTS:
        p = fonts_module.FONTS_DIR / f.file_name
        assert p.exists() and sha256_file(p) == f.sha256, f.file_name
        assert verify_bundled_face(f) == p
    assert (fonts_module.FONTS_DIR / "OFL.txt").exists()
    # no unregistered font file rides along in the package
    assert {f.file_name for f in BUNDLED_FONTS} == {
        p.name for p in fonts_module.FONTS_DIR.glob("*.ttf")
    }


@pytest.mark.requires_ffmpeg
def test_hostile_ass_parses_in_ffmpeg(ffmpeg_tools, tmp_path):
    """libass accepts the escaped script (ASS -> SRT conversion keeps one event per cue)."""
    text = 'Anh nói: "{\\b1}đi\\N" C:\\path\nhai'
    (tmp_path / "in.ass").write_text(
        serialize_ass(
            [seg(1, 0, 1000, text), seg(2, 1500, 2500, "ba")], STYLE, play_res=(320, 240)
        ),
        encoding="utf-8",
    )
    ffmpeg = str(ffmpeg_tools.require()[0])
    cp = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", "in.ass", "out.srt"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert cp.returncode == 0, cp.stderr
    out = (tmp_path / "out.srt").read_text(encoding="utf-8")
    assert out.count(" --> ") == 2 and "b1" in out


def test_srt_and_vtt_follow_the_kept_part():
    segs = [
        seg(1, 0, 1_500, "Trước"),
        seg(2, 1_800, 3_000, "Đầu"),
        seg(3, 4_000, 7_000, "Cuối"),
        seg(4, 8_000, 9_000, "Sau"),
    ]
    srt = serialize_srt(segs, speed=2.0, window=(2_000, 6_000))
    # Lines outside the window go; lines across an edge are cut; numbering restarts at 1.
    assert "Trước" not in srt and "Sau" not in srt
    assert "1\n00:00:00,000 --> 00:00:00,500\nĐầu" in srt
    assert "2\n00:00:01,000 --> 00:00:02,000\nCuối" in srt
    vtt = serialize_vtt(segs, speed=2.0, window=(2_000, 6_000))
    assert "00:00:01.000 --> 00:00:02.000" in vtt and "Sau" not in vtt
