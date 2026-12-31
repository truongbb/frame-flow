"""Static overlay lines (a disclaimer across the top, a handle) are scene text, not captions."""

from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
from extraction_fixtures import mode_env
from frameflow.domain.render import Mask, MaskKeyframe, default_render_spec_value
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.media.extraction import ocr as ocr_module
from frameflow.media.extraction.backends import OcrResult, UsedModel
from frameflow.media.extraction.caption_tracks import (
    MIN_SUBTITLE_SCORE,
    CaptionBand,
    CaptionLine,
    subtitle_score,
)
from frameflow.media.extraction.cover import restore_caption_rects, stored_keyframes
from frameflow.media.extraction.ocr import run_ocr
from frameflow.media.extraction.static_overlay import (
    find_static_overlays,
    strip_static_lines,
    without_static_captions,
)
from frameflow.media.probe import MediaProbe, VideoStreamInfo
from frameflow.media.render.caption_cover import main_captions

DISCLAIMER = "视频纯属虚构，仅供娱乐，影视效果，请勿模仿"
TOP = NormalizedRect(x=0.08, y=0.005, width=0.75, height=0.03)
LOW = 0.68  # the dialogue's line


def rect(x: float, y: float, width: float, height: float = 0.04) -> NormalizedRect:
    return NormalizedRect(x=x, y=y, width=width, height=height)


def band(text: str, where: NormalizedRect, glyph: float = 0.03, lines=()) -> CaptionBand:
    return CaptionBand(text, 0.95, where, glyph, tuple(lines))


def disclaimer_reading(i: int) -> CaptionBand:
    # OCR reads it a little differently now and then: cut short, or a few pixels off.
    text = DISCLAIMER[:-1] if i % 7 == 0 else DISCLAIMER
    return band(text, TOP.model_copy(update={"x": TOP.x + (i % 3) * 0.002}), 0.022)


def dialogue(i: int) -> CaptionBand:
    return band(f"第{i // 3}句对白", rect(0.35, LOW, 0.3))


def frames(count: int, step: int = 500) -> list[tuple[int, list[object]]]:
    return [(i * step, [disclaimer_reading(i), dialogue(i)]) for i in range(count)]


def test_a_line_on_screen_unchanged_all_video_is_a_static_overlay():
    overlays = find_static_overlays(frames(60))  # 30 s at two samples a second
    assert [o.key[:6] for o in overlays] == ["视频纯属虚构"]
    stripped = [strip_static_lines(bands, overlays) for _, bands in frames(60)]
    # The disclaimer is gone from every frame (cut short or not); every caption is kept.
    assert all(
        [b.text for b in bands if isinstance(b, CaptionBand)] == [dialogue(i).text]
        for i, bands in enumerate(stripped)
    )


def test_captions_are_never_static_even_when_a_line_repeats_or_lasts():
    observations: list[tuple[int, list[object]]] = []
    for i in range(60):
        # One speaker says the same short line again and again (a third of the video), at the
        # very same place: the text does not stay on screen most of the time.
        text = "好的" if i % 3 == 0 else f"第{i}句"
        observations.append((i * 500, [band(text, rect(0.4, LOW, 0.2))]))
    assert find_static_overlays(observations) == []
    # A short clip with one caption on for most of it: a caption, not an overlay.
    short: list[tuple[int, list[object]]] = [
        (i * 500, [band("这是一句很长的字幕", rect(0.2, LOW, 0.6))]) for i in range(16)
    ]
    assert find_static_overlays(short) == []


def test_other_text_at_the_overlays_place_is_kept():
    overlays = find_static_overlays(frames(60))
    title = band("第二集 回到大学", TOP.model_copy(update={"width": 0.4}))
    assert strip_static_lines([title], overlays) == [title]


def test_a_band_joining_the_static_line_and_a_caption_keeps_the_caption():
    overlays = find_static_overlays(frames(60))
    caption = CaptionLine("我想回大学", rect(0.3, 0.04, 0.4, 0.035), 0.028)
    static = CaptionLine(DISCLAIMER, TOP, 0.022)
    merged = band(f"{DISCLAIMER}\n我想回大学", rect(0.08, 0.005, 0.75, 0.07), 0.025, [static, caption])
    (kept,) = strip_static_lines([merged], overlays)
    assert isinstance(kept, CaptionBand)
    assert (kept.text, kept.glyph_height) == ("我想回大学", 0.028)
    assert kept.rect.model_dump() == pytest.approx(caption.rect.model_dump())


class _Ocr:
    """Every frame shows the disclaimer and a caption; some captions are short, so the old
    selection preferred the (wide, centred) disclaimer."""

    used = UsedModel("ocr", "fake-ocr", "geometry", "1", "cpu")
    parallel_workers = 1

    def __init__(self) -> None:
        self.last_subtitle_bounds: NormalizedRect | None = None

    def recognize_all_subtitles(self, image, region):
        i = int(image[0, 0])
        width = 0.15 if i % 4 == 0 else 0.5
        caption = band(f"第{i // 2}句", rect(0.5 - width / 2, LOW, width))
        return [disclaimer_reading(i), caption]

    def select_subtitle_band(self, bands, region):
        self.last_subtitle_bounds = None
        if not bands:
            return OcrResult("", None)
        chosen = max(bands, key=lambda b: subtitle_score(b.rect, b.confidence, region))
        if subtitle_score(chosen.rect, chosen.confidence, region) < MIN_SUBTITLE_SCORE:
            return OcrResult("", None)
        self.last_subtitle_bounds = chosen.rect
        return OcrResult(chosen.text, chosen.confidence)

    def recognize_subtitles(self, image, region):
        raise AssertionError("recognition should not run twice")


def test_extraction_leaves_the_static_line_out_of_cues_covers_and_tracks(tmp_path, monkeypatch):
    count = 40  # 20 s
    paths = [(n, tmp_path / f"{n:06}.png") for n in range(count)]
    probe = MediaProbe(
        format_names=("mp4",), duration_ms=count * 500, audio=(), subtitle_stream_count=0,
        video=VideoStreamInfo(index=0, codec_name="mpeg4", pix_fmt="yuv420p", width=16,
                              height=16, rotation=0, frame_rate=25.0),
    )
    monkeypatch.setattr(ocr_module, "_decode_frames", lambda *_: paths)
    monkeypatch.setattr(ocr_module, "preprocess_frame", lambda raw: raw)
    monkeypatch.setattr(
        cv2, "imread", lambda path, _: np.full((16, 16), int(Path(path).stem), dtype=np.uint8)
    )
    env = mode_env(None, tmp_path / "clip.mp4", tmp_path, probe=probe, mode="ocr", sample_fps=2)
    out = run_ocr(replace(env, ocr=_Ocr()))
    assert out.cues and all("视频纯属" not in c.text for c in out.cues)
    assert out.subtitle_keyframes
    assert all(k.rect.y > 0.5 and k.rect.height < 0.1 for k in out.subtitle_keyframes)
    assert out.caption_tracks
    assert all(t["rect"]["y"] > 0.5 for t in out.caption_tracks)  # type: ignore[index]


def kf(start: int, end: int, where: NormalizedRect, glyph: float | None = 0.03) -> MaskKeyframe:
    return MaskKeyframe(start_ms=start, end_ms=end, rect=where, glyph_height=glyph)


def cue(start: int, end: int, text: str, where: NormalizedRect, glyph: float = 0.03) -> dict:
    return {"start_ms": start, "end_ms": end, "text": text, "confidence": 0.95, "flags": [],
            "rect": where.model_dump(), "glyph_height": glyph}


CAPTION_A = rect(0.3, LOW, 0.4)
CAPTION_B = rect(0.35, LOW, 0.3)
# One cue's box reaching from the disclaimer down to the caption (71% of the frame).
UNION = NormalizedRect(x=0.08, y=0.005, width=0.75, height=LOW + 0.04 - 0.005)
STORED_TRACKS = [
    {"id": "track_1", "classification": "unknown", "rect": TOP.model_dump(),
     "cues": [cue(0, 60_000, DISCLAIMER, TOP, 0.022)]},
    {"id": "track_2", "classification": "dialogue_candidate", "rect": CAPTION_A.model_dump(),
     "cues": [cue(1000, 3000, "第一句", CAPTION_A), cue(4000, 5000, "第二句", CAPTION_B),
              cue(9000, 10000, "第三句", CAPTION_A)]},
]
# An older extraction: the disclaimer chosen as the caption, or joined to it in one cue's box.
OLD_KEYFRAMES = [
    kf(500, 3000, CAPTION_A), kf(3000, 6000, UNION), kf(6000, 8000, TOP, 0.022),
    kf(8500, 10000, CAPTION_A),
]
CLEANED = [(500, 3000, CAPTION_A), (4000, 5000, CAPTION_B), (8500, 10000, CAPTION_A)]


def test_follow_captions_from_an_older_extraction_lose_the_static_line():
    cleaned = without_static_captions(OLD_KEYFRAMES, STORED_TRACKS)
    # The union: the caption shown then, at its own place; the disclaimer alone (6-8 s):
    # dropped, so it stays visible as in the source.
    assert [(k.start_ms, k.end_ms, k.rect) for k in cleaned] == CLEANED
    assert all(k.rect.y > 0.5 and k.rect.height < 0.1 for k in cleaned)
    assert all(a.end_ms <= b.start_ms for a, b in pairwise(cleaned))
    assert without_static_captions(cleaned, STORED_TRACKS) == cleaned
    # No static line among the tracks (or none stored): nothing changes.
    assert without_static_captions(OLD_KEYFRAMES, [STORED_TRACKS[1]]) == OLD_KEYFRAMES
    assert without_static_captions(OLD_KEYFRAMES, None) == OLD_KEYFRAMES


def test_a_stored_mask_with_the_disclaimer_and_a_merged_box_renders_without_them():
    """Existing videos: the saved subtitle mask holds the disclaimer's rect and the oversized
    merged one (captions and keyframes). Reading the spec for the render, the preview or the
    editor drops them, without re-OCR and without changing the stored spec."""
    box = rect(0.05, 0.64, 0.9, 0.1)
    mask = Mask.model_validate({
        "id": new_id(), "rect": box.model_dump(), "mode": "blur", "blur_radius": 20,
        "keyframes": [k.model_dump() for k in OLD_KEYFRAMES],
        "captions": [k.model_dump() for k in OLD_KEYFRAMES],
    })
    spec = default_render_spec_value().model_copy(update={
        "subtitle_box": box, "subtitle_box_mask_id": mask.id, "masks": [mask],
        "subtitle_cover": "follow",
    })
    stored = spec.model_dump()
    summary = {"subtitle_keyframes": [k.model_dump() for k in OLD_KEYFRAMES],
               "caption_tracks": STORED_TRACKS}
    restored = restore_caption_rects(spec, summary)
    for keyframes in (restored.masks[0].captions, restored.masks[0].keyframes):
        assert [(k.start_ms, k.end_ms, k.rect) for k in keyframes] == CLEANED
    assert spec.model_dump() == stored  # the user's spec is untouched
    assert [(k.start_ms, k.end_ms, k.rect) for k in stored_keyframes(summary)] == CLEANED
    # What the cover (blur and background box) hides: never the top, never most of the frame.
    covers = main_captions(restored, aspect=16 / 9)
    assert covers and all(c.rect.y > 0.5 and c.rect.height < 0.1 for c in covers)
    assert any(c.rect.height > 0.5 for c in main_captions(spec, aspect=16 / 9))
    # Nothing stored to tell a static line by: as it was.
    assert restore_caption_rects(spec, {"subtitle_keyframes": []}) == spec


def test_a_caption_beside_a_static_handle_on_its_row_stays_covered():
    handle = rect(0.75, LOW, 0.2, 0.03)
    row = rect(0.2, LOW - 0.005, 0.75, 0.04)
    tracks = [
        {"id": "track_1", "classification": "unknown", "cues": [cue(0, 60_000, "@lukhachdongque", handle)]},
        {"id": "track_2", "classification": "dialogue_candidate",
         "cues": [cue(1000, 2000, "一句 @lukhachdongque", row)]},
    ]
    keyframes = [kf(500, 2000, row), kf(3000, 4000, handle)]
    assert without_static_captions(keyframes, tracks) == [keyframes[0]]
