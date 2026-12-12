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
        (1500, 2000, "再见"),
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
