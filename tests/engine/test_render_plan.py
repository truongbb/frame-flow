import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    OutputSettings,
    SnapshotSegment,
    SubtitleRegion,
    Watermark,
    default_render_spec_value,
    trim_window,
)
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.media.probe import AudioStreamInfo, MediaProbe, VideoStreamInfo, probe_media
from frameflow.media.render import RenderGeometry, resolve_render_geometry, serialize_ass
from frameflow.media.render.encoder import EncoderChoice
from frameflow.media.render.geometry import (
    PixelRect,
    crop_to_pixels,
    output_rect_to_pixels,
    rect_to_pixels,
)
from frameflow.media.render.plan import (
    MaskStep,
    PreviewScaleStep,
    RenderInputs,
    ScalePadStep,
    SubtitleStep,
    WatermarkImageStep,
    WatermarkTextStep,
    build_render_plan,
    compile_ffmpeg_argv,
    plan_step_names,
)
from frameflow.media.render.watermark_placement import TextMetrics
from media_helpers import plain_run

OUT = OutputSettings()
X264 = EncoderChoice("libx264", False)


def test_timed_mask_only_covers_its_source_intervals(make_snapshot_body):
    mask = Mask.model_validate(
        {
            "id": new_id(),
            "rect": {"x": 0.1, "y": 0.5, "width": 0.8, "height": 0.3},
            "mode": "blur",
            "blur_radius": 12,
            "keyframes": [
                {
                    "start_ms": 1000,
                    "end_ms": 2000,
                    "rect": {"x": 0.1, "y": 0.5, "width": 0.8, "height": 0.08},
                },
                {
                    "start_ms": 4000,
                    "end_ms": 5000,
                    "rect": {"x": 0.1, "y": 0.72, "width": 0.8, "height": 0.08},
                },
            ],
        }
    )
    spec = default_render_spec_value().model_copy(update={"masks": [mask]})
    spec = spec.model_copy(update={"transform": spec.transform.model_copy(update={"speed": 2.0})})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec),
        probe=make_probe(),
        inputs=make_inputs(),
        preview=False,
    )
    graph = graph_of(compile_plan(plan))
    # Keyframes without a measured glyph height: one OCR sample (0.5 s) either side.
    assert "enable='gte(t,0.500)*lt(t,2.500)'" in graph
    assert "enable='gte(t,3.500)*lt(t,5.500)'" in graph
    assert graph.index("enable=") < graph.index("setpts=PTS/2")


IMAGE_WM = "11111111-1111-4111-8111-111111111111"
TEXT_WM = "22222222-2222-4222-8222-222222222222"
HOSTILE_TEXT = "a:b\\c\"d %{pts} 'e' [f];g"


def segment(i, start, end, vi):
    return SnapshotSegment(
        id=new_id(),
        ordinal=i,
        start_ms=start,
        end_ms=end,
        source_text="你好",
        translated_text=vi,
        voice_enabled=True,
        content_hash="0" * 64,
    )


def make_probe(width=320, height=240, *, rotation=0, duration_ms=10_000, audio=True):
    return MediaProbe(
        format_names=("mov", "mp4", "m4a", "3gp", "3g2", "mj2"),
        duration_ms=duration_ms,
        video=VideoStreamInfo(0, "h264", "yuv420p", width, height, rotation, 25.0),
        audio=(AudioStreamInfo(1, "aac", 48_000, 2),) if audio else (),
        subtitle_stream_count=0,
    )


def transform(**update):
    return default_render_spec_value().transform.model_copy(update=update)


def spec_all_features(**audio_update):
    spec = default_render_spec_value()
    return spec.model_copy(
        update={
            "masks": [
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.1, y=0.1, width=0.2, height=0.2),
                    mode="blur",
                    blur_radius=12,
                ),
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.5, y=0.5, width=0.25, height=0.25),
                    mode="solid",
                    fill_rgba="#00FF0080",
                ),
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.0, y=0.0, width=0.1, height=0.1),
                    mode="solid",
                    fill_rgba="#000000FF",
                    enabled=False,
                ),
            ],
            "watermarks": [
                Watermark(
                    id=IMAGE_WM,
                    kind="image",
                    image_artifact_id=new_id(),
                    rect=NormalizedRect(x=0.05, y=0.05, width=0.3, height=0.1),
                    opacity=0.7,
                ),
                Watermark(
                    id=TEXT_WM,
                    kind="text",
                    text=HOSTILE_TEXT,
                    rect=NormalizedRect(x=0.1, y=0.85, width=0.8, height=0.08),
                    opacity=0.5,
                ),
                Watermark(
                    id=new_id(),
                    kind="text",
                    text="off",
                    enabled=False,
                    rect=NormalizedRect(x=0.0, y=0.0, width=0.5, height=0.1),
                ),
            ],
            "transform": transform(
                crop_preset="9:16", mirror=True, speed=2.0, target_width=180, target_height=320
            ),
            "audio": spec.audio.model_copy(update=audio_update),
        }
    )


@pytest.fixture
def snapshot_body_all_features(make_snapshot_body):
    return make_snapshot_body(
        render_spec=spec_all_features(),
        segments=[segment(0, 0, 1500, "Xin chào"), segment(1, 2000, 3500, "Tạm biệt")],
    )


@pytest.fixture
def probe_320x240():
    return make_probe()


def make_inputs(**update):
    values = {
        "source": "source.mp4",
        "voice_track": "voice.wav",
        "background": None,
        "vocals": None,
        "watermark_images": {IMAGE_WM: "wm-0.png"},
        "ass_name": "subs.ass",
        "fonts_dir": "fonts",
        "font_file": "fonts/font-0.ttf",
        "watermark_text_files": {TEXT_WM: "wm-text-0.txt"},
    }
    values.update(update)
    return RenderInputs(**values)


@pytest.fixture
def inputs_all():
    return make_inputs()


def graph_of(argv):
    return argv[argv.index("-filter_complex") + 1]


def compile_plan(plan, **kw):
    args = {
        "ffmpeg": Path("ffmpeg"),
        "encoder": X264,
        "output": OUT,
        "output_name": "render.partial.mp4",
        "progress_name": "progress.txt",
    }
    args.update(kw)
    return compile_ffmpeg_argv(plan, **args)


# --- geometry ---


def test_rect_to_pixels_rounds_outward_and_clips():
    assert rect_to_pixels(NormalizedRect(x=0.101, y=0.0, width=0.2, height=0.5), 100, 100) == (
        PixelRect(10, 0, 21, 50)
    )
    assert rect_to_pixels(NormalizedRect(x=0.9, y=0.9, width=0.1, height=0.1), 100, 100) == (
        PixelRect(90, 90, 10, 10)
    )


def test_resolve_render_geometry_crop_scale_pad():
    t = transform(
        crop_preset="custom",
        crop_rect=NormalizedRect(x=0.0, y=0.0, width=0.5, height=1.0),
        target_width=180,
        target_height=320,
    )
    g = resolve_render_geometry(320, 240, t)
    assert (g.crop_x, g.crop_y, g.crop_width, g.crop_height) == (0, 0, 160, 240)
    assert (g.output_width, g.output_height) == (180, 320)
    assert g.content_width % 2 == 0 and g.content_height % 2 == 0
    assert g.content_x == (180 - g.content_width) // 2
    assert g.content_y == (320 - g.content_height) // 2
    assert (g.content_width, g.content_height) == (180, 270)


def test_resolve_render_geometry_preview_caps_longest_side():
    t = transform(target_width=1080, target_height=1920)
    g = resolve_render_geometry(1920, 1080, t, preview=True)
    assert (g.output_width, g.output_height) == (360, 640)
    final = resolve_render_geometry(1920, 1080, t)
    assert (final.output_width, final.output_height) == (1080, 1920)
    small = resolve_render_geometry(320, 240, transform(), preview=True)
    assert (small.output_width, small.output_height) == (320, 240)


def test_default_geometry_uses_even_source_dimensions():
    g = resolve_render_geometry(321, 241, transform())
    assert (g.crop_x, g.crop_y, g.crop_width, g.crop_height) == (0, 0, 320, 240)
    assert (g.output_width, g.output_height) == (320, 240)
    assert (g.content_x, g.content_y, g.content_width, g.content_height) == (0, 0, 320, 240)


def test_named_9_16_crop_1920x1080_is_centered_608x1080():
    g = resolve_render_geometry(1920, 1080, transform(crop_preset="9:16"))
    assert (g.crop_x, g.crop_y, g.crop_width, g.crop_height) == (656, 0, 608, 1080)
    assert (g.output_width, g.output_height) == (608, 1080)


@pytest.mark.parametrize(
    "preset,src,crop",
    [
        ("16:9", (1080, 1920), (0, 656, 1080, 608)),
        ("1:1", (1920, 1080), (420, 0, 1080, 1080)),
        ("4:5", (1920, 1080), (528, 0, 864, 1080)),
    ],
)
def test_named_crops_are_centered_and_even(preset, src, crop):
    g = resolve_render_geometry(*src, transform(crop_preset=preset))
    assert (g.crop_x, g.crop_y, g.crop_width, g.crop_height) == crop


def test_crop_rect_ignored_unless_custom():
    t = transform(
        crop_preset="original", crop_rect=NormalizedRect(x=0.0, y=0.0, width=0.5, height=0.5)
    )
    g = resolve_render_geometry(320, 240, t)
    assert (g.crop_width, g.crop_height) == (320, 240)


def test_crop_is_even():
    px = crop_to_pixels(NormalizedRect(x=0.0, y=0.0, width=0.333, height=0.5), 320, 240)
    assert px.w % 2 == 0 and px.h % 2 == 0 and px.w == 108
    edge = crop_to_pixels(NormalizedRect(x=0.6, y=0.0, width=0.4, height=1.0), 321, 241)
    assert edge.x + edge.w <= 321 and edge.w % 2 == 0 and edge.h % 2 == 0
    assert crop_to_pixels(None, 321, 241) == PixelRect(0, 0, 320, 240)


def test_output_rect_to_pixels_is_in_output_space():
    assert output_rect_to_pixels(NormalizedRect(x=0.5, y=0.5, width=0.5, height=0.5), 180, 320) == (
        PixelRect(90, 160, 90, 160)
    )


def test_render_geometry_is_reexported_for_m7():
    from frameflow.media import render

    assert render.RenderGeometry is RenderGeometry
    assert render.resolve_render_geometry is resolve_render_geometry


# --- plan ---


def test_filter_order_is_fixed(snapshot_body_all_features, probe_320x240, inputs_all):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    assert plan_step_names(plan) == [
        "orientation",
        "mask",
        "mask",
        "crop",
        "mirror",
        "scale_pad",
        "subtitles",
        "watermark_image",
        "watermark_text",
        "speed",
    ]
    assert (plan.encoded_width, plan.encoded_height) == (180, 320)
    assert (plan.geometry.output_width, plan.geometry.output_height) == (180, 320)


def test_disabled_masks_and_watermarks_are_dropped(
    snapshot_body_all_features, probe_320x240, inputs_all
):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    masks = [s for s in plan.video_steps if isinstance(s, MaskStep)]
    assert [m.mode for m in masks] == ["blur", "solid"]
    assert masks[0] == MaskStep(PixelRect(32, 24, 64, 48), "blur", 12.0, None)
    assert [s for s in plan.video_steps if isinstance(s, WatermarkTextStep)] == [
        WatermarkTextStep("wm-text-0.txt", "fonts/font-0.ttf", PixelRect(18, 272, 144, 26), 0.5)
    ]
    assert len(plan.input_args) == 3  # source, voice, one image watermark


def test_text_watermark_style_reaches_drawtext_filter(make_snapshot_body, probe_320x240, inputs_all):
    wm = Watermark(
        id=TEXT_WM, kind="text", text="brand", rect=NormalizedRect(x=0, y=0, width=0.5, height=0.1),
        opacity=0.75, font_size_px=64, font_color="#12AB34CC", outline_color="#0000FFFF", outline_px=3,
    )
    body = make_snapshot_body(render_spec=default_render_spec_value().model_copy(update={"watermarks": [wm]}))
    plan = build_render_plan(body, probe=probe_320x240, inputs=inputs_all, preview=False)
    graph = graph_of(compile_plan(plan))
    assert ":fontsize=64:" in graph
    assert "fontcolor=0x12AB34@0.6" in graph
    assert ":borderw=3:bordercolor=0x0000FF@0.75" in graph


def test_plain_plan_has_no_optional_steps(make_snapshot_body, probe_320x240, inputs_all):
    body = make_snapshot_body(segments=[segment(0, 0, 1000, None)])
    plan = build_render_plan(body, probe=probe_320x240, inputs=inputs_all, preview=False)
    assert plan_step_names(plan) == ["orientation", "scale_pad"]
    g = graph_of(compile_plan(plan))
    assert "setpts=PTS/" not in g and "atempo" not in g and "subtitles" not in g


def test_compiled_graph_orders_filters_and_applies_speed_once(
    snapshot_body_all_features, probe_320x240, inputs_all
):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    argv = compile_plan(plan)
    g = graph_of(argv)
    position = 0
    for token in (
        "gblur",
        "drawbox",
        "crop=136:240:92:0",
        "hflip",
        "scale=",
        "pad=",
        "subtitles=",
        "eof_action=pass",
        "drawtext=",
        "setpts=PTS/2",
    ):
        found = g.find(token, position)
        assert found >= position, token
        position = found
    assert g.count("setpts=PTS/") == 1 and g.count("atempo=2") == 1
    assert "-n" in argv and "-y" not in argv and argv[-1] == "render.partial.mp4"
    assert argv[argv.index("-progress") + 1] == "progress.txt"
    assert g.endswith("[aout]") and "[vout]" in g


def test_compiled_argv_shape(snapshot_body_all_features, probe_320x240, inputs_all):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    argv = compile_plan(plan)
    assert argv[:6] == ["ffmpeg", "-hide_banner", "-nostdin", "-n", "-progress", "progress.txt"]
    assert argv[6:12] == ["-i", "source.mp4", "-i", "voice.wav", "-loop", "1"]
    assert argv[argv.index("-map") : argv.index("-map") + 4] == ["-map", "[vout]", "-map", "[aout]"]
    tail = [
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "render.partial.mp4",
    ]
    assert argv[-len(tail) :] == tail


def test_graph_contains_no_absolute_path_or_user_text(make_snapshot_body, probe_320x240):
    root = "/Users/someone/Dự án thử"
    body = make_snapshot_body(
        render_spec=spec_all_features(), segments=[segment(0, 0, 1000, "{\\b1}x: 'y'")]
    )
    plan = build_render_plan(body, probe=probe_320x240, inputs=make_inputs(), preview=False)
    argv = compile_plan(plan)
    g = graph_of(argv)
    assert root not in " ".join(argv) and "Dự án" not in g
    assert HOSTILE_TEXT not in g and "%{pts}" not in g and "{\\b1}" not in g
    assert "expansion=none" in g


def test_compile_rejects_unsafe_relative_name(
    snapshot_body_all_features, probe_320x240, inputs_all
):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    with pytest.raises(ValueError):
        compile_plan(replace(plan, video_steps=[SubtitleStep("a:b.ass", "fonts")]))
    for bad in ("/abs/out.mp4", "../out.mp4", "-y", "out put.mp4", "x'.mp4"):
        with pytest.raises(ValueError):
            compile_plan(plan, output_name=bad)
    with pytest.raises(ValueError):
        compile_plan(plan, progress_name="a;b")
    bad_input = build_render_plan(
        snapshot_body_all_features,
        probe=probe_320x240,
        inputs=make_inputs(source="Dự án/source.mp4"),
        preview=False,
    )
    with pytest.raises(ValueError):
        compile_plan(bad_input)
    with pytest.raises(ValueError):
        compile_plan(
            replace(
                plan,
                video_steps=[
                    WatermarkTextStep("t.txt", "C:\\fonts\\a.ttf", PixelRect(0, 0, 10, 10), 1.0)
                ],
            )
        )


@pytest.mark.parametrize(
    "mode,roles",
    [
        ("original", ["original", "voice"]),
        ("background_only", ["background", "voice"]),
        ("background_plus_vocals", ["background", "vocals", "voice"]),
    ],
)
def test_audio_sources_by_music_mode(make_snapshot_body, probe_320x240, mode, roles):
    body = make_snapshot_body(
        render_spec=spec_all_features(
            music_mode=mode, original_volume=0.8, vocals_volume=0.2, voice_volume=1.5
        )
    )
    inputs = make_inputs(background="background.wav", vocals="vocals.wav")
    plan = build_render_plan(body, probe=probe_320x240, inputs=inputs, preview=False)
    assert [a.role for a in plan.audio_sources] == roles
    volumes = {a.role: a.volume for a in plan.audio_sources}
    assert volumes["voice"] == 1.5 and volumes.get("vocals", 0.2) == 0.2
    assert volumes.get("original", volumes.get("background")) == 0.8
    named = {a.role: plan.input_args[a.input_index][-1] for a in plan.audio_sources}
    assert named["voice"] == "voice.wav"
    assert named.get("background", "background.wav") == "background.wav"
    g = graph_of(compile_plan(plan))
    assert f"amix=inputs={len(roles)}:normalize=0:duration=first" in g
    assert g.count("apad,atrim=duration=10.000") == len(roles)


def test_separated_mode_without_stem_is_rejected(make_snapshot_body, probe_320x240):
    body = make_snapshot_body(render_spec=spec_all_features(music_mode="background_plus_vocals"))
    with pytest.raises(ValueError):
        build_render_plan(
            body,
            probe=probe_320x240,
            inputs=make_inputs(background="background.wav"),
            preview=False,
        )


def test_no_source_audio_uses_silence_input(make_snapshot_body):
    body = make_snapshot_body(render_spec=spec_all_features())
    plan = build_render_plan(
        body, probe=make_probe(audio=False), inputs=make_inputs(), preview=False
    )
    assert [a.role for a in plan.audio_sources] == ["silence", "voice"]
    argv = compile_plan(plan)
    assert "anullsrc=r=48000:cl=stereo" in argv
    assert argv[
        argv.index("anullsrc=r=48000:cl=stereo") - 3 : argv.index("anullsrc=r=48000:cl=stereo") - 1
    ] == ["-t", "10.000"]


def test_no_voice_track_mixes_only_music(make_snapshot_body, probe_320x240):
    body = make_snapshot_body(render_spec=spec_all_features())
    plan = build_render_plan(
        body, probe=probe_320x240, inputs=make_inputs(voice_track=None), preview=False
    )
    assert [a.role for a in plan.audio_sources] == ["original"]
    assert "amix=inputs=1" in graph_of(compile_plan(plan))


def test_expected_duration_divides_by_speed(snapshot_body_all_features, probe_320x240, inputs_all):
    plan = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    assert (plan.source_duration_ms, plan.expected_duration_ms, plan.speed) == (10_000, 5_000, 2.0)


@pytest.mark.parametrize("speed", [0.5, 1.0, 2.0])
def test_preview_caps_output_to_first_minute(snapshot_body_all_features, inputs_all, speed):
    spec = snapshot_body_all_features.render_spec
    body = snapshot_body_all_features.model_copy(update={
        "render_spec": spec.model_copy(update={"transform": spec.transform.model_copy(update={"speed": speed})})
    })
    plan = build_render_plan(
        body,
        probe=make_probe(duration_ms=180_000),
        inputs=inputs_all,
        preview=True,
    )
    assert plan.source_duration_ms == round(60_000 * speed)
    assert plan.expected_duration_ms == 60_000
    argv = compile_plan(plan)
    assert "-t" in argv and argv[argv.index("-t") + 1] == "60.000"
    final = build_render_plan(body, probe=make_probe(duration_ms=180_000), inputs=inputs_all, preview=False)
    assert final.source_duration_ms == 180_000


def test_rotated_source_uses_display_dims_for_masks(make_snapshot_body, inputs_all):
    spec = default_render_spec_value().model_copy(
        update={
            "masks": [
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.0, y=0.0, width=0.5, height=1.0),
                    mode="solid",
                    fill_rgba="#000000FF",
                )
            ]
        }
    )
    body = make_snapshot_body(render_spec=spec)
    plan = build_render_plan(
        body, probe=make_probe(320, 240, rotation=90), inputs=inputs_all, preview=False
    )
    mask = next(s for s in plan.video_steps if isinstance(s, MaskStep))
    assert mask.rect == PixelRect(0, 0, 120, 320)
    assert (plan.geometry.output_width, plan.geometry.output_height) == (240, 320)
    assert "-noautorotate" not in compile_plan(plan)


def test_preview_uses_full_resolution_ass_then_downscales_without_rewrap(
    make_snapshot_body, probe_320x240, inputs_all
):
    spec = spec_all_features().model_copy(
        update={"transform": transform(target_width=1080, target_height=1920, speed=2.0)}
    )
    body = make_snapshot_body(render_spec=spec, segments=[segment(0, 0, 1000, "Xin chào")])
    final = build_render_plan(body, probe=probe_320x240, inputs=inputs_all, preview=False)
    preview = build_render_plan(body, probe=probe_320x240, inputs=inputs_all, preview=True)
    names = plan_step_names(preview)
    assert names == [*plan_step_names(final)[:-1], "preview_scale", "speed"]
    assert preview.geometry == final.geometry
    assert (preview.encoded_width, preview.encoded_height) == (360, 640)
    scale_pad = next(s for s in preview.video_steps if isinstance(s, ScalePadStep))
    assert (scale_pad.geometry.output_width, scale_pad.geometry.output_height) == (1080, 1920)
    assert next(s for s in preview.video_steps if isinstance(s, PreviewScaleStep)) == (
        PreviewScaleStep(360, 640)
    )
    # The ASS for a preview is the final-resolution script (same play_res as the final render).
    play_res = (final.geometry.output_width, final.geometry.output_height)
    assert "PlayResX: 1080\nPlayResY: 1920" in serialize_ass(
        body.segments, spec.subtitle_style, play_res=play_res
    )
    argv = compile_plan(preview)
    g = graph_of(argv)
    assert g.index("drawtext=") < g.index("scale=360:640") < g.index("setpts=PTS/")
    assert argv[argv.index("-b:a") + 1] == "96k" and "veryfast" in argv


def test_preview_without_reduction_has_no_extra_step(
    snapshot_body_all_features, probe_320x240, inputs_all
):
    final = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False
    )
    preview = build_render_plan(
        snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=True
    )
    assert plan_step_names(preview) == plan_step_names(final)


# --- real FFmpeg ---


def _system_test_font():
    """A machine font used only by this test (never committed or bundled)."""
    for path in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ):
        if Path(path).is_file():
            return Path(path)
    return None


def _run_render(
    ffmpeg_tools,
    work,
    body,
    *,
    preview,
    make_media,
    kind="quadrants",
    encoder=X264,
    output=OUT,
    require_text=False,
):
    """Materialize test inputs in ``work`` and run the compiled plan with real FFmpeg.

    Builds without libass/libfreetype (or hosts without a usable test font) render
    the rest of the graph; ``require_text`` turns that into an explicit skip.
    """
    from frameflow.media.render import missing_render_filters
    from media_helpers import generate

    missing = set(missing_render_filters(ffmpeg_tools))

    ffmpeg, ffprobe = ffmpeg_tools.require()
    (work / "source.mp4").write_bytes(make_media(kind, seconds=2.0))
    (work / "voice.wav").write_bytes(make_media("tone", seconds=2.0))
    generate(
        str(ffmpeg), work / "wm-0.png", "-f", "lavfi", "-i", "color=c=red:s=64x32", "-frames:v", "1"
    )
    (work / "fonts").mkdir()
    font = _system_test_font()
    if require_text and (missing & {"subtitles", "drawtext"} or font is None):
        pytest.skip(f"FFmpeg build lacks {sorted(missing)} or no test font is available")
    watermarks = list(body.render_spec.watermarks)
    if font is not None and "drawtext" not in missing:
        shutil.copyfile(font, work / "fonts" / "font-0.ttf")
        (work / "wm-text-0.txt").write_text(HOSTILE_TEXT, encoding="utf-8")
    else:
        watermarks = [w for w in watermarks if str(w.kind) != "text"]
    segments = body.segments
    if "subtitles" in missing:
        segments = [s.model_copy(update={"translated_text": None}) for s in segments]
    body = body.model_copy(
        update={
            "segments": segments,
            "render_spec": body.render_spec.model_copy(update={"watermarks": watermarks}),
        }
    )
    probe = probe_media(ffprobe, work / "source.mp4", plain_run)
    plan = build_render_plan(body, probe=probe, inputs=make_inputs(), preview=preview)
    final = resolve_render_geometry(
        probe.display_width, probe.display_height, body.render_spec.transform
    )
    (work / "subs.ass").write_text(
        serialize_ass(
            body.segments,
            body.render_spec.subtitle_style,
            play_res=(final.output_width, final.output_height),
        ),
        encoding="utf-8",
    )
    argv = compile_ffmpeg_argv(
        plan,
        ffmpeg=ffmpeg,
        encoder=encoder,
        output=output,
        output_name="render.partial.mp4",
        progress_name="progress.txt",
    )
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    cp = run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=50, cwd=work)
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")[-2000:]
    result = probe_media(ffprobe, work / "render.partial.mp4", plain_run)
    return plan, result


@pytest.mark.requires_ffmpeg
def test_all_features_plan_renders_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    body = make_snapshot_body(
        render_spec=spec_all_features(), segments=[segment(0, 0, 900, "Xin chào {\\b1}: 'x'")]
    )
    plan, result = _run_render(ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media)
    assert (result.video.width, result.video.height) == (180, 320)
    assert result.video.codec_name == "h264" and result.audio[0].codec_name == "aac"
    assert plan.expected_duration_ms == 1000
    assert abs(result.duration_ms - plan.expected_duration_ms) <= max(100, 2 * 1000 // 25)
    assert (tmp_path / "progress.txt").is_file()
    names = plan_step_names(plan)
    assert names[:6] == ["orientation", "mask", "mask", "crop", "mirror", "scale_pad"]
    assert names[-1] == "speed" and "watermark_image" in names


@pytest.mark.requires_ffmpeg
def test_subtitles_and_text_watermark_render_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    body = make_snapshot_body(
        render_spec=spec_all_features(),
        segments=[segment(0, 0, 900, 'Xin chào {\\b1}: "x" C:\\path\ndòng 2')],
    )
    plan, result = _run_render(
        ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media, require_text=True
    )
    assert "subtitles" in plan_step_names(plan) and "watermark_text" in plan_step_names(plan)
    assert (result.video.width, result.video.height) == (180, 320)


@pytest.mark.requires_ffmpeg
def test_balanced_final_cpu_args_encode_successfully(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    body = make_snapshot_body(render_spec=default_render_spec_value())
    assert OUT.quality_preset == "balanced"
    _, result = _run_render(ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media)
    assert (result.video.width, result.video.height) == (320, 240)
    assert abs(result.duration_ms - 2000) <= 100


@pytest.mark.requires_ffmpeg
def test_preview_plan_renders_reduced_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    spec = spec_all_features().model_copy(
        update={
            "transform": transform(
                crop_preset="9:16", target_width=720, target_height=1280, speed=1.5
            )
        }
    )
    body = make_snapshot_body(render_spec=spec, segments=[segment(0, 0, 900, "Xin chào")])
    plan, result = _run_render(ffmpeg_tools, tmp_path, body, preview=True, make_media=make_media)
    assert (result.video.width, result.video.height) == (360, 640)
    assert abs(result.duration_ms - plan.expected_duration_ms) <= 100


@pytest.mark.requires_ffmpeg
def test_preview_really_stops_at_duration_limit(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path, monkeypatch
):
    from frameflow.media.render import plan as render_plan

    # Two seconds of real media, with a one-second cap to keep this regression fast.
    monkeypatch.setattr(render_plan, "PREVIEW_DURATION_MS", 1000)
    body = make_snapshot_body(render_spec=default_render_spec_value())
    plan, result = _run_render(ffmpeg_tools, tmp_path, body, preview=True, make_media=make_media)
    assert plan.expected_duration_ms == 1000
    assert abs(result.duration_ms - 1000) <= 100


@pytest.mark.requires_ffmpeg
def test_rotated_source_renders_in_display_orientation(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    spec = default_render_spec_value().model_copy(
        update={
            "masks": [
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.0, y=0.0, width=0.5, height=1.0),
                    mode="solid",
                    fill_rgba="#000000FF",
                )
            ]
        }
    )
    body = make_snapshot_body(render_spec=spec)
    _, result = _run_render(
        ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media, kind="rotated"
    )
    assert (result.video.width, result.video.height, result.video.rotation) == (240, 320, 0)


@pytest.mark.requires_ffmpeg
@pytest.mark.skipif(sys.platform != "darwin", reason="VideoToolbox is macOS-only")
def test_videotoolbox_args_render_when_available(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path, monkeypatch
):
    monkeypatch.delenv("FRAMEFLOW_RENDER_ENCODER", raising=False)
    from frameflow.errors import EncoderUnavailable
    from frameflow.media.render.encoder import select_encoder

    try:
        choice = select_encoder(ffmpeg_tools, tmp_path / "probe", candidates=("h264_videotoolbox",))
    except EncoderUnavailable:
        pytest.skip("VideoToolbox encoder not usable on this host")
    body = make_snapshot_body(render_spec=default_render_spec_value())
    work = tmp_path / "work"
    work.mkdir()
    _, result = _run_render(
        ffmpeg_tools, work, body, preview=False, make_media=make_media, encoder=choice
    )
    assert result.video.codec_name == "h264"


def test_crops_are_exact_and_blur_region_is_even_aligned(make_snapshot_body, inputs_all):
    spec = default_render_spec_value().model_copy(
        update={
            "masks": [
                Mask(
                    id=new_id(),
                    rect=NormalizedRect(x=0.101, y=0.101, width=0.2, height=0.2),
                    mode="blur",
                    blur_radius=4,
                )
            ],
            "transform": transform(
                crop_preset="custom",
                crop_rect=NormalizedRect(x=0.101, y=0.101, width=0.5, height=0.5),
            ),
        }
    )
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec),
        probe=make_probe(),
        inputs=inputs_all,
        preview=False,
    )
    mask = next(s for s in plan.video_steps if isinstance(s, MaskStep))
    assert mask.rect == PixelRect(32, 24, 65, 49)
    g = graph_of(compile_plan(plan))
    assert "crop=66:50:32:24:exact=1,gblur" in g and "overlay=x=32:y=24" in g
    crop = next(s for s in plan.video_steps if type(s).__name__ == "CropStep")
    assert f"crop={crop.rect.w}:{crop.rect.h}:{crop.rect.x}:{crop.rect.y}:exact=1" in g


def test_graph_uses_probe_selected_video_and_audio_streams(make_snapshot_body, inputs_all):
    probe = MediaProbe(
        format_names=("mov",),
        duration_ms=6_000,
        video=VideoStreamInfo(1, "h264", "yuv420p", 320, 240, 0, 25.0),  # stream 0 = cover art
        audio=(AudioStreamInfo(2, "aac", 48_000, 2, source_start_ms=2_000),),
        subtitle_stream_count=0,
    )
    plan = build_render_plan(make_snapshot_body(), probe=probe, inputs=inputs_all, preview=False)
    g = graph_of(compile_plan(plan))
    assert g.startswith("[0:1]setpts=PTS-STARTPTS") and "[0:v:0]" not in g
    assert "[0:2]asetpts=PTS-STARTPTS,adelay=2000:all=1,aformat=" in g
    assert "[1:a:0]asetpts=PTS-STARTPTS,aformat=" in g  # voice track
    early = replace(probe, audio=(AudioStreamInfo(2, "aac", 48_000, 2, source_start_ms=-250),))
    plan = build_render_plan(make_snapshot_body(), probe=early, inputs=inputs_all, preview=False)
    assert "[0:2]asetpts=PTS-STARTPTS,atrim=start=0.250,asetpts=PTS-STARTPTS,aformat=" in graph_of(
        compile_plan(plan)
    )


@pytest.mark.requires_ffmpeg
def test_late_source_audio_is_aligned_to_source_time(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    from media_helpers import generate

    ffmpeg, ffprobe = ffmpeg_tools.require()
    generate(
        str(ffmpeg),
        tmp_path / "source.mp4",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=25:duration=3",
        "-itsoffset",
        "1",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=2",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
    )
    probe = probe_media(ffprobe, tmp_path / "source.mp4", plain_run)
    assert probe.audio[0].source_start_ms >= 900
    (tmp_path / "voice.wav").write_bytes(make_media("tone", seconds=3.0))
    plan = build_render_plan(make_snapshot_body(), probe=probe, inputs=make_inputs(), preview=False)
    argv = compile_plan(plan, ffmpeg=ffmpeg)
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    cp = run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=50, cwd=tmp_path)
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")[-2000:]
    out = probe_media(ffprobe, tmp_path / "render.partial.mp4", plain_run)
    assert abs(out.duration_ms - 3_000) <= 100
    assert abs(out.audio[0].source_start_ms) <= 50
    assert out.audio[0].duration_ms is None or abs(out.audio[0].duration_ms - 3_000) <= 100


@pytest.mark.requires_ffmpeg
def test_early_source_audio_preroll_is_trimmed_when_another_stream_starts_first(
    ffmpeg_tools, make_snapshot_body, tmp_path
):
    """Selected audio at 0.5 s, video at 1 s, another audio stream at 0 s.

    The selected track carries a tone only during its 0.5 s pre-roll, so a correct
    render (pre-roll removed) is silent; a timestamp-based trim leaves the tone in.
    """
    import re

    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
    from media_helpers import generate

    ffmpeg, ffprobe = ffmpeg_tools.require()
    generate(
        str(ffmpeg),
        tmp_path / "source.mp4",
        "-itsoffset",
        "1",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=25:duration=2",
        "-itsoffset",
        "0.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=0.5,apad=whole_dur=2.5",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=3",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        "-f",
        "mov",
    )
    probe = probe_media(ffprobe, tmp_path / "source.mp4", plain_run)
    assert -600 <= probe.audio[0].source_start_ms <= -400
    plan = build_render_plan(
        make_snapshot_body(), probe=probe, inputs=make_inputs(voice_track=None), preview=False
    )
    cp = run_cancellable_subprocess(
        compile_plan(plan, ffmpeg=ffmpeg), cancel=CancelToken(), timeout_s=50, cwd=tmp_path
    )
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")[-2000:]
    stats = run_cancellable_subprocess(
        [
            str(ffmpeg),
            "-hide_banner",
            "-nostdin",
            "-i",
            str(tmp_path / "render.partial.mp4"),
            "-map",
            "0:a",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        cancel=CancelToken(),
        timeout_s=30,
    ).stderr.decode("utf-8", "replace")
    max_volume = float(re.search(r"max_volume: (-?[0-9.]+|-inf) dB", stats).group(1))
    assert max_volume < -40, stats[-800:]


def _tracking_mask(count: int) -> Mask:
    """A caption-tracking blur mask: one keyframe per caption, as OCR produces them."""
    return Mask.model_validate(
        {
            "id": new_id(),
            "rect": {"x": 0.05, "y": 0.6, "width": 0.9, "height": 0.1},
            "mode": "blur",
            "blur_radius": 24,
            "keyframes": [
                {
                    "start_ms": 30 * i,
                    "end_ms": 30 * i + 30,
                    "rect": {"x": 0.05, "y": 0.55 + (i % 4) * 0.08, "width": 0.9, "height": 0.07},
                }
                for i in range(count)
            ],
        }
    )


def test_many_blur_masks_branch_from_one_split(make_snapshot_body, inputs_all):
    """Each blur used to split the previous blur's output; FFmpeg's cost grew exponentially
    with depth (32 masks never produced a frame). Blur regions now all branch from one split."""
    spec = default_render_spec_value().model_copy(update={"masks": [_tracking_mask(40)]})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec), probe=make_probe(), inputs=inputs_all, preview=False
    )
    g = graph_of(compile_plan(plan))
    assert g.count("split=") == 1 and "split=41" in g
    assert g.count("gblur") == 40 and g.count("overlay=") >= 40
    # Keyframes without a glyph height get 0.5 s more at each end, but never into the next
    # caption's, whose own cover is on by then.
    assert "enable='gte(t,0.000)*lt(t,0.030)'" in g


@pytest.mark.requires_ffmpeg
def test_many_blur_masks_render_quickly_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path
):
    import time

    spec = default_render_spec_value().model_copy(update={"masks": [_tracking_mask(62)]})
    body = make_snapshot_body(render_spec=spec, segments=[segment(0, 0, 900, "Xin chào")])
    started = time.monotonic()
    plan, result = _run_render(ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media)
    assert time.monotonic() - started < 60
    assert abs(result.duration_ms - plan.expected_duration_ms) <= 200


def test_caption_keyframes_get_a_margin_but_static_masks_do_not(make_snapshot_body):
    """OCR boxes hug the glyphs; without a margin the blur leaves the strokes' edges visible."""
    tracked = Mask.model_validate(
        {
            "id": new_id(),
            "rect": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8},
            "mode": "blur",
            "blur_radius": 12,
            "keyframes": [
                {
                    "start_ms": 0,
                    "end_ms": 1000,
                    "rect": {"x": 0.4, "y": 0.5, "width": 0.2, "height": 0.1},
                }
            ],
        }
    )
    static = Mask(
        id=new_id(),
        rect=NormalizedRect(x=0.0, y=0.0, width=0.1, height=0.1),
        mode="blur",
        blur_radius=4,
    )
    spec = default_render_spec_value().model_copy(update={"masks": [tracked, static]})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec),
        probe=make_probe(1000, 1000),
        inputs=make_inputs(),
        preview=False,
    )
    rects = [s.rect for s in plan.video_steps if isinstance(s, MaskStep)]
    caption, logo = rects
    # 0.2 x 0.1 caption box grows on every side, keeping its centre (500, 550).
    assert caption.w > 200 and caption.h > 100
    assert (
        abs((caption.x + caption.w / 2) - 500) <= 1 and abs((caption.y + caption.h / 2) - 550) <= 1
    )
    assert logo == PixelRect(0, 0, 100, 100)


def test_old_caption_blur_gets_one_sample_either_side_not_the_line_span(make_snapshot_body):
    """A keyframe without a measured glyph height (saved before, or timed by the lines) gets
    one OCR sample (0.5 s) either side. The blur is no longer stretched to the Vietnamese line's
    span: that line has its own outline."""
    tracked = Mask.model_validate(
        {
            "id": new_id(),
            "rect": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8},
            "mode": "blur",
            "blur_radius": 12,
            "keyframes": [
                {
                    "start_ms": 43000,
                    "end_ms": 45000,
                    "rect": {"x": 0.3, "y": 0.7, "width": 0.4, "height": 0.04},
                },
                {
                    "start_ms": 46500,
                    "end_ms": 50500,
                    "rect": {"x": 0.3, "y": 0.7, "width": 0.4, "height": 0.04},
                },
            ],
        }
    )
    spec = default_render_spec_value().model_copy(update={"masks": [tracked]})
    body = make_snapshot_body(
        render_spec=spec,
        segments=[segment(0, 42000, 44990, "Nhìn bánh mì"), segment(1, 46000, 49830, "Xong")],
    )
    plan = build_render_plan(
        body, probe=make_probe(duration_ms=60_000), inputs=make_inputs(), preview=False
    )
    windows = [(s.start_ms, s.end_ms) for s in plan.video_steps if isinstance(s, MaskStep)]
    assert windows == [(42500, 45500), (46000, 51000)]


def test_subtitle_region_blur_is_one_rect_on_while_captions_or_lines_show(make_snapshot_body):
    region = NormalizedRect(x=0.05, y=0.66, width=0.9, height=0.1)
    cover = Mask.model_validate(
        {
            "id": new_id(),
            "rect": region.model_dump(),
            "mode": "blur",
            "blur_radius": 24,
            "keyframes": [
                {"start_ms": 1000, "end_ms": 2000, "rect": region.model_dump()},
                {"start_ms": 2500, "end_ms": 4000, "rect": region.model_dump()},
                {"start_ms": 8000, "end_ms": 9000, "rect": region.model_dump()},
            ],
        }
    )
    spec = default_render_spec_value().model_copy(
        update={"subtitle_box": region, "subtitle_box_mask_id": cover.id, "masks": [cover]}
    )
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec),
        probe=make_probe(1000, 1000),
        inputs=make_inputs(),
        preview=False,
    )
    steps = [s for s in plan.video_steps if isinstance(s, MaskStep)]
    # Keyframes saved before covers were tight carry the region as their rect: each is on one
    # sample either side, windows that touch are merged, and the region is used as it is.
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 4500), (7500, 9500)]
    assert {s.rect for s in steps} == {PixelRect(50, 660, 900, 100)}


def test_the_cover_follows_each_caption(make_snapshot_body):
    region = NormalizedRect(x=0.05, y=0.66, width=0.9, height=0.1)
    cover = Mask.model_validate(
        {
            "id": new_id(),
            "rect": region.model_dump(),
            "mode": "blur",
            "blur_radius": 24,
            "keyframes": [
                {"start_ms": 1000, "end_ms": 2000, "rect": region.model_dump()},
            ],
            "captions": [
                {
                    "start_ms": 1000,
                    "end_ms": 2000,
                    "rect": {"x": 0.3, "y": 0.7, "width": 0.4, "height": 0.04},
                },
                {
                    "start_ms": 5000,
                    "end_ms": 6000,
                    "rect": {"x": 0.3, "y": 0.2, "width": 0.4, "height": 0.04},
                },
            ],
        }
    )
    spec = default_render_spec_value().model_copy(
        update={"subtitle_box": region, "subtitle_box_mask_id": cover.id, "masks": [cover]}
    )

    def covers(spec):
        plan = build_render_plan(
            make_snapshot_body(render_spec=spec),
            probe=make_probe(1000, 1000),
            inputs=make_inputs(),
            preview=False,
        )
        return [s for s in plan.video_steps if isinstance(s, MaskStep)]

    (box,) = covers(spec)  # "main": the box only
    assert box.rect == PixelRect(50, 660, 900, 100)
    first, other = covers(spec.model_copy(update={"subtitle_cover": "follow"}))
    assert first.rect.h < 80 and 660 < first.rect.y < 700
    assert (other.start_ms, other.end_ms) == (4500, 6500)
    assert other.rect.h < 80 and other.rect.y < 200
    assert other.rect.y + other.rect.h > 240


def test_subtitle_cover_expands_for_long_vietnamese_line(make_snapshot_body):
    """The blur follows the rendered Vietnamese width, not only the OCR glyph box."""
    mask = Mask.model_validate({
        "id": new_id(),
        "rect": {"x": 0.25, "y": 0.7, "width": 0.5, "height": 0.08},
        "mode": "blur", "blur_radius": 20,
    })
    spec = default_render_spec_value().model_copy(update={
        "subtitle_box": mask.rect,
        "subtitle_box_mask_id": mask.id,
        "masks": [mask],
    })
    plan = build_render_plan(
        make_snapshot_body(
            render_spec=spec,
            segments=[segment(0, 0, 1000, "Một câu tiếng Việt rất dài cần che hết")],
        ),
        probe=make_probe(1000, 1000), inputs=make_inputs(), preview=False,
    )
    (step,) = [s for s in plan.video_steps if isinstance(s, MaskStep)]
    assert step.rect.w > 500


def _box_cover_spec(keyframes, box=None, **update):
    """A subtitle box (placement) and its blur, timed by OCR caption keyframes: (start, end,
    rect) as saved before covers were tight, or (start, end, rect, glyph height) as OCR saves
    them now."""
    box = box or NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    frames = []
    for start, end, rect, *glyph in keyframes:
        frame = {"start_ms": start, "end_ms": end, "rect": rect.model_dump()}
        if glyph:
            frame["glyph_height"] = glyph[0]
        frames.append(frame)
    mask = Mask.model_validate({
        "id": new_id(), "rect": box.model_dump(), "mode": "blur", "blur_radius": 20,
        "keyframes": frames,
    })
    return default_render_spec_value().model_copy(
        update={"subtitle_box": box, "subtitle_box_mask_id": mask.id, "masks": [mask], **update}
    )


def _covers(make_snapshot_body, spec, segments=(), duration_ms=10_000):
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec, segments=list(segments)),
        probe=make_probe(1000, 1000, duration_ms=duration_ms),
        inputs=make_inputs(),
        preview=False,
    )
    return [s for s in plan.video_steps if isinstance(s, MaskStep)]


def test_bare_text_cover_is_as_tall_as_the_chinese_and_as_wide_as_the_vietnamese(make_snapshot_body):
    """Without a background, the blur is the caption's glyphs plus 0.25 glyph height above and
    below (never the 0.08 box nor the Vietnamese line's height), and as wide as the caption or
    the Vietnamese line drawn over it, whichever reaches further."""
    from frameflow.media.render.subtitles import drawn_line_rect

    chinese = NormalizedRect(x=0.4, y=0.82, width=0.2, height=0.03)  # 30 px glyphs
    spec = _box_cover_spec([(1000, 2000, chinese, 0.03), (3000, 4000, chinese, 0.03)])
    long_vi = "Một câu tiếng Việt dài hơn hẳn dòng chữ Trung"
    first, second = _covers(
        make_snapshot_body, spec,
        [segment(0, 1000, 2000, long_vi), segment(1, 3000, 4000, "Ừ")],
    )
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    line = drawn_line_rect(spec.subtitle_box, long_vi, spec.subtitle_style, geometry)
    assert line is not None and line.width > chinese.width + 2 * 0.3 * chinese.height
    assert line.height * 1000 > 45  # the Vietnamese line is taller; the cover is not
    # OCR keyframes already start one sample early: the windows are the keyframes.
    assert [(s.start_ms, s.end_ms) for s in (first, second)] == [(1000, 2000), (3000, 4000)]
    assert first.rect.w == pytest.approx(line.width * 1000, abs=3)
    for step in (first, second):
        assert step.rect.h == pytest.approx(45, abs=2)
        assert step.rect.y == pytest.approx(812.5, abs=1)
    # A short Vietnamese line: the caption padded by 0.3 x 30 px each side.
    assert second.rect.w == pytest.approx(218, abs=2)
    assert abs((second.rect.x + second.rect.w / 2) - 500) <= 2


def _ass_boxes(ass):
    """(start, end, left, top, right, bottom) of each hand-drawn background box in the script."""
    import re

    boxes = []
    for line in ass.splitlines():
        found = re.match(
            r"Dialogue: \d+,([0-9:.]+),([0-9:.]+),.*\\pos\((-?\d+),(-?\d+)\)\\p1.*?}(m .*)$", line
        )
        if not found:
            continue
        start, end, left, top, path = found.groups()
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path)]
        xs, ys = numbers[0::2], numbers[1::2]
        boxes.append((start, end, int(left), int(top), int(left) + max(xs), int(top) + max(ys)))
    return boxes


@pytest.mark.parametrize("shape", ["square", "rounded"])
def test_a_background_box_holds_the_caption_it_replaces_and_the_blur_stays_inside(
    make_snapshot_body, shape
):
    """With a background, the line's box is the cover: grown just enough to hold the caption's
    glyphs (and the even-pixel blur under them), and the blur never shows around it."""
    from frameflow.media.render.subtitles import place_subtitles

    chinese = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.03)
    spec = _box_cover_spec([(1000, 2000, chinese, 0.025)])
    spec = spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(
        update={"background_rgba": "#000000CC", "background_shape": shape}
    )})
    lines = [segment(0, 1000, 2000, "Ừ")]
    (blur,) = _covers(make_snapshot_body, spec, lines)
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    (box,) = _ass_boxes(place_subtitles(lines, spec, geometry))
    _, _, left, top, right, bottom = box
    # The blur is the caption padded (0.3 / 0.25 glyph height), not the Vietnamese line's width.
    assert blur.rect.w == pytest.approx(400 + 2 * 7.5, abs=3)
    assert blur.rect.h == pytest.approx(30 + 2 * 6.25, abs=3)
    # Even-aligned as FFmpeg draws it, the blur is inside the box.
    x0, y0 = blur.rect.x - blur.rect.x % 2, blur.rect.y - blur.rect.y % 2
    x1 = blur.rect.x + blur.rect.w + (blur.rect.x + blur.rect.w) % 2
    y1 = blur.rect.y + blur.rect.h + (blur.rect.y + blur.rect.h) % 2
    assert left <= x0 and top <= y0 and x1 <= right and y1 <= bottom
    # ... and the box is no larger than the caption, the short line and the corners need.
    assert right - left <= (x1 - x0) + 2 * 16
    assert bottom - top == pytest.approx(48 + 2 * 10, abs=1)  # one line with its padding


def test_unplaced_caption_under_a_background_box_is_blurred_only_under_the_box(make_snapshot_body):
    """An old keyframe whose caption's place could not be recovered repeats the wide box. Under
    a line with a background, its blur is cut to the line's box, not the frame-wide band."""
    from frameflow.media.render.subtitles import drawn_line_rect

    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    spec = _box_cover_spec([(1000, 2000, box)], box=box)
    spec = spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(
        update={"background_rgba": "#000000CC"}
    )})
    lines = [segment(0, 1000, 2000, "Xin chào các bạn")]
    (blur,) = _covers(make_snapshot_body, spec, lines)
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    line = drawn_line_rect(box, "Xin chào các bạn", spec.subtitle_style, geometry)
    assert line is not None
    assert blur.rect.w == pytest.approx(line.width * 1000, abs=2) and blur.rect.w < 600
    # Bare text keeps the old cover: the box itself.
    bare = _box_cover_spec([(1000, 2000, box)], box=box)
    (wide,) = _covers(make_snapshot_body, bare, lines)
    assert wide.rect.w == 900


def _boxed(spec):
    return spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(
        update={"background_rgba": "#000000CC"}
    )})


@pytest.mark.parametrize("user_set", [False, True])
def test_box_without_keyframes_under_a_background_blurs_only_under_each_line(
    make_snapshot_body, user_set
):
    """Under a line with a background, a box without caption positions (automatic or drawn by
    the user) is never blurred whole: around each line (0.5 s either side), only the part of
    the box the line's background hides."""
    from frameflow.media.render.subtitles import drawn_line_rect

    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    spec = _boxed(_box_cover_spec([], box=box, subtitle_box_user_set=user_set))
    lines = [segment(0, 1000, 2000, "Ừ"), segment(1, 5000, 6000, "Một câu dài hơn một chút")]
    steps = _covers(make_snapshot_body, spec, lines)
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    widths = [drawn_line_rect(box, s.translated_text, spec.subtitle_style, geometry).width for s in lines]
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 2500), (4500, 6500)]
    assert [s.rect.w for s in steps] == [pytest.approx(w * 1000, abs=2) for w in widths]
    assert all(s.rect.w < 900 for s in steps)


def test_a_merged_span_is_cut_to_the_line_on_screen_not_all_its_lines(make_snapshot_body):
    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    spec = _boxed(_box_cover_spec([], box=box))
    short, long = segment(0, 1000, 2000, "Ừ"), segment(1, 2200, 3000, "Một câu dài hơn hẳn câu trước")
    steps = _covers(make_snapshot_body, spec, [short, long])
    # The two lines' windows overlap: one span, but each moment is cut to the line shown then
    # (before and after a line, the nearest one's box).
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 2100), (2100, 3500)]  # split mid-gap
    assert steps[0].rect.w < 100 and steps[1].rect.w > 300


def test_an_unplaced_caption_with_no_line_gets_a_caption_sized_band(make_snapshot_body):
    """A keyframe whose caption's place is unknown and with no line over it: a band the size of
    the known captions, in the middle of the box, not the whole box."""
    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    known = NormalizedRect(x=0.4, y=0.82, width=0.2, height=0.03)
    spec = _boxed(_box_cover_spec([(1000, 2000, known, 0.03), (4000, 5000, box)], box=box))
    steps = _covers(make_snapshot_body, spec)
    band = [s for s in steps if s.start_ms >= 3500]
    assert band and all(s.rect.w == pytest.approx(218, abs=2) for s in band)
    assert all(abs((s.rect.x + s.rect.w / 2) - 500) <= 2 for s in band)


def test_a_wide_followed_caption_still_gets_a_box_that_holds_it():
    from frameflow.domain.render import Mask
    from frameflow.media.render.subtitles import place_subtitles

    box = NormalizedRect(x=0.0, y=0.78, width=1.0, height=0.08)
    wide = NormalizedRect(x=0.02, y=0.8, width=0.96, height=0.04)
    mask = Mask.model_validate({
        "id": new_id(), "rect": box.model_dump(), "mode": "blur", "blur_radius": 20,
        "captions": [{"start_ms": 1000, "end_ms": 2000, "rect": wide.model_dump()}],
    })
    spec = _boxed(default_render_spec_value().model_copy(update={
        "subtitle_box": box, "subtitle_box_mask_id": mask.id, "masks": [mask], "subtitle_cover": "follow",
    }))
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    boxes = _ass_boxes(place_subtitles([segment(0, 1000, 2000, "Ừ")], spec, geometry))
    assert boxes and all(left <= 20 and right >= 980 for _, _, left, _, right, _ in boxes)


def _secs(clock):
    h, m, rest = clock.split(":")
    return round((int(h) * 3600 + int(m) * 60 + float(rest)) * 1000)


def _held_everywhere(steps, boxes):
    """Every blur step, at every moment it is on, inside some box shown then (even-aligned)."""
    for step in steps:
        x0, y0 = step.rect.x - step.rect.x % 2, step.rect.y - step.rect.y % 2
        x1 = step.rect.x + step.rect.w + (step.rect.x + step.rect.w) % 2
        y1 = step.rect.y + step.rect.h + (step.rect.y + step.rect.h) % 2
        for t in range(step.start_ms, step.end_ms, 10):
            if not any(
                _secs(a) <= t < _secs(b) and left <= x0 and top <= y0 and x1 <= right and y1 <= bottom
                for a, b, left, top, right, bottom in boxes
            ):
                return False
    return True


@pytest.mark.parametrize("keyframes", [False, True])
def test_under_a_background_every_unplaced_blur_has_its_box_around_it(make_snapshot_body, keyframes):
    """Before and after a line, and between lines, the blur of a caption whose place is unknown
    is held by a box of the same time and shape: no blur is ever seen without its box."""
    from frameflow.media.render.subtitles import place_subtitles

    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    frames = [(800, 4200, box)] if keyframes else []
    spec = _boxed(_box_cover_spec(frames, box=box))
    lines = [segment(0, 1000, 2000, "Ừ"), segment(1, 2600, 3500, "Một câu dài hơn hẳn")]
    steps = _covers(make_snapshot_body, spec, lines)
    assert steps and min(s.start_ms for s in steps) < 1000 and max(s.end_ms for s in steps) > 3500
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    boxes = _ass_boxes(place_subtitles(lines, spec, geometry))
    assert _held_everywhere(steps, boxes)


def test_an_unplaced_caption_with_no_line_gets_a_box_of_its_own(make_snapshot_body):
    from frameflow.media.render.subtitles import place_subtitles

    box = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    known = NormalizedRect(x=0.4, y=0.82, width=0.2, height=0.03)
    spec = _boxed(_box_cover_spec([(1000, 2000, known, 0.03), (4000, 5000, box)], box=box))
    lines = [segment(0, 1000, 2000, "Ừ")]
    steps = _covers(make_snapshot_body, spec, lines)
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    boxes = _ass_boxes(place_subtitles(lines, spec, geometry))
    assert any(_secs(a) <= 3500 and _secs(b) >= 5500 for a, b, *_ in boxes)  # the band's own box
    assert _held_everywhere(steps, boxes)


def test_a_square_background_drawn_by_hand_keeps_square_corners():
    from frameflow.media.render.subtitles import place_subtitles

    chinese = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.03)
    spec = _box_cover_spec([(1000, 2000, chinese, 0.025)])
    spec = spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(
        update={"background_rgba": "#000000CC", "background_shape": "square"}
    )})
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    ass = place_subtitles([segment(0, 1000, 2000, "Ừ")], spec, geometry)
    drawings = [line for line in ass.splitlines() if "\\p1" in line]
    assert drawings and not any(" b " in line for line in drawings)


def test_a_box_without_keyframes_cuts_to_the_line_where_the_box_places_it(make_snapshot_body):
    """The line is drawn in the subtitle box; the blur follows it there, even when the box and
    its cover's rect differ."""
    from frameflow.media.render.subtitles import drawn_line_rect

    cover = NormalizedRect(x=0.05, y=0.795, width=0.9, height=0.08)
    placed = NormalizedRect(x=0.0, y=0.795, width=0.5, height=0.08)
    spec = _boxed(_box_cover_spec([], box=cover)).model_copy(update={"subtitle_box": placed})
    (step,) = _covers(make_snapshot_body, spec, [segment(0, 1000, 2000, "Xin chào")])
    geometry = resolve_render_geometry(1000, 1000, spec.transform, preview=False)
    line = drawn_line_rect(placed, "Xin chào", spec.subtitle_style, geometry)
    assert abs((step.rect.x + step.rect.w / 2) - (line.x + line.width / 2) * 1000) <= 2


def test_old_extraction_uses_detected_caption_rects_in_render(make_snapshot_body):
    """Extraction bounds remain usable when older saves lack glyph heights."""
    from frameflow.media.extraction.cover import main_region_keyframes

    tight = NormalizedRect(x=0.4, y=0.82, width=0.2, height=0.03)
    found = main_region_keyframes(
        (
            MaskKeyframe(start_ms=1000, end_ms=2000, rect=tight),
            MaskKeyframe(start_ms=4000, end_ms=5000, rect=tight),
        )
    )
    assert found is not None
    region, timed = found
    spec = _box_cover_spec([(k.start_ms, k.end_ms, k.rect) for k in timed], box=region)
    steps = _covers(make_snapshot_body, spec)
    assert region.width >= 0.9 and region.height >= 0.08
    # Each caption's own rect, padded by its box height (no glyph height was measured).
    assert len({s.rect for s in steps}) == 1
    assert steps[0].rect.w == pytest.approx(218, abs=2) and steps[0].rect.h == pytest.approx(45, abs=2)
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 2500), (3500, 5500)]


def test_two_line_caption_is_padded_by_one_lines_glyph_height(make_snapshot_body):
    two_lines = NormalizedRect(x=0.4, y=0.76, width=0.2, height=0.07)
    (step,) = _covers(make_snapshot_body, _box_cover_spec([(1000, 2000, two_lines, 0.03)]))
    assert step.rect.h == pytest.approx(70 + 2 * 7.5, abs=2)
    assert step.rect.w == pytest.approx(200 + 2 * 9, abs=2)


def test_cover_stays_on_the_chinese_caption_when_the_box_is_moved(make_snapshot_body):
    """The box only places the Vietnamese line. Drawn elsewhere, that line does not widen the
    cover, which stays on the caption it hides."""
    chinese = NormalizedRect(x=0.4, y=0.82, width=0.2, height=0.03)
    moved = NormalizedRect(x=0.05, y=0.1, width=0.9, height=0.08)
    spec = _box_cover_spec([(1000, 2000, chinese, 0.03)], box=moved, subtitle_box_user_set=True)
    (step,) = _covers(
        make_snapshot_body, spec, [segment(0, 1000, 2000, "Một câu tiếng Việt dài hơn hẳn")]
    )
    assert step.rect.y == pytest.approx(812.5, abs=1)
    assert step.rect.w == pytest.approx(218, abs=2)


def test_cover_rect_is_each_captions_own(make_snapshot_body):
    """Captions at different heights are covered where each is, one after the other in time."""
    low = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.04)
    high = NormalizedRect(x=0.3, y=0.77, width=0.4, height=0.04)
    steps = _covers(
        make_snapshot_body, _box_cover_spec([(500, 2000, low, 0.04), (2000, 3000, high, 0.04)])
    )
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 2000), (2000, 3000)]
    assert steps[0].rect.y > steps[1].rect.y
    assert all(s.rect.h == pytest.approx(60, abs=2) for s in steps)


def test_cover_windows_only_join_when_they_touch(make_snapshot_body):
    rect = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.04)
    steps = _covers(
        make_snapshot_body,
        _box_cover_spec(
            [(500, 2000, rect, 0.04), (2000, 3000, rect, 0.04), (3500, 5000, rect, 0.04)]
        ),
    )
    # 2000 touches 2000: one window; a 0.5 s gap before 3500 is kept.
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 3000), (3500, 5000)]


def test_box_cover_without_caption_keyframes(make_snapshot_body):
    lines = [segment(0, 1000, 2000, "Một"), segment(1, 5000, 6000, "Hai")]
    # An automatic box: on around each line, one sample before and 0.5 s after.
    steps = _covers(make_snapshot_body, _box_cover_spec([]), lines)
    assert [(s.start_ms, s.end_ms) for s in steps] == [(500, 2500), (4500, 6500)]
    # A box the user drew is on the whole time, as is any box without subtitle timing.
    drawn = _box_cover_spec([], subtitle_box_user_set=True)
    assert [(s.start_ms, s.end_ms) for s in _covers(make_snapshot_body, drawn, lines)] == [
        (None, None)
    ]
    assert [(s.start_ms, s.end_ms) for s in _covers(make_snapshot_body, _box_cover_spec([]))] == [
        (None, None)
    ]


def test_cover_measures_the_vietnamese_line_with_the_uploaded_font(make_snapshot_body, tmp_path):
    """The covers measure the line with the font ``place_subtitles`` draws it with."""
    from frameflow.media.render import fonts as bundled_fonts

    chinese = NormalizedRect(x=0.45, y=0.82, width=0.1, height=0.03)
    spec = _box_cover_spec([(1000, 2000, chinese, 0.03)])
    spec = spec.model_copy(update={"subtitle_style": spec.subtitle_style.model_copy(
        update={"font_artifact_id": new_id()}
    )})
    body = make_snapshot_body(
        render_spec=spec, segments=[segment(0, 1000, 2000, "Một câu tiếng Việt dài hơn")]
    )

    def width(font_path):
        plan = build_render_plan(
            body, probe=make_probe(1000, 1000), inputs=make_inputs(), preview=False,
            subtitle_font_path=font_path,
        )
        (step,) = [s for s in plan.video_steps if isinstance(s, MaskStep)]
        return step.rect.w

    real = bundled_fonts.bundled_font_path("Noto Sans", 400)
    assert width(real) != width(None)  # a real font's widths, not the estimate


# --- zoom, trim and added music ---


def spec_with(*, audio=None, **transform_update):
    spec = default_render_spec_value()
    return spec.model_copy(
        update={
            "transform": transform(**transform_update),
            "audio": spec.audio.model_copy(update=audio or {}),
        }
    )


def test_zoom_in_shows_the_middle_of_the_crop_and_keeps_the_output_size():
    plain = resolve_render_geometry(1920, 1080, transform())
    zoomed = resolve_render_geometry(1920, 1080, transform(zoom=2.0))
    assert (zoomed.output_width, zoomed.output_height) == (plain.output_width, plain.output_height)
    assert (zoomed.crop_x, zoomed.crop_y, zoomed.crop_width, zoomed.crop_height) == (480, 270, 960, 540)
    assert (zoomed.content_x, zoomed.content_y) == (0, 0)
    assert (zoomed.content_width, zoomed.content_height) == (1920, 1080)


def test_zoom_out_reveals_the_source_around_the_crop_before_black_bars():
    # A 9:16 crop of a wide video has more picture at both sides, none above or below.
    zoomed = resolve_render_geometry(1920, 1080, transform(crop_preset="9:16", zoom=0.5))
    assert (zoomed.output_width, zoomed.output_height) == (608, 1080)
    assert (zoomed.crop_width, zoomed.crop_height) == (1216, 1080)
    assert (zoomed.content_width, zoomed.content_height) == (608, 540)
    assert (zoomed.content_x, zoomed.content_y) == (0, 270)


@pytest.mark.parametrize("zoom", [0.25, 0.4, 0.99, 1.01, 1.37, 2.5, 4.0])
@pytest.mark.parametrize("preset", ["original", "9:16", "16:9", "1:1"])
@pytest.mark.parametrize("size", [(1920, 1080), (720, 1280), (322, 242)])
def test_zoom_geometry_is_even_and_inside_its_bounds(zoom, preset, size):
    g = resolve_render_geometry(*size, transform(crop_preset=preset, zoom=zoom))
    c = PixelRect(g.crop_x, g.crop_y, g.crop_width, g.crop_height)
    assert all(v % 2 == 0 for v in (c.x, c.y, c.w, c.h, g.content_width, g.content_height))
    assert c.x >= 0 and c.y >= 0 and c.w >= 2 and c.h >= 2
    assert c.x + c.w <= size[0] and c.y + c.h <= size[1]
    assert g.content_x >= 0 and g.content_x + g.content_width <= g.output_width
    assert g.content_y >= 0 and g.content_y + g.content_height <= g.output_height


def test_trim_window_never_leaves_the_video():
    assert trim_window(transform(), 10_000) == (0, 10_000)
    assert trim_window(transform(trim_start_ms=2_000, trim_end_ms=6_000), 10_000) == (2_000, 6_000)
    start, end = trim_window(transform(trim_start_ms=50_000, trim_end_ms=60_000), 10_000)
    assert 0 <= start < end <= 10_000


def test_trim_keeps_source_time_until_the_last_step(make_snapshot_body):
    spec = spec_with(speed=2.0, trim_start_ms=2_000, trim_end_ms=6_000)
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec, segments=[segment(0, 0, 3000, "Xin chào")]),
        probe=make_probe(),
        inputs=make_inputs(),
        preview=False,
    )
    graph = graph_of(compile_plan(plan))
    assert plan.expected_duration_ms == 2_000
    assert "trim=start=2.000:end=6.000" in graph
    assert graph.index("trim=start") < graph.index("subtitles=") < graph.index("/2")
    assert "atrim=start=2.000,asetpts=PTS-STARTPTS,atempo=2" in graph


def test_untrimmed_plan_has_no_trim_filter(make_snapshot_body, probe_320x240, inputs_all):
    plan = build_render_plan(
        make_snapshot_body(), probe=probe_320x240, inputs=inputs_all, preview=False
    )
    graph = graph_of(compile_plan(plan))
    assert "trim=start" not in graph and "[music]" not in graph and plan.trim_end_ms is None


def test_preview_minute_starts_where_the_kept_part_starts(make_snapshot_body):
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec_with(trim_start_ms=30_000)),
        probe=make_probe(duration_ms=300_000),
        inputs=make_inputs(),
        preview=True,
    )
    assert (plan.trim_start_ms, plan.trim_end_ms) == (30_000, 90_000)
    assert plan.expected_duration_ms == 60_000


def _timed_mask(windows):
    rect = {"x": 0.1, "y": 0.6, "width": 0.8, "height": 0.1}
    keyframes = [{"start_ms": a, "end_ms": b, "rect": rect} for a, b in windows]
    return Mask.model_validate(
        {"id": new_id(), "rect": rect, "mode": "blur", "blur_radius": 12, "keyframes": keyframes}
    )


def test_blur_runs_only_while_its_cover_is_shown(make_snapshot_body, inputs_all):
    """gblur used to run on every frame for every caption: a 60 s preview took minutes."""
    spec = default_render_spec_value().model_copy(update={"masks": [_tracking_mask(5)]})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec), probe=make_probe(), inputs=inputs_all, preview=False
    )
    g = graph_of(compile_plan(plan))
    blurs = re.findall(r"gblur=sigma=[0-9.]+(:enable='[^']+')?", g)
    shown = re.findall(r"overlay=x=\d+:y=\d+(:enable='[^']+')?", g)
    assert len(blurs) == 5 and all(blurs) and blurs == shown


def test_covers_outside_the_rendered_part_are_dropped(make_snapshot_body):
    # Kept part of the preview: source 30..90 s.
    windows = [(1_000, 5_000), (28_000, 33_000), (60_000, 62_000), (120_000, 125_000)]
    spec = spec_with(trim_start_ms=30_000).model_copy(update={"masks": [_timed_mask(windows)]})
    body = make_snapshot_body(render_spec=spec)
    probe = make_probe(duration_ms=300_000)

    def starts(preview):
        plan = build_render_plan(body, probe=probe, inputs=make_inputs(), preview=preview)
        return [round(s.start_ms / 1000) for s in plan.video_steps if isinstance(s, MaskStep)]

    assert len(starts(True)) == 2 and len(starts(False)) == 3


def test_a_cover_that_is_always_on_is_kept(make_snapshot_body):
    mask = _timed_mask([]).model_copy(update={"keyframes": []})
    spec = default_render_spec_value().model_copy(update={"masks": [mask]})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec), probe=make_probe(duration_ms=300_000),
        inputs=make_inputs(), preview=True,
    )
    assert [s.start_ms for s in plan.video_steps if isinstance(s, MaskStep)] == [None]
    assert "gblur" in graph_of(compile_plan(plan)) and "gblur=sigma=12:enable" not in graph_of(
        compile_plan(plan)
    )


@pytest.mark.requires_ffmpeg
def test_timed_blur_gives_the_same_pixels_as_blurring_every_frame(ffmpeg_tools, make_snapshot_body):
    ffmpeg, _ = ffmpeg_tools.require()
    windows = [(200, 700), (1_500, 1_900), (2_600, 2_900)]
    spec = default_render_spec_value().model_copy(update={"masks": [_timed_mask(windows)]})
    plan = build_render_plan(
        make_snapshot_body(render_spec=spec), probe=make_probe(duration_ms=3_000),
        inputs=make_inputs(), preview=False,
    )
    video = ";".join(
        c for c in graph_of(compile_plan(plan)).split(";") if "[0:a" not in c and "subtitles" not in c
    )
    video = video[: video.index("[vout]") + len("[vout]")]
    always = re.sub(r"(gblur=sigma=[0-9.]+):enable='[^']+'", r"\1", video)
    assert always != video

    def frames(graph):
        source = "testsrc2=s=320x240:r=25:d=3"
        cp = subprocess.run(
            [str(ffmpeg), "-v", "error", "-nostdin", "-f", "lavfi", "-i", source,
             "-filter_complex", graph, "-map", "[vout]", "-f", "framemd5", "-"],
            capture_output=True, text=True, timeout=50, check=True,
        )
        return [line for line in cp.stdout.splitlines() if not line.startswith("#")]

    assert frames(video) == frames(always) and len(frames(video)) == 75


def test_added_music_joins_after_the_speed_change(make_snapshot_body, probe_320x240):
    audio = {"music_artifact_id": new_id(), "music_name": "Nhạc.mp3", "music_volume": 0.4}
    body = make_snapshot_body(render_spec=spec_with(audio=audio, speed=2.0))
    with pytest.raises(ValueError, match="music"):
        build_render_plan(body, probe=probe_320x240, inputs=make_inputs(), preview=False)
    plan = build_render_plan(
        body, probe=probe_320x240, inputs=make_inputs(music="music.m4a"), preview=False
    )
    argv = compile_plan(plan)
    graph = graph_of(argv)
    at = argv.index("music.m4a")
    assert argv[at - 3 : at] == ["-stream_loop", "-1", "-i"]
    assert "volume=0.4" in graph and "Nhạc" not in graph
    assert graph.index("atempo=2") < graph.index("[mix][music]amix")


@pytest.mark.requires_ffmpeg
def test_zoom_trim_speed_and_music_render_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path, monkeypatch
):
    from media_helpers import generate

    ffmpeg, _ = ffmpeg_tools.require()
    # Shorter than the output, so the render also proves the loop.
    generate(
        *(str(ffmpeg), tmp_path / "music.m4a", "-f", "lavfi"),
        *("-i", "sine=frequency=880:duration=0.4", "-c:a", "aac"),
    )
    spec = spec_with(
        audio={"music_artifact_id": new_id(), "music_volume": 1.0},
        zoom=1.5, speed=1.25, trim_start_ms=500, trim_end_ms=1_750,
        crop_preset="1:1", mirror=True,
    )
    make = make_inputs
    monkeypatch.setattr(
        sys.modules[__name__], "make_inputs", lambda **kw: make(music="music.m4a", **kw)
    )
    body = make_snapshot_body(render_spec=spec, segments=[segment(0, 0, 900, "Xin chào")])
    plan, result = _run_render(ffmpeg_tools, tmp_path, body, preview=False, make_media=make_media)
    assert plan.expected_duration_ms == 1_000
    assert abs(result.duration_ms - 1_000) <= 100
    assert (result.video.width, result.video.height) == (240, 240)
    peak = plain_run(
        [
            *(str(ffmpeg), "-hide_banner", "-nostdin", "-ss", "0.7", "-i"),
            *(str(tmp_path / "render.partial.mp4"), "-af", "highpass=f=800,volumedetect"),
            *("-f", "null", "-"),
        ]
    )
    level = float(peak.stderr.decode().split("max_volume:")[1].split("dB")[0])
    assert level > -40  # the looped music is still there past its own length



# --- anchor placement (design 7.6/7.7) ---

LEGACY_IMAGE_GRAPH = (
    "[0:0]setpts=PTS-STARTPTS[v1];[v1]scale=320:240,pad=320:240:0:0:black,setsar=1[v2];"
    "[2:v:0]scale=96:24,format=rgba,colorchannelmixer=aa=0.7[v3];"
    "[v2][v3]overlay=x=16:y=12:eof_action=pass:shortest=1[vout];"
)
LEGACY_TEXT_GRAPH = (
    "[0:0]setpts=PTS-STARTPTS[v1];[v1]scale=320:240,pad=320:240:0:0:black,setsar=1[v2];"
    "[v2]format=yuv444p,split=2[v3][v4];"
    "[v4]crop=256:20:32:204:exact=1,drawtext=textfile=wm-text-0.txt:fontfile=fonts/font-0.ttf"
    ":expansion=none:fontsize=40:x=0:y=0:fontcolor=0xFFFFFF@0.5:borderw=3:bordercolor=0x000000@0.5[v5];"
    "[v3][v5]overlay=x=32:y=204:format=auto:eof_action=pass:shortest=1[vout];"
)
BOTTOM_RIGHT = {"mode": "anchor", "anchor": "bottom_right", "margin_x_pct": 3, "margin_y_pct": 3}
TEXT_METRICS = TextMetrics(advance=100.0, top=-30.0, bottom=10.0)  # box 114x46 at size 40, outline 3


def _image_wm(wm_id=IMAGE_WM, **update):
    values = {
        "id": wm_id,
        "kind": "image",
        "image_artifact_id": new_id(),
        "rect": NormalizedRect(x=0.05, y=0.05, width=0.3, height=0.1),
        "opacity": 0.7,
    }
    return Watermark(**{**values, **update})


def _text_wm(wm_id=TEXT_WM, **update):
    values = {
        "id": wm_id,
        "kind": "text",
        "text": "brand",
        "rect": NormalizedRect(x=0.1, y=0.85, width=0.8, height=0.08),
        "opacity": 0.5,
        "font_size_px": 40,
        "outline_px": 3,
    }
    return Watermark(**{**values, **update})


def _plan(make_snapshot_body, probe, watermarks, *, target=None, preview=False, **inputs):
    update = {"watermarks": watermarks}
    if target:
        update["transform"] = transform(target_width=target[0], target_height=target[1])
    body = make_snapshot_body(
        render_spec=default_render_spec_value().model_copy(update=update)
    )
    return build_render_plan(
        body, probe=probe, inputs=make_inputs(**inputs), preview=preview
    )


def _wm_steps(plan):
    return [s for s in plan.video_steps if isinstance(s, (WatermarkImageStep, WatermarkTextStep))]


def _near(rect, x, y, w, h, tol=1):
    return all(abs(a - b) <= tol for a, b in zip(rect, (x, y, w, h), strict=True))


def test_legacy_rect_only_image_argv_is_byte_identical(make_snapshot_body, probe_320x240):
    plan = _plan(make_snapshot_body, probe_320x240, [_image_wm()])
    assert graph_of(compile_plan(plan)).startswith(LEGACY_IMAGE_GRAPH)
    # Sizes handed to the plan do not change a watermark that has no placement.
    sized = _plan(
        make_snapshot_body, probe_320x240, [_image_wm()], watermark_image_sizes={IMAGE_WM: (400, 200)}
    )
    assert graph_of(compile_plan(sized)) == graph_of(compile_plan(plan))


def test_legacy_rect_only_text_argv_is_byte_identical(make_snapshot_body, probe_320x240):
    plan = _plan(make_snapshot_body, probe_320x240, [_text_wm()])
    assert graph_of(compile_plan(plan)).startswith(LEGACY_TEXT_GRAPH)
    measured = _plan(
        make_snapshot_body,
        probe_320x240,
        [_text_wm()],
        watermark_text_metrics={TEXT_WM: TEXT_METRICS},
    )
    assert graph_of(compile_plan(measured)) == graph_of(compile_plan(plan))


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        # width 15% of 1080 = 162, height = 162/2; margin 3% of the frame on each axis
        ((1080, 1920), (885.6, 1781.4, 162.0, 81.0)),
        ((1920, 1080), (1920 - 57.6 - 288.0, 1080 - 32.4 - 144.0, 288.0, 144.0)),
    ],
)
def test_image_placement_lands_at_the_corner_in_both_frames(
    make_snapshot_body, probe_320x240, target, expected
):
    wm = _image_wm(placement={**BOTTOM_RIGHT, "width_pct": 15})
    plan = _plan(
        make_snapshot_body,
        probe_320x240,
        [wm],
        target=target,
        watermark_image_sizes={IMAGE_WM: (400, 200)},
    )
    (step,) = _wm_steps(plan)
    r = step.rect
    assert _near((r.x, r.y, r.w, r.h), *expected)
    assert r.x + r.w <= target[0] and r.y + r.h <= target[1]


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ((1080, 1920), (933.6, 1816.4, 114.0, 46.0)),
        ((1920, 1080), (1748.4, 1001.6, 114.0, 46.0)),
    ],
)
def test_text_placement_lands_at_the_corner_in_both_frames(
    make_snapshot_body, probe_320x240, target, expected
):
    wm = _text_wm(placement={**BOTTOM_RIGHT, "width_pct": 15})
    plan = _plan(
        make_snapshot_body,
        probe_320x240,
        [wm],
        target=target,
        watermark_text_metrics={TEXT_WM: TEXT_METRICS},
    )
    (step,) = _wm_steps(plan)
    r = step.rect
    assert _near((r.x, r.y, r.w, r.h), *expected)
    # drawtext starts at the inset: outline + 0.1 * size, outline.
    assert (step.text_x, step.text_y) == (7, 3)
    assert ":fontsize=40:x=7:y=3:" in graph_of(compile_plan(plan))


def test_same_spec_resolves_different_pixels_per_frame(make_snapshot_body, probe_320x240):
    wm = _text_wm(placement={**BOTTOM_RIGHT, "width_pct": 15})
    kw = {"watermark_text_metrics": {TEXT_WM: TEXT_METRICS}}
    portrait = _wm_steps(_plan(make_snapshot_body, probe_320x240, [wm], target=(1080, 1920), **kw))
    landscape = _wm_steps(_plan(make_snapshot_body, probe_320x240, [wm], target=(1920, 1080), **kw))
    assert portrait[0].rect != landscape[0].rect


def test_image_with_placement_fits_inside_the_rect_and_is_centered(
    make_snapshot_body, probe_320x240
):
    wm = _image_wm(placement={**BOTTOM_RIGHT, "width_pct": 15})
    plan = _plan(
        make_snapshot_body,
        probe_320x240,
        [wm],
        target=(1080, 1920),
        watermark_image_sizes={IMAGE_WM: (400, 200)},
    )
    (step,) = _wm_steps(plan)
    r = step.rect
    g = graph_of(compile_plan(plan))
    assert f"scale={r.w}:{r.h}:force_original_aspect_ratio=decrease,format=rgba," in g
    assert f"overlay=x={r.x}+floor(({r.w}-w)/2):y={r.y}+floor(({r.h}-h)/2):eof_action=pass" in g


def test_image_without_placement_never_uses_aspect_fit(make_snapshot_body, probe_320x240):
    g = graph_of(compile_plan(_plan(make_snapshot_body, probe_320x240, [_image_wm()])))
    assert "force_original_aspect_ratio" not in g and "floor(" not in g


def test_placement_without_known_size_falls_back_to_the_stored_rect(
    make_snapshot_body, probe_320x240
):
    wm = _image_wm(placement={**BOTTOM_RIGHT, "width_pct": 15})
    stored = _plan(make_snapshot_body, probe_320x240, [_image_wm()])
    plan = _plan(make_snapshot_body, probe_320x240, [wm])
    assert _wm_steps(plan)[0].rect == _wm_steps(stored)[0].rect
    text = _plan(make_snapshot_body, probe_320x240, [_text_wm(placement=BOTTOM_RIGHT)])
    assert _wm_steps(text)[0].rect == _wm_steps(
        _plan(make_snapshot_body, probe_320x240, [_text_wm()])
    )[0].rect


def test_placed_watermarks_skip_disabled_and_keep_order(make_snapshot_body, probe_320x240):
    other = new_id()
    marks = [
        _text_wm(placement={**BOTTOM_RIGHT, "anchor": "top_left"}),
        _image_wm(placement={**BOTTOM_RIGHT, "width_pct": 15}),
        _text_wm(other, text="off", enabled=False, placement=BOTTOM_RIGHT),
    ]
    plan = _plan(
        make_snapshot_body,
        probe_320x240,
        marks,
        target=(1080, 1920),
        watermark_image_sizes={IMAGE_WM: (400, 200)},
        watermark_text_metrics={TEXT_WM: TEXT_METRICS, other: TEXT_METRICS},
    )
    kinds = [type(s) for s in _wm_steps(plan)]
    assert kinds == [WatermarkTextStep, WatermarkImageStep]
    assert len(plan.input_args) == 3  # source, voice, the one enabled image


def test_preview_places_in_final_geometry_then_downscales(make_snapshot_body, probe_320x240):
    marks = [
        _text_wm(placement={**BOTTOM_RIGHT, "width_pct": 15}),
        _image_wm(placement={**BOTTOM_RIGHT, "width_pct": 15}),
    ]
    kw = {
        "target": (1080, 1920),
        "watermark_image_sizes": {IMAGE_WM: (400, 200)},
        "watermark_text_metrics": {TEXT_WM: TEXT_METRICS},
    }
    final = _plan(make_snapshot_body, probe_320x240, marks, preview=False, **kw)
    preview = _plan(make_snapshot_body, probe_320x240, marks, preview=True, **kw)
    assert [s.rect for s in _wm_steps(preview)] == [s.rect for s in _wm_steps(final)]
    assert _wm_steps(preview)[0].rect.x > 900  # final 1080-wide geometry, not the 360-wide preview
    g = graph_of(compile_plan(preview))
    assert g.index("drawtext=") < g.index("force_original_aspect_ratio") < g.index("scale=360:640")


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize(
    ("text", "size", "outline", "anchor"),
    [
        ("FrameFlow", 24, None, "top_left"),
        ("Xin chào, Việt Nam!", 48, 3, "bottom_right"),
        ("0123456789 2026", 96, 2, "center"),
        ("Ướ Ệ ẳ gjpqy", 96, 4, "bottom_center"),
        ("Một đoạn văn bản watermark rất dài để thử", 48, 0, "top_right"),
    ],
)
def test_placed_text_lands_inside_its_box_with_real_ffmpeg(
    ffmpeg_tools, make_media, make_snapshot_body, tmp_path, text, size, outline, anchor
):
    """The drawtext metric (design 7.7) against real FFmpeg: the ink sits inside the resolved box."""
    from frameflow.media.render import missing_render_filters
    from frameflow.media.render.fonts import bundled_font_path
    from frameflow.media.render.watermark_measure import measure_drawtext
    from media_helpers import generate
    from PIL import Image

    if "drawtext" in missing_render_filters(ffmpeg_tools):
        pytest.skip("This FFmpeg build lacks drawtext (libfreetype)")
    ffmpeg, ffprobe = ffmpeg_tools.require()
    font = bundled_font_path("Noto Sans")
    (tmp_path / "fonts").mkdir()
    shutil.copyfile(font, tmp_path / "fonts" / "font-0.ttf")
    (tmp_path / "wm-text-0.txt").write_text(text, encoding="utf-8")
    (tmp_path / "voice.wav").write_bytes(make_media("tone", seconds=1.0))
    generate(
        str(ffmpeg), tmp_path / "source.mp4", "-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=1",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
    )  # fmt: skip
    wm = _text_wm(
        text=text,
        font_size_px=size,
        outline_px=outline,
        font_color="#FFFFFFFF",
        outline_color="#FF0000FF",
        opacity=1.0,
        placement={**BOTTOM_RIGHT, "anchor": anchor, "width_pct": 15},
    )
    metrics = measure_drawtext(font, text, size)
    probe = probe_media(ffprobe, tmp_path / "source.mp4", plain_run)
    body = make_snapshot_body(
        render_spec=default_render_spec_value().model_copy(
            update={
                "watermarks": [wm],
                "transform": transform(target_width=1080, target_height=1920),
            }
        ),
        segments=[],
    )
    plan = build_render_plan(
        body,
        probe=probe,
        inputs=make_inputs(watermark_text_metrics={TEXT_WM: metrics}),
        preview=False,
    )
    argv = compile_ffmpeg_argv(
        plan,
        ffmpeg=ffmpeg,
        encoder=X264,
        output=OUT,
        output_name="render.partial.mp4",
        progress_name="progress.txt",
    )
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    cp = run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=50, cwd=tmp_path)
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")[-2000:]
    generate(
        str(ffmpeg), tmp_path / "frame.png", "-i", str(tmp_path / "render.partial.mp4"),
        "-ss", "0.2", "-frames:v", "1",
    )  # fmt: skip
    frame = Image.open(tmp_path / "frame.png").convert("L").point(lambda v: 255 if v > 48 else 0)
    ink = frame.getbbox()
    assert ink is not None, "no text drawn"
    (step,) = _wm_steps(plan)
    r = step.rect
    tol = 2
    left, top, right, bottom = ink
    # Inside the resolved box, on every side.
    assert left >= r.x - tol and top >= r.y - tol, (ink, r)
    assert right <= r.x + r.w + tol and bottom <= r.y + r.h + tol, (ink, r)
    # drawtext puts the tallest glyph's top at y=0 and the border reaches ``outline`` above/below
    # the glyphs, so the ink spans the box vertically; sideways it keeps the 0.1*size padding.
    assert abs(top - r.y) <= tol, (ink, r)
    assert abs(bottom - (r.y + r.h)) <= tol + 1, (ink, r)
    side = 0.2 * size + tol
    assert left - r.x <= side and (r.x + r.w) - right <= side, (ink, r)
    assert (right - left) >= metrics.advance * 0.8


def _lineless_dialogue_spec(keyframes, *, captions=(), kind="dialogue", font_size=40):
    """A main subtitle box whose own cover is off (``captions``: what it follows), and a confirmed
    caption region (``kind``) whose OCR ``keyframes`` (start, end, rect, glyph height) are on,
    as the AI leaves a source once its lines were retimed into the main track."""
    box = NormalizedRect(x=0.0507, y=0.7359, width=0.9, height=0.0898)
    main = Mask.model_validate({
        "id": new_id(), "rect": box.model_dump(), "mode": "blur", "blur_radius": 20, "enabled": False,
        "captions": [
            {"start_ms": a, "end_ms": b, "rect": r.model_dump(), "glyph_height": g} for a, b, r, g in captions
        ],
    })
    region_rect = NormalizedRect(x=0.14, y=0.7336, width=0.72, height=0.0656)
    track = Mask.model_validate({
        "id": new_id(), "rect": region_rect.model_dump(), "mode": "blur", "blur_radius": 20,
        "keyframes": [
            {"start_ms": a, "end_ms": b, "rect": r.model_dump(), "glyph_height": g} for a, b, r, g in keyframes
        ],
    })
    spec = default_render_spec_value()
    return spec.model_copy(update={
        "subtitle_box": box, "subtitle_box_mask_id": main.id, "masks": [main, track],
        "subtitle_cover": "follow",
        "subtitle_regions": [SubtitleRegion(id="track_1", kind=kind, rect=region_rect, mask_id=track.id)],
        "subtitle_style": spec.subtitle_style.model_copy(update={
            "font_family": "Noto Sans", "font_weight": 600, "font_size_px": font_size,
            "background_rgba": "#FFFFFFFF", "background_shape": "rounded",
            "background_radius_px": 12, "primary_color": "#000000FF", "outline_px": 0.0, "shadow_px": 0.0,
        }),
    })


def _lineless_render(make_snapshot_body, spec, lines, duration_ms=70_000):
    from frameflow.media.render.subtitles import place_subtitles

    plan = build_render_plan(
        make_snapshot_body(render_spec=spec, segments=list(lines)),
        probe=make_probe(720, 1280, duration_ms=duration_ms),
        inputs=make_inputs(),
        preview=False,
    )
    steps = [s for s in plan.video_steps if isinstance(s, MaskStep)]
    ass = place_subtitles(lines, spec, resolve_render_geometry(720, 1280, spec.transform, preview=False))
    return steps, ass


def _line_positions(ass):
    import re

    return [
        (int(m.group(1)), int(m.group(2)), m.group(3))
        for m in re.finditer(r"\\an5\\pos\((-?\d+),(-?\d+)\)}([^\n]*)", ass)
    ]


# Rednote 6b1e4d32… (preview a9a5b501…), 4000-6500 ms: 看着小哥就在面前叮叮咣咣地做饭, one wide line.
WIDE_CAPTION = (4000, 6500, NormalizedRect(x=0.1444, y=0.7625, width=0.7097, height=0.0367), 0.028125)


def test_a_dialogue_region_without_lines_is_hidden_by_the_main_lines_box(make_snapshot_body):
    """Follow mode, the main cover switched off and the dialogue region's lines retimed into the
    main track: its caption was neither blurred nor held by the box, so the wide 1-line Chinese
    stuck out 2-8 px each side of the narrow 2-line Vietnamese box. Now the caption is blurred
    (OCR rect + 0.3 glyph height each side) and the box holds that blur, the text in its middle."""
    spec = _lineless_dialogue_spec([WIDE_CAPTION], captions=[WIDE_CAPTION])
    line = segment(0, 4000, 6540, "Ngắm anh đầu bếp lách cách nấu nướng ngay trước mặt.")
    steps, ass = _lineless_render(make_snapshot_body, spec, [line])
    (blur,) = steps
    assert (blur.start_ms, blur.end_ms) == (4000, 6500)
    pad = 0.3 * 0.028125 * 1280  # 10.8 px
    assert blur.rect.x == pytest.approx(0.1444 * 720 - pad, abs=2)
    assert blur.rect.w == pytest.approx(0.7097 * 720 + 2 * pad, abs=3)
    boxes = _ass_boxes(ass)
    assert boxes and _held_everywhere(steps, boxes)
    ((x, y, text),) = _line_positions(ass)
    assert "\\N" in text  # the Vietnamese wraps to two lines, narrower than the Chinese
    (_, _, left, top, right, bottom), = [b for b in boxes if _secs(b[0]) <= 5000 < _secs(b[1])]
    assert abs((left + right) / 2 - x) <= 1 and abs((top + bottom) / 2 - y) <= 1


def test_the_main_box_holds_a_lineless_region_caption_and_its_tight_ocr_samples(make_snapshot_body):
    """No followed captions (the lines stay in the subtitle box): the box still grows over the
    region's caption, before, during and after the line. At 59000-59500 ms OCR missed the
    trailing "……" (a narrower rect); the box holds the wider sample under the same line too, so
    the dots stay hidden (rednote preview 37f42b1d…)."""
    wide = NormalizedRect(x=0.3319, y=0.7328, width=0.3361, height=0.0352)
    tight = NormalizedRect(x=0.3319, y=0.7328, width=0.2458, height=0.0352)
    spec = _lineless_dialogue_spec(
        [
            (0, 3500, NormalizedRect(x=0.1389, y=0.732, width=0.7194, height=0.0352), 0.028125),
            (58500, 59000, wide, 0.0238),
            (59000, 59500, tight, 0.0289),
        ],
        font_size=42,
    )
    lines = [
        segment(0, 80, 3360, "Cặp vợ chồng 30 tuổi về quê nhà bố mẹ chồng mở siêu thị,"),
        segment(1, 58000, 59440, "Trời ơi,"),
        segment(2, 59440, 60880, "tuyết rơi rồi!"),
    ]
    steps, ass = _lineless_render(make_snapshot_body, spec, lines)
    assert [(s.start_ms, s.end_ms) for s in steps] == [(0, 3500), (58500, 59000), (59000, 59500)]
    boxes = _ass_boxes(ass)
    assert _held_everywhere(steps, boxes)
    dots_right = (wide.x + wide.width) * 720
    for a, b, _, _, right, _ in boxes:
        if 58500 <= _secs(a) and _secs(b) <= 59440:
            assert right >= dots_right


@pytest.mark.parametrize("case", ["label", "lined", "hidden"])
def test_only_a_shown_dialogue_region_without_lines_is_covered_this_way(make_snapshot_body, case):
    """A name region keeps its text without a translation; a region with lines of its own is
    covered under them (its own box holds it); a hidden region is not covered."""
    from frameflow.media.render.caption_cover import lined_region_ids, lineless_dialogue_masks

    spec = _lineless_dialogue_spec([WIDE_CAPTION], kind="label" if case == "label" else "dialogue")
    if case == "hidden":
        spec = spec.model_copy(update={
            "subtitle_regions": [spec.subtitle_regions[0].model_copy(update={"enabled": False})]
        })
    line = segment(0, 4000, 6540, "Ngắm anh đầu bếp lách cách nấu nướng ngay trước mặt.")
    if case == "lined":
        line = line.model_copy(update={"region_id": "track_1"})
    assert lineless_dialogue_masks(spec, lined_region_ids([line])) == []
    steps, _ = _lineless_render(make_snapshot_body, spec, [line])
    if case == "lined":
        assert [(s.start_ms, s.end_ms) for s in steps] == [(4000, 6540)]
    else:
        assert steps == []


def test_lineless_region_captions_get_boxes_beside_other_regions_lines_only(make_snapshot_body):
    """Only another region has lines (no main line): the lineless dialogue caption still gets a
    box of its own over its blur; and a lineless keyframe past the video's end blurs nothing (not
    the whole region)."""
    spec = _lineless_dialogue_spec([WIDE_CAPTION])
    other_rect = NormalizedRect(x=0.1, y=0.1, width=0.8, height=0.05)
    other_mask = Mask.model_validate({
        "id": new_id(), "rect": other_rect.model_dump(), "mode": "blur", "blur_radius": 20,
    })
    spec = spec.model_copy(update={
        "masks": [*spec.masks, other_mask],
        "subtitle_regions": [
            *spec.subtitle_regions,
            SubtitleRegion(id="name_1", kind="label", rect=other_rect, mask_id=other_mask.id),
        ],
    })
    name = segment(0, 1000, 2000, "Tên").model_copy(update={"region_id": "name_1"})
    steps, ass = _lineless_render(make_snapshot_body, spec, [name])
    caption = [s for s in steps if s.start_ms == 4000]
    assert caption and _held_everywhere(caption, _ass_boxes(ass))
    late, _ = _lineless_render(make_snapshot_body, _lineless_dialogue_spec([WIDE_CAPTION]), [], duration_ms=3000)
    assert late == []
