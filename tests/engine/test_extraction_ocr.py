from dataclasses import replace

import numpy as np
import pytest
from extraction_fixtures import FakeOcrBackend, TripwireCancel, mode_env
from frameflow.domain.types import NormalizedRect
from frameflow.errors import ErrorCode
from frameflow.jobs.handlers import JobCancelled
from frameflow.media.extraction.backends import OcrResult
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
    assert [(k.start_ms, k.end_ms) for k in out.subtitle_keyframes] == [(0, 1000), (1500, 2000)]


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
    import cv2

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
        last_subtitle_bounds = BOTTOM

        def recognize_all_subtitles(self, image, region):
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
