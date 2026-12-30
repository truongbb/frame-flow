import threading
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from extraction_fixtures import FakeOcrBackend, TripwireCancel, mode_env
from frameflow.domain.types import NormalizedRect
from frameflow.errors import ErrorCode
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.media.extraction import ocr as ocr_module
from frameflow.media.extraction.backends import OcrResult, UsedModel
from frameflow.media.extraction.caption_tracks import CaptionBand
from frameflow.media.extraction.ocr import (
    OcrSample,
    PixelRect,
    classify_ocr_result,
    merge_ocr_samples,
    preprocess_frame,
    region_to_pixels,
    run_ocr,
    sample_time_ms,
)
from frameflow.media.probe import MediaProbe, VideoStreamInfo, probe_media
from media_fixtures import make_clip
from media_helpers import generate, plain_run

BOTTOM = NormalizedRect(x=0.0, y=0.8, width=1.0, height=0.2)


def test_filtered_brief_text_still_gets_source_cover(ffmpeg_tools, tmp_path):
    class Backend(FakeOcrBackend):
        last_subtitle_bounds = BOTTOM

        def recognize_subtitles(self, image, region):
            return self.recognize(image)

    clip = make_clip(ffmpeg_tools, tmp_path / "brief.mp4", duration_s=2)
    fake = Backend([OcrResult("你好", 0.9)] * 2 + [OcrResult("", None), OcrResult("再见", 0.9)])
    out = run_ocr(mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2, ocr=fake))
    assert [(c.start_ms, c.end_ms) for c in out.cues] == [(0, 1000)]
    # The fake backend measures no glyph height: its keyframes keep the old timing (the render
    # plan adds one sample either side).
    assert [(k.start_ms, k.end_ms) for k in out.subtitle_keyframes] == [(0, 1000), (1500, 2000)]
    assert all(k.glyph_height is None for k in out.subtitle_keyframes)


def test_brief_text_outside_the_dialogue_gets_no_cover_of_its_own(ffmpeg_tools, tmp_path):
    """A poster, or text in the band but much taller than the dialogue, read for one sample is
    not blurred; a dialogue-sized brief reading in the dialogue band still is."""
    dialogue = NormalizedRect(x=0.3, y=0.85, width=0.4, height=0.05)
    poster = NormalizedRect(x=0.05, y=0.1, width=0.3, height=0.1)
    big_in_band = NormalizedRect(x=0.3, y=0.84, width=0.4, height=0.07)  # +40% glyph height
    short_line = NormalizedRect(x=0.35, y=0.85, width=0.3, height=0.05)
    readings = [
        ("你好", dialogue), ("你好", dialogue), ("", None),
        ("海报", poster), ("大字", big_in_band), ("嗯", short_line),
    ]

    class Backend(FakeOcrBackend):
        last_subtitle_bounds = None

        def recognize_subtitles(self, image, region):
            text, bounds = readings.pop(0) if readings else ("", None)
            self.last_subtitle_bounds = bounds
            return OcrResult(text, 0.9 if text else None)

    clip = make_clip(ffmpeg_tools, tmp_path / "strays.mp4", duration_s=3)
    out = run_ocr(mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2, ocr=Backend()))
    assert [(c.start_ms, c.end_ms) for c in out.cues] == [(0, 1000)]
    assert [(k.start_ms, k.end_ms) for k in out.subtitle_keyframes] == [(0, 1000), (2500, 3000)]
    for kept, expected in zip(out.subtitle_keyframes, (dialogue, short_line), strict=True):
        assert kept.rect.model_dump() == pytest.approx(expected.model_dump())


def _keyframes_from(readings, fps):
    """Cover keyframes for one reading per sample: (text, rect, glyph) or "blank"/"unreadable"."""
    from frameflow.media.extraction.ocr import CaptionPosition, cover_keyframes

    samples, positions = [], []
    for i, reading in enumerate(readings):
        t = sample_time_ms(i, fps)
        if reading in ("blank", "unreadable"):
            samples.append(OcrSample(t, reading, "", None if reading == "blank" else 0.2))
            continue
        text, rect, glyph = reading
        samples.append(OcrSample(t, "text", text, 0.9))
        positions.append(CaptionPosition(t, rect, glyph))
    duration = sample_time_ms(len(readings), fps)
    cues = merge_ocr_samples(
        samples, fps=fps, merge_gap_ms=750, duration_ms=duration, min_duration_ms=500
    )
    return cues, cover_keyframes(cues, samples, positions, fps=fps, duration_ms=duration)


LINE = NormalizedRect(x=0.3, y=0.85, width=0.4, height=0.05)


def test_cover_keyframe_starts_one_real_sample_step_early():
    _, at_one_fps = _keyframes_from(["blank", ("你好", LINE, 0.03), ("你好", LINE, 0.03)], fps=1)
    assert [(k.start_ms, k.end_ms) for k in at_one_fps] == [(0, 3000)]  # 1 s lead at 1 fps
    _, at_two_fps = _keyframes_from(["blank", ("你好", LINE, 0.03), ("你好", LINE, 0.03)], fps=2)
    assert [(k.start_ms, k.end_ms) for k in at_two_fps] == [(0, 1500)]
    assert at_two_fps[0].glyph_height == 0.03


def test_unmeasured_keyframes_keep_the_old_timing_and_no_glyph_height():
    """A backend that measures no glyph height: keyframes stay as before (no lead, glyph height
    None), so the render plan and the subtitle region treat them like saved old ones."""
    said = ("你好", LINE, None)
    _, frames = _keyframes_from(["blank", said, said, "blank"], fps=2)
    assert [(k.start_ms, k.end_ms, k.glyph_height) for k in frames] == [(500, 1500, None)]


def test_a_fading_caption_stays_covered_while_it_is_unreadable():
    """Unreadable samples next to a caption are the caption fading in or out: the cover spans
    them, the cue (its text and timing) does not."""
    said = ("你好", LINE, 0.03)
    cues, frames = _keyframes_from(
        ["blank", "blank", "unreadable", said, said, "unreadable", "unreadable", "blank"], fps=2
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(1500, 2500)]
    # From one sample before the first unreadable one (1.0 s) to the sample after the last.
    assert [(k.start_ms, k.end_ms) for k in frames] == [(500, 3500)]


def test_a_brief_two_line_caption_is_covered_like_a_one_line_one():
    two_lines = NormalizedRect(x=0.3, y=0.8, width=0.4, height=0.1)  # twice LINE's height
    said = ("你好", LINE, 0.03)
    _, frames = _keyframes_from(
        [said, said, said, "blank", ("一二\n三四", two_lines, 0.03), "blank"], fps=2
    )
    assert [(k.start_ms, k.end_ms) for k in frames] == [(0, 1500), (1500, 2500)]
    assert frames[1].rect == two_lines and frames[1].glyph_height == 0.03


def test_a_narrator_line_in_bigger_type_inside_the_box_is_covered_with_its_own_glyphs():
    narrator = NormalizedRect(x=0.25, y=0.835, width=0.5, height=0.07)
    said = ("你好", LINE, 0.03)
    told = ("从前有座山", narrator, 0.05)
    _, frames = _keyframes_from([said, said, "blank", told, told, "blank"], fps=2)
    assert [(k.start_ms, k.end_ms, k.glyph_height) for k in frames] == [
        (0, 1000, 0.03),
        (1000, 2500, 0.05),
    ]


def test_region_to_pixels_rounds_outward_and_intersects():
    assert region_to_pixels(
        NormalizedRect(x=0.1, y=0.8, width=0.8, height=0.2), 1920, 1080
    ) == PixelRect(192, 864, 1536, 216)
    assert region_to_pixels(
        NormalizedRect(x=0.333, y=0.5, width=0.334, height=0.5), 100, 100
    ) == PixelRect(33, 50, 34, 50)
    assert region_to_pixels(NormalizedRect(x=0.0, y=0.0, width=1.0, height=1.0), 7, 5) == PixelRect(
        0, 0, 7, 5
    )


def test_sample_time_ms():
    assert [sample_time_ms(i, 3.0) for i in range(4)] == [0, 333, 667, 1000]


def S(t, text, conf=0.9):
    kind = "blank" if text == "" else ("unreadable" if text == "?" else "text")
    return OcrSample(t, kind, text, None if kind == "blank" else conf)


def test_classify_ocr_result():
    assert classify_ocr_result(0, OcrResult(" \n", 0.9)).kind == "blank"
    assert classify_ocr_result(0, OcrResult("你好", 0.3)).kind == "unreadable"
    assert classify_ocr_result(0, OcrResult(" 你好 \n\n 世界", None)) == OcrSample(
        0, "text", "你好\n世界", None
    )


def test_mixed_vietnamese_ocr_removes_chinese_but_keeps_chinese_source():
    assert classify_ocr_result(0, OcrResult("Xin chào 世界\n你好", 0.9)).text == "Xin chào"
    assert classify_ocr_result(0, OcrResult("你好世界", 0.9)).text == "你好世界"
    assert (
        classify_ocr_result(0, OcrResult("今天买了一台 iPhone 手机", 0.9)).text
        == "今天买了一台 iPhone 手机"
    )
    assert classify_ocr_result(0, OcrResult("®", 0.9)).kind == "unreadable"


def test_production_cleanup_drops_half_second_noise_and_preserves_caption_span():
    cues = merge_ocr_samples(
        [
            S(0, "Xin chào"),
            S(500, "Xin chào"),
            S(1000, "nhiễu"),
            S(1500, "Xin chào"),
            S(2000, "Xin chào"),
            S(2500, ""),
            S(3000, "rác"),
        ],
        fps=2,
        merge_gap_ms=300,
        duration_ms=3500,
        min_duration_ms=500,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 2500, "Xin chào")]


def test_temporal_support_keeps_caption_split_by_single_noisy_frame():
    cues = merge_ocr_samples(
        [S(0, "Xin chào"), S(500, "nhiễu"), S(1000, "Xin chào")],
        fps=2,
        merge_gap_ms=300,
        duration_ms=1500,
        min_duration_ms=500,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 1500, "Xin chào")]


@pytest.mark.requires_ffmpeg
def test_geometry_aware_backend_receives_full_display_frames(ffmpeg_tools, tmp_path):
    class MovingCaptionBackend(FakeOcrBackend):
        def recognize_subtitles(self, image, region):
            assert region == BOTTOM
            assert image.shape == (180, 320)
            return self.recognize(image)

    clip = make_clip(ffmpeg_tools, tmp_path / "moving.mp4", duration_s=2, width=320, height=180)
    fake = MovingCaptionBackend([OcrResult("Xin chào", 0.9)] * 4)
    out = run_ocr(
        mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2, ocr=fake, region=BOTTOM)
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in out.cues] == [(0, 2000, "Xin chào")]


def test_merge_equal_text_across_adjacent_samples():
    cues = merge_ocr_samples(
        [S(0, "你好", 0.9), S(500, "你好 ", 0.8), S(1000, "再见", 0.9)],
        fps=2.0,
        merge_gap_ms=750,
        duration_ms=10_000,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [
        (0, 1000, "你好"),
        (1000, 1500, "再见"),
    ]
    assert cues[0].confidence == pytest.approx(0.85)


def test_blank_sample_always_breaks_segment():
    cues = merge_ocr_samples(
        [S(0, "你好"), S(500, ""), S(1000, "你好")], fps=2.0, merge_gap_ms=750, duration_ms=10_000
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 500), (1000, 1500)]


def test_long_sentence_insertion_jitter_stays_one_reviewable_cue():
    partial = "槐花里面我妈还用辣椒油拌了\n下\n简直不要太好吃"
    full = "槐花里面我妈还用辣椒油拌了一\n下\n简直不要太好吃"
    cues = merge_ocr_samples(
        [S(0, partial, 0.994), S(500, full, 0.991), S(1000, full, 0.992)],
        fps=2.0,
        merge_gap_ms=750,
        duration_ms=1500,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 1500, full)]
    assert "ocr_jitter" in cues[0].flags


def test_real_frame_readings_with_missing_and_duplicate_particle_merge_after_row_ordering():
    partial = "槐花里面我妈还用辣椒油拌了 下\n简直不要太好吃"
    full = "槐花里面我妈还用辣椒油拌了一 下\n简直不要太好吃"
    duplicate = "槐花里面我妈还用辣椒油拌了一 一下\n简直不要太好吃"
    cues = merge_ocr_samples(
        [
            S(0, partial, 0.994),
            S(500, full, 0.991),
            S(1000, full, 0.992),
            S(1500, duplicate, 0.987),
        ],
        fps=2,
        merge_gap_ms=750,
        duration_ms=2000,
    )
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 2000, full)]
    assert cues[0].flags == ("ocr_jitter",)


def test_particle_insertion_and_duplication_are_ocr_jitter():
    cues = merge_ocr_samples(
        [
            S(0, "槐花里面我妈还用辣椒油拌了 下\n简直不要太好吃"),
            S(500, "槐花里面我妈还用辣椒油拌了一 下\n简直不要太好吃"),
            S(1000, "槐花里面我妈还用辣椒油拌了一 一下\n简直不要太好吃"),
        ],
        fps=2,
        merge_gap_ms=750,
        duration_ms=1500,
    )
    assert [(cue.start_ms, cue.end_ms) for cue in cues] == [(0, 1500)]
    assert cues[0].flags == ("ocr_jitter",)


def test_reordered_ocr_rows_are_one_reviewable_cue():
    cues = merge_ocr_samples(
        [
            S(0, "是什么馅的\n不知道这个是\n跟拆盲盒一样"),
            S(500, "不知道这个是\n是什么馅的\n跟拆盲盒一样"),
            S(1000, "不知道这个是什么馅的\n跟拆盲盒一样"),
        ],
        fps=2,
        merge_gap_ms=750,
        duration_ms=1500,
    )
    assert [(cue.start_ms, cue.end_ms) for cue in cues] == [(0, 1500)]
    assert cues[0].flags == ("ocr_jitter",)


def test_missing_particle_line_is_same_ocr_sentence():
    cues = merge_ocr_samples(
        [
            S(0, "槐花里面我妈还用辣椒油拌了\n下\n简直不要太好吃"),
            S(500, "槐花里面我妈还用辣椒油拌了一\n简直不要太好吃"),
            S(1000, "槐花里面我妈还用辣椒油拌了一下\n简直不要太好吃"),
        ],
        fps=2,
        merge_gap_ms=750,
        duration_ms=1500,
    )
    assert [(cue.start_ms, cue.end_ms) for cue in cues] == [(0, 1500)]
    assert cues[0].flags == ("ocr_jitter",)


@pytest.mark.parametrize(
    "first,second",
    [
        ("这一份总共要付100元人民币", "这一份总共要付1000元人民币"),
        ("这个东西里面真的非常的好吃", "这个东西里面真的非常的不好吃"),
        ("今天我在这里买了一斤的苹果", "今天我在这里买了斤的苹果"),
        ("这是一道非常非常好吃的菜呀", "这是一道非常非常难吃的菜呀"),
        ("你好", "你真好"),
    ],
)
def test_jitter_merge_preserves_numbers_negation_substitutions_and_short_changes(first, second):
    cues = merge_ocr_samples(
        [S(0, first), S(500, second)], fps=2, merge_gap_ms=750, duration_ms=1000
    )
    assert len(cues) == 2


def _merged(*readings: tuple[int, int, str]) -> list[tuple[int, int, str]]:
    """Merge captions given as (start, end, text), sampled at 2 fps as extraction does."""
    samples = [S(t, text) for start, end, text in readings for t in range(start, end, 500)]
    cues = merge_ocr_samples(
        samples, fps=2, merge_gap_ms=300, duration_ms=60_000, min_duration_ms=500
    )
    return [(cue.start_ms, cue.end_ms, cue.text) for cue in cues]


def test_a_lookalike_character_does_not_repeat_the_caption():
    title, misread = "欢迎收看03年女孩在\n农村的日常Vlog", "欢迎收看03年女孩在\n农村的目常Vlog"
    assert _merged((0, 2000, title), (2000, 3000, misread), (3000, 4500, title)) == [
        (0, 4500, title)
    ]


def test_a_dropped_yi_in_yizhi_is_not_a_changed_number():
    dropped = "最近有点懒\n直都是磨蹭到9点多才下来"
    full = "最近有点懒\n一直都是磨蹭到9点多才下来"
    assert _merged((8500, 9500, dropped), (9500, 11000, full)) == [(8500, 11000, full)]


@pytest.mark.parametrize(
    "first,second",
    [
        ("我今天买了2斤苹果", "我今天买了3斤苹果"),
        ("我今天去北京旅游", "我明天去北京旅游"),
        ("士气", "土气"),
        ("我今天在超市一共买了十一样东西", "我今天在超市一共买了十样东西"),
        ("他今天在院子里一共跳了十一下绳子", "他今天在院子里一共跳了十下绳子"),
        ("There is no food on the table today", "There is food on the table today"),
        ("我今天买了两斤苹果", "我今天买了三斤苹果"),
        ("你说他今天会来吗", "你说她今晚会来吗"),
        ("这个东西不好吃吗", "这个东西很好吃吗"),
    ],
)
def test_captions_that_really_change_and_return_stay_apart(first, second):
    assert len(_merged((0, 2000, first), (2000, 3000, second), (3000, 5000, first))) == 3


def test_jitter_does_not_chain_drift_into_a_new_sentence():
    base = "abcdefghijklmnopqrstuvwxABCDEFGHIJKLMNOP"
    cues = merge_ocr_samples(
        [S(0, base), S(500, base + "p"), S(1000, base + "pq"), S(1500, base + "pqr")],
        fps=2,
        merge_gap_ms=750,
        duration_ms=2000,
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 1500), (1500, 2000)]


def test_unreadable_samples_bridged_within_merge_gap():
    cues = merge_ocr_samples(
        [S(0, "你好"), S(500, "?", 0.2), S(1000, "你好")],
        fps=2.0,
        merge_gap_ms=750,
        duration_ms=10_000,
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 1500)]


def test_unreadable_run_longer_than_gap_splits():
    cues = merge_ocr_samples(
        [S(0, "你好"), S(500, "?", 0.2), S(1000, "?", 0.2), S(1500, "你好")],
        fps=2.0,
        merge_gap_ms=750,
        duration_ms=10_000,
    )
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 500), (1500, 2000)]


def test_last_segment_clipped_to_duration():
    cues = merge_ocr_samples([S(4500, "x")], fps=2.0, merge_gap_ms=750, duration_ms=4800)
    assert [(c.start_ms, c.end_ms) for c in cues] == [(4500, 4800)]
    assert merge_ocr_samples([S(5000, "x")], fps=2.0, merge_gap_ms=750, duration_ms=5000) == []


def test_preprocess_frame_gray_upscaled_contrast():
    rng = np.random.default_rng(1)
    image = (120 + rng.integers(0, 8, (20, 200, 3))).astype(np.uint8)
    out = preprocess_frame(image)
    assert out.ndim == 2 and out.shape == (64, 640)
    assert out.std() > image.mean(axis=2).std()


@pytest.mark.requires_ffmpeg
def test_ocr_mode_samples_region_of_real_clip(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "o.mp4", duration_s=2.0, width=320, height=180)
    fake = FakeOcrBackend(
        [OcrResult("你好", 0.9)] * 2 + [OcrResult("", None), OcrResult("再见", 0.9)]
    )
    out = run_ocr(
        mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2.0, ocr=fake, region=BOTTOM)
    )
    assert len(fake.shapes) == 4 and fake.shapes[0] == (64, 320 * 64 // 36)
    assert fake.raw_shapes[0] == (36, 320)
    assert out.status == "complete" and out.models == (fake.used,)
    assert [(c.start_ms, c.end_ms, c.text) for c in out.cues] == [
        (0, 1000, "你好"),
    ]


@pytest.mark.requires_ffmpeg
def test_ocr_region_on_rotated_source_uses_display_frame(ffmpeg_tools, tmp_path):
    clip = make_clip(
        ffmpeg_tools, tmp_path / "r.mp4", duration_s=1.0, width=320, height=180, rotate=90
    )
    fake = FakeOcrBackend([OcrResult("", None)])
    out = run_ocr(
        mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2.0, ocr=fake, region=BOTTOM)
    )
    assert fake.raw_shapes[0] == (64, 180)  # crop of the upright 180x320 frame, not 36x320
    assert out.status == "no_content" and out.warnings == ("no_text_found",)


@pytest.mark.requires_ffmpeg
def test_ocr_maps_selected_video_stream_not_first(ffmpeg_tools, tmp_path):
    clip = tmp_path / "two.mkv"
    generate(
        str(ffmpeg_tools.ffmpeg),
        clip,
        "-f",
        "lavfi",
        "-i",
        "color=c=red:size=64x64:rate=1:duration=2",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=25:duration=2",
        "-map",
        "0:v",
        "-map",
        "1:v",
        "-c:v",
        "mpeg4",
    )
    probe = probe_media(ffmpeg_tools.ffprobe, clip, run=plain_run)
    real = VideoStreamInfo(
        index=1,
        codec_name="mpeg4",
        pix_fmt="yuv420p",
        width=320,
        height=240,
        rotation=0,
        frame_rate=25.0,
    )
    probe = replace(probe, video=real)
    argvs = []

    def recording_run(argv, **kw):
        argvs.append(argv)
        return plain_run(argv, **kw)

    fake = FakeOcrBackend([OcrResult("", None)])
    run_ocr(
        mode_env(
            ffmpeg_tools,
            clip,
            tmp_path,
            probe=probe,
            run=recording_run,
            mode="ocr",
            sample_fps=2.0,
            ocr=fake,
            region=BOTTOM,
        )
    )
    assert argvs[0][argvs[0].index("-map") + 1] == "0:1"
    assert fake.raw_shapes[0] == (48, 320)
    frames = sorted((tmp_path / "ocr_frames").glob("*.png"))
    first, last = cv2.imread(str(frames[0])), cv2.imread(str(frames[-1]))
    assert not np.array_equal(first, last)  # moving testsrc2, not the static first stream


def test_ocr_without_video_is_unsupported(tmp_path):
    probe = MediaProbe(
        format_names=("wav",), duration_ms=1000, video=None, audio=(), subtitle_stream_count=0
    )
    out = run_ocr(mode_env(None, tmp_path / "a.wav", tmp_path, probe=probe, ocr=FakeOcrBackend()))
    assert (out.status, out.error_code) == ("unsupported", ErrorCode.MEDIA_PROBE_FAILED)


@pytest.mark.requires_ffmpeg
def test_ocr_cancel_stops_between_frames(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "c.mp4", duration_s=2.0)
    fake = FakeOcrBackend([OcrResult("你好", 0.9)])
    with pytest.raises(JobCancelled):
        run_ocr(
            mode_env(
                ffmpeg_tools,
                clip,
                tmp_path,
                cancel=TripwireCancel(after=3),
                mode="ocr",
                sample_fps=2.0,
                ocr=fake,
            )
        )
    assert len(fake.shapes) < 4


def test_main_caption_region_is_the_position_shown_longest():
    from frameflow.domain.render import MaskKeyframe
    from frameflow.domain.types import NormalizedRect
    from frameflow.media.extraction.cover import main_caption_group, main_caption_region

    def kf(start, end, y, x=0.3, w=0.4, h=0.04):
        return MaskKeyframe(
            start_ms=start, end_ms=end, rect=NormalizedRect(x=x, y=y, width=w, height=h)
        )

    narrator = [kf(0, 3000, 0.71), kf(4000, 9000, 0.715, x=0.25, w=0.5), kf(9000, 12000, 0.712)]
    title = [kf(3000, 4000, 0.49)]  # a short caption elsewhere: left alone
    group = main_caption_group(tuple(sorted(narrator + title, key=lambda k: k.start_ms)))
    assert [k.start_ms for k in group] == [0, 4000, 9000]
    region = main_caption_region(group)
    assert region.y < 0.71 and region.y + region.height > 0.755
    assert region.width == pytest.approx(0.9) and region.x == pytest.approx(0.05)


def test_main_region_keyframes_keep_each_captions_rect_and_skip_odd_sized_text():
    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import main_region_keyframes

    def kf(start, end, y, x=0.3, w=0.4, h=0.04, glyph=0.032):
        return MaskKeyframe(
            start_ms=start, end_ms=end, rect=NormalizedRect(x=x, y=y, width=w, height=h),
            glyph_height=glyph,
        )

    dialogue = [kf(0, 3000, 0.71), kf(4000, 9000, 0.712, x=0.35, w=0.3)]
    # Small sign text just above the captions: inside the box, but half the glyph height.
    board = kf(3000, 3500, 0.69, x=0.1, w=0.3, h=0.02, glyph=0.016)
    found = main_region_keyframes(tuple(sorted([*dialogue, board], key=lambda k: k.start_ms)))
    assert found is not None
    region, timed = found
    assert region.width >= 0.9  # the subtitle box keeps room for the Vietnamese line
    assert timed == dialogue  # each caption at its own rect; the board is not covered
    # Keyframes saved before OCR measured glyphs keep their source rectangles.
    old = [k.model_copy(update={"glyph_height": None}) for k in dialogue]
    found = main_region_keyframes(tuple(old))
    assert found is not None
    region, timed = found
    assert [k.rect for k in timed] == [k.rect for k in old]


def _old_cover_spec(keyframes, box):
    from frameflow.domain.render import Mask, default_render_spec_value
    from frameflow.domain.types import new_id

    mask = Mask.model_validate({
        "id": new_id(), "rect": box.model_dump(), "mode": "blur", "blur_radius": 20,
        "keyframes": [k.model_dump() for k in keyframes],
    })
    return default_render_spec_value().model_copy(
        update={"subtitle_box": box, "subtitle_box_mask_id": mask.id, "masks": [mask]}
    )


def test_old_saved_covers_get_their_captions_places_back_from_the_extraction():
    """Older versions saved every timed cover with the wide subtitle box as its rect. The
    extraction still has each caption's place: the cover becomes one keyframe per caption shown
    during it, at the caption's rect, timed as the old cover was, and marked as measured."""
    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import (
        main_caption_group,
        main_caption_region,
        restore_caption_rects,
    )

    def kf(start, end, rect):
        return MaskKeyframe(start_ms=start, end_ms=end, rect=rect)

    first = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.04)
    second = NormalizedRect(x=0.35, y=0.821, width=0.3, height=0.04)
    third = NormalizedRect(x=0.32, y=0.82, width=0.36, height=0.04)
    detected = (kf(1000, 2000, first), kf(3000, 3500, second), kf(3500, 4000, third))
    summary = {"subtitle_keyframes": [k.model_dump() for k in detected]}
    region = main_caption_region(main_caption_group(detected))
    manual = NormalizedRect(x=0.2, y=0.5, width=0.3, height=0.1)  # a rect the user set
    spec = _old_cover_spec(
        [kf(1000, 2000, region), kf(2900, 4100, region), kf(5000, 6000, region), kf(7000, 8000, manual)],
        region,
    )
    restored = restore_caption_rects(spec, summary).masks[0].keyframes
    # Same times as a detection: its rect, with the old cover's sampling allowance (0.5 s, but
    # never into the next cover), now as a measured keyframe.
    assert (restored[0].start_ms, restored[0].end_ms, restored[0].rect) == (500, 2400, first)
    assert restored[0].glyph_height == pytest.approx(0.04)
    # Timed by a line: one keyframe per caption during it, each at its own rect.
    during = [k for k in restored if 2400 <= k.start_ms < 4500]
    assert {k.rect.x for k in during} >= {second.x, third.x}
    assert all(k.glyph_height is not None and k.rect != region for k in during)
    # Nothing detected then: left as it was (its place stays unknown); a user's rect untouched.
    assert [(k.start_ms, k.rect, k.glyph_height) for k in restored[-2:]] == [
        (5000, region, None), (7000, manual, None)
    ]
    from itertools import pairwise

    assert all(a.end_ms <= b.start_ms for a, b in pairwise(restored))
    # Nothing to recover from: unchanged (e.g. an extraction that read no on-screen text).
    assert restore_caption_rects(spec, {}) == spec
    # Measured keyframes are never touched.
    measured = _old_cover_spec([kf(1000, 2000, region).model_copy(update={"glyph_height": 0.03})], region)
    assert restore_caption_rects(measured, summary) == measured


def test_restore_finds_captions_with_mixed_measured_and_unmeasured_windows():
    """Measured windows start where their caption does, unmeasured ones up to 0.5 s earlier:
    the lookup still finds every caption during a cover."""
    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import (
        main_caption_group,
        main_caption_region,
        restore_caption_rects,
    )

    def kf(start, end, x, glyph=None):
        return MaskKeyframe(
            start_ms=start, end_ms=end, rect=NormalizedRect(x=x, y=0.82, width=0.4, height=0.04),
            glyph_height=glyph,
        )

    detected = (kf(1000, 2000, 0.30, 0.03), kf(1200, 1300, 0.31), kf(3000, 3400, 0.32), kf(3450, 3900, 0.33, 0.03))
    region = main_caption_region(main_caption_group(detected))
    spec = _old_cover_spec([kf(900, 4000, 0.0).model_copy(update={"rect": region})], region)
    restored = restore_caption_rects(spec, {"subtitle_keyframes": [k.model_dump() for k in detected]})
    xs = {round(k.rect.x, 2) for k in restored.masks[0].keyframes}
    assert xs == {0.30, 0.31, 0.32, 0.33}
    from itertools import pairwise

    assert all(a.end_ms <= b.start_ms for a, b in pairwise(restored.masks[0].keyframes))


def test_a_wide_caption_restored_once_stays_known():
    """A real caption as wide as the frame (a 9:16 video) is recovered once and then reads as
    known: it is not taken for the wide box again."""
    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import restore_caption_rects

    wide = NormalizedRect(x=0.02, y=0.8, width=0.96, height=0.04)
    detected = (MaskKeyframe(start_ms=1000, end_ms=2000, rect=wide),)
    spec = _old_cover_spec(list(detected), NormalizedRect(x=0.0, y=0.78, width=1.0, height=0.08))
    once = restore_caption_rects(spec, {"subtitle_keyframes": [k.model_dump() for k in detected]})
    (k,) = once.masks[0].keyframes
    assert k.rect == wide and k.glyph_height is not None
    assert restore_caption_rects(once, {"subtitle_keyframes": []}) == once


def test_restoring_two_thousand_old_covers_is_fast():
    import time

    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import (
        main_caption_group,
        main_caption_region,
        restore_caption_rects,
    )

    detected = tuple(
        MaskKeyframe(
            start_ms=i * 1000, end_ms=i * 1000 + 800,
            rect=NormalizedRect(x=0.3 + (i % 5) * 0.01, y=0.82, width=0.4, height=0.04),
        )
        for i in range(2000)
    )
    region = main_caption_region(main_caption_group(detected))
    spec = _old_cover_spec([k.model_copy(update={"rect": region}) for k in detected], region)
    summary = {"subtitle_keyframes": [k.model_dump() for k in detected]}
    started = time.perf_counter()
    restored = restore_caption_rects(spec, summary)
    assert time.perf_counter() - started < 0.2
    assert all(k.glyph_height is not None for k in restored.masks[0].keyframes)
    started = time.perf_counter()
    assert restore_caption_rects(restored, summary) is restored  # nothing unknown: no work
    assert time.perf_counter() - started < 0.05


def test_main_caption_region_ignores_noisy_tall_detections():
    """Real OCR boxes from a 2:21 bakery clip: a few tall, brief false detections (up to 26% of
    the frame) must not chain every caption into one frame-sized region."""
    import json
    from pathlib import Path

    from frameflow.domain.render import MaskKeyframe
    from frameflow.media.extraction.cover import main_caption_group, main_caption_region

    raw = json.loads((Path(__file__).parent / "data" / "caption_keyframes_bakery.json").read_text())
    keyframes = tuple(MaskKeyframe.model_validate(k) for k in raw)
    group = main_caption_group(keyframes)
    assert all(0.72 <= k.rect.y + k.rect.height / 2 <= 0.74 for k in group)
    region = main_caption_region(group)
    assert 0.68 <= region.y <= 0.72 and region.y + region.height <= 0.78
    assert region.height <= 0.09


def test_caption_tracks_keep_simultaneous_regions_and_gaps_separate():
    from frameflow.media.extraction.caption_tracks import CaptionBand, track_bands

    def band(text, x, y, width):
        return CaptionBand(text, .9, NormalizedRect(x=x, y=y, width=width, height=.05), .03)

    observations = [
        (0, [band("One", .2, .8, .5), band("Name", .02, .2, .2)]),
        (500, [band("One", .2, .8, .5), band("Name", .02, .2, .2)]),
        (1000, [band("Two", .2, .8, .5)]),
        (1500, []),
        (2000, [band("Two", .2, .8, .5), band("Name", .02, .2, .2)]),
        (2500, [band("Two", .2, .8, .5), band("Name", .02, .2, .2)]),
    ]
    candidates, cues = track_bands(observations, fps=2, duration_ms=3000, merge_gap_ms=750)
    assert len(candidates) == 2
    dialogue = next(c for c in candidates if c["rect"]["y"] == .8)
    name = next(c for c in candidates if c["rect"]["y"] == .2)
    assert [c.text for c in cues[dialogue["id"]]] == ["One", "Two", "Two"]
    assert [(c.start_ms, c.end_ms) for c in cues[name["id"]]] == [(0, 1000), (2000, 3000)]
    assert name["classification"] == "unknown"
    assert name["features"]["on_screen_ms"] == 2000


@pytest.mark.requires_ffmpeg
def test_run_ocr_proposes_multiple_regions_with_one_recognition_per_frame(ffmpeg_tools, tmp_path):
    from frameflow.media.extraction.caption_tracks import CaptionBand

    class Backend(FakeOcrBackend):
        calls = 0
        # Backends with a stateful raw-frame hook stay sequential even if they opt in.
        parallel_workers = 2
        last_subtitle_bounds = BOTTOM

        def recognize_all_subtitles(self, image, region):
            assert threading.current_thread() is threading.main_thread()
            self.calls += 1
            return [
                CaptionBand("Dialogue", .95, BOTTOM, .03),
                CaptionBand("Poster", .9, NormalizedRect(x=.05, y=.1, width=.3, height=.05), .03),
            ]

        def select_subtitle_band(self, bands, region):
            return OcrResult(bands[0].text, bands[0].confidence)

        def recognize_subtitles(self, image, region):
            raise AssertionError("recognition should not run twice")

    clip = make_clip(ffmpeg_tools, tmp_path / "regions.mp4", duration_s=2)
    backend = Backend()
    outcome = run_ocr(mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2, ocr=backend))
    assert backend.calls == 4
    assert len(outcome.caption_tracks) == 2
    assert next(t for t in outcome.caption_tracks if t["rect"]["y"] == .1)["classification"] == "unknown"
    assert len(outcome.subtitle_keyframes) == 1
    assert outcome.subtitle_keyframes[0].rect.y == pytest.approx(BOTTOM.y)
    assert outcome.subtitle_keyframes[0].rect.x == pytest.approx(BOTTOM.x)


@pytest.fixture
def indexed_frames(tmp_path, monkeypatch):
    count = 12
    frames = [(n, tmp_path / f"{n:06}.png") for n in range(count)]
    probe = MediaProbe(
        format_names=("mp4",), duration_ms=6000, audio=(), subtitle_stream_count=0,
        video=VideoStreamInfo(index=0, codec_name="mpeg4", pix_fmt="yuv420p", width=16,
                              height=16, rotation=0, frame_rate=25.0),
    )
    monkeypatch.setattr(ocr_module, "_decode_frames", lambda *_: frames)
    monkeypatch.setattr(ocr_module, "preprocess_frame", lambda raw: raw)
    monkeypatch.setattr(
        cv2, "imread", lambda path, _: np.full((16, 16), int(Path(path).stem), dtype=np.uint8)
    )
    return mode_env(None, tmp_path / "clip.mp4", tmp_path, probe=probe, mode="ocr", sample_fps=2)


class _GeometryOcr:
    used = UsedModel("ocr", "fake-ocr", "geometry", "1", "cpu")

    def __init__(self, parallel_workers):
        self.parallel_workers = parallel_workers
        self.second_frame_ready = threading.Event()
        self.finished = []
        self.selected = []
        self.last_subtitle_bounds = None

    def recognize_all_subtitles(self, image, region):
        n = int(image[0, 0])
        if self.parallel_workers > 1 and n == 0:
            assert self.second_frame_ready.wait(3), "First OCR frame could not overlap the second"
        self.finished.append(n)
        if n == 1:
            self.second_frame_ready.set()
        rect = NormalizedRect(x=0.15 + n / 100, y=0.8, width=0.3, height=0.04)
        text = "字幕一" if n < 6 else "字幕二"
        return [CaptionBand(text, 0.9, rect, 0.025)]

    def select_subtitle_band(self, bands, region):
        assert threading.current_thread() is threading.main_thread()
        band = bands[0]
        self.selected.append(band.rect.x)
        self.last_subtitle_bounds = band.rect
        return OcrResult(band.text, band.confidence)

    def recognize_subtitles(self, image, region):
        raise AssertionError("recognition should not run twice")


def test_parallel_geometry_matches_serial_with_out_of_order_completion(indexed_frames):
    serial, parallel = _GeometryOcr(1), _GeometryOcr(2)
    expected = run_ocr(replace(indexed_frames, ocr=serial))
    actual = run_ocr(replace(indexed_frames, ocr=parallel))
    assert parallel.finished.index(1) < parallel.finished.index(0)
    assert parallel.selected == sorted(parallel.selected) == serial.selected
    assert actual == expected
    assert actual.cues and actual.subtitle_keyframes and actual.caption_tracks


def test_parallel_ocr_cancel_does_not_schedule_more_frames(indexed_frames):
    backend = _GeometryOcr(2)
    cancel = CancelToken()

    def cancel_after_first_frame(fraction, _):
        if fraction > 0:
            cancel.cancel()

    with pytest.raises(JobCancelled):
        run_ocr(replace(indexed_frames, ocr=backend, cancel=cancel, progress=cancel_after_first_frame))
    assert len(backend.selected) == 1
    assert {0, 1} <= set(backend.finished) <= {0, 1, 2, 3}


def test_detected_spans_without_a_sample_of_their_own_keep_the_region():
    """The editor's detection samples a few spans: those it did not read get the region (place
    unknown), never an envelope of the few samples taken for a known place."""
    from frameflow.domain.render import MaskKeyframe
    from frameflow.services.editor.caption_detection import detection_keyframes

    a = NormalizedRect(x=0.3, y=0.82, width=0.4, height=0.04)
    b = NormalizedRect(x=0.35, y=0.83, width=0.3, height=0.04)
    positions = [MaskKeyframe(start_ms=0, end_ms=1000, rect=a), MaskKeyframe(start_ms=2000, end_ms=3000, rect=b)]
    found = detection_keyframes([(0, 1000), (1000, 2000), (2000, 3000)], positions)
    assert found is not None
    region, keyframes = found
    assert [k.rect for k in keyframes] == [a, region, b]


def test_a_sign_near_the_captions_does_not_grow_their_region():
    """Signs read close to the dialogue joined its track one after the other, and every line's
    background box grew to the extent of them all (a third of the frame)."""
    from frameflow.media.extraction.caption_tracks import CaptionBand, track_bands

    def band(text, x, y, width, height=.04):
        return CaptionBand(text, .9, NormalizedRect(x=x, y=y, width=width, height=height), .034)

    captions = [(i * 500, [band(f"Caption {i // 2}", .2 + .02 * (i // 2), .69, .5)]) for i in range(8)]
    signs = [(4000, [band("Sign", .4, .74, .2)]), (4500, [band("Sign", .4, .79, .2)]),
             (5000, [band("Sign", .4, .84, .2)])]
    later = [(5500 + i * 500, [band("Later", .3, .69, .3)]) for i in range(2)]
    candidates, _ = track_bands(captions + signs + later, fps=2, duration_ms=7000, merge_gap_ms=400)
    dialogue = next(c for c in candidates if any(q["text"] == "Later" for q in c["cues"]))
    assert dialogue["rect"]["y"] == pytest.approx(.69)
    assert dialogue["rect"]["height"] == pytest.approx(.04)
    assert not any(q["text"] == "Sign" for q in dialogue["cues"])
    # Each cue keeps its own place, for its cover.
    last = dialogue["cues"][-1]
    assert last["rect"]["x"] == pytest.approx(.3) and last["rect"]["width"] == pytest.approx(.3)
    assert last["glyph_height"] == pytest.approx(.034)


def test_a_two_line_caption_stays_in_the_track_of_its_line():
    from frameflow.media.extraction.caption_tracks import CaptionBand, track_bands

    def band(text, y, height):
        return CaptionBand(text, .9, NormalizedRect(x=.2, y=y, width=.6, height=height), .025)

    observations = [(i * 500, [band("One line", .70, .03)]) for i in range(6)]
    observations += [(3000 + i * 500, [band("Two\nlines", .65, .08)]) for i in range(2)]
    candidates, _ = track_bands(observations, fps=2, duration_ms=4000, merge_gap_ms=400)
    assert len(candidates) == 1
    first, last = candidates[0]["cues"][0], candidates[0]["cues"][-1]
    assert first["rect"]["height"] == pytest.approx(.03)
    assert last["rect"]["height"] == pytest.approx(.08)
