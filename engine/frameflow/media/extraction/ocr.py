"""Burned-in subtitle OCR: sample a region of the display frame and merge samples."""

from __future__ import annotations

import math
import re
import shutil
import unicodedata
from collections import Counter, deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from frameflow.domain.render import MaskKeyframe
from frameflow.domain.types import NormalizedRect
from frameflow.errors import ErrorCode, MediaTranscodeFailed
from frameflow.media.extraction.backends import OcrResult
from frameflow.media.extraction.cues import Cue, clean_text, normalize_for_compare
from frameflow.media.extraction.modes import ModeEnv, ModeOutcome

if TYPE_CHECKING:
    import numpy as np

OCR_MIN_SAMPLE_CONFIDENCE = 0.5
OCR_MIN_HEIGHT_PX = 64
_EPS_DIGITS = 6  # absorb float noise such as 0.1 + 0.8 = 0.9000000000000001


@dataclass(frozen=True)
class PixelRect:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class OcrSample:
    t_ms: int
    kind: Literal["text", "blank", "unreadable"]
    text: str
    confidence: float | None


def region_to_pixels(region: NormalizedRect, frame_width: int, frame_height: int) -> PixelRect:
    def scaled(v: float, size: int) -> float:
        return round(v * size, _EPS_DIGITS)

    left = max(0, math.floor(scaled(region.x, frame_width)))
    top = max(0, math.floor(scaled(region.y, frame_height)))
    right = min(frame_width, math.ceil(scaled(region.x + region.width, frame_width)))
    bottom = min(frame_height, math.ceil(scaled(region.y + region.height, frame_height)))
    left = min(left, frame_width - 1)
    top = min(top, frame_height - 1)
    return PixelRect(left, top, max(1, right - left), max(1, bottom - top))


def sample_time_ms(index: int, fps: float) -> int:
    return round(index * 1000 / fps)


def classify_ocr_result(t_ms: int, result: OcrResult) -> OcrSample:
    if normalize_for_compare(result.text) == "":
        return OcrSample(t_ms, "blank", "", None)
    if result.confidence is not None and result.confidence < OCR_MIN_SAMPLE_CONFIDENCE:
        return OcrSample(t_ms, "unreadable", clean_text(result.text), result.confidence)
    text = clean_ocr_text(result.text)
    if not any(c.isalnum() for c in text):
        return OcrSample(t_ms, "unreadable", text, result.confidence)
    return OcrSample(t_ms, "text", text, result.confidence)


def clean_ocr_text(text: str) -> str:
    # Preserve Chinese-only source subtitles for translation. In bilingual OCR,
    # keep the Latin caption and discard Han fragments / parallel Chinese rows.
    words = re.findall(r"[^\W\d_]+", text)
    latin_words = [
        word
        for word in words
        if len(word) >= 2 and all("LATIN" in unicodedata.name(c, "") for c in word)
    ]
    # A brand/model name inside a Chinese sentence is not a Vietnamese caption.
    has_latin = len(latin_words) >= 2
    if has_latin:
        text = "".join(
            c
            for c in text
            if not (
                "CJK UNIFIED" in unicodedata.name(c, "")
                or "CJK COMPATIBILITY IDEOGRAPH" in unicodedata.name(c, "")
            )
        )
    return clean_text(text)


def preprocess_frame(image: np.ndarray) -> np.ndarray:
    import cv2

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    height, width = gray.shape[:2]
    if height < OCR_MIN_HEIGHT_PX:
        scale = OCR_MIN_HEIGHT_PX / height
        gray = cv2.resize(
            gray, (max(1, int(width * scale)), OCR_MIN_HEIGHT_PX), interpolation=cv2.INTER_CUBIC
        )
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(gray)


@dataclass
class _Open:
    start_ms: int
    end_ms: int
    text: str
    confidences: list[float] = field(default_factory=list)
    variants: dict[str, tuple[str, int, float]] = field(default_factory=dict)
    jitter: bool = False

    def observe(self, sample: OcrSample) -> None:
        key = normalize_for_compare(sample.text)
        confidence = sample.confidence if sample.confidence is not None else -1.0
        prior = self.variants.get(key)
        text = sample.text if prior is None or confidence > prior[2] else prior[0]
        self.variants[key] = (
            text,
            (prior[1] if prior else 0) + 1,
            max(confidence, prior[2] if prior else -1.0),
        )
        if sample.confidence is not None:
            self.confidences.append(sample.confidence)

    def representative(self) -> str:
        # Use an observed, repeatedly supported reading; never invent corrected text.
        return max(
            self.variants.values(),
            key=lambda value: (value[1], value[2], len(normalize_for_compare(value[0]))),
        )[0]


# Characters OCR swaps for one another because they look alike; compared as one.
_LOOKALIKES = str.maketrans("目曰已巳士", "日日己己土")


def _same_ocr_text(anchor: str, candidate: str) -> bool:
    def compare_key(text: str) -> str:
        # RapidOCR intermittently inserts or drops the particle 一 before 下
        # (and can duplicate it). Treat only this known OCR jitter as equal;
        # numeric phrases such as 一斤 remain protected by the checks below.
        lines = []
        for line in text.splitlines() or [text]:
            key = normalize_for_compare(line)
            key = re.sub(r"了一+下", "了下", key)
            key = re.sub(r"了一$", "了", key)
            lines.append(key)
        return "".join(lines)

    def line_bag(text: str) -> Counter[str] | None:
        lines = [compare_key(line) for line in text.splitlines() if compare_key(line)]
        if len(lines) < 2:
            return None
        return Counter("".join(lines))

    a, b = compare_key(anchor), compare_key(candidate)
    if a == b:
        return True
    if min(len(a), len(b)) < 12:
        return False
    # Only a long caption proves the character was misread: 士气 and 土气 are different words.
    a, b = a.translate(_LOOKALIKES), b.translate(_LOOKALIKES)
    if a == b:
        return True
    # Protect semantic changes even when most of a long subtitle is unchanged.
    numbers = r"\d+|[零〇一二三四五六七八九十百千万萬亿億两兩]+"
    # In 一下/一直/一起 the 一 is part of the word, not a quantity, and OCR may miss or repeat
    # it; quantities elsewhere, 十一下 included, have to match exactly.
    particle = r"(?<![零〇二三四五六七八九十百千万萬亿億两兩\d一])一+(?=[下直起])"
    if re.findall(numbers, re.sub(particle, "", a)) != re.findall(numbers, re.sub(particle, "", b)):
        return False
    if [c for c in a if c in "不没无無未非"] != [c for c in b if c in "不没无無未非"]:
        return False
    negation = r"\b(?:not|no|never|without)\b"
    if re.findall(negation, anchor.lower()) != re.findall(negation, candidate.lower()):
        return False
    # The detector can return the same two or three subtitle rows in a different
    # vertical order, occasionally collapsing one repeated character while doing
    # so. Compare their character bag only after the semantic guards above.
    left_bag, right_bag = line_bag(anchor), line_bag(candidate)
    if left_bag is not None and right_bag is not None:
        delta = sum((left_bag - right_bag).values()) + sum((right_bag - left_bag).values())
        if delta <= 1:
            return True
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if matcher.ratio() < 0.95:
        return False
    edits = 0
    for operation, a0, a1, b0, b1 in matcher.get_opcodes():
        if operation == "replace":
            return False
        if operation != "equal":
            edits += max(a1 - a0, b1 - b0)
    return edits <= 2


def merge_ocr_samples(
    samples: Sequence[OcrSample],
    *,
    fps: float,
    merge_gap_ms: int,
    duration_ms: int | None,
    min_duration_ms: int = 0,
) -> list[Cue]:
    cues: list[Cue] = []

    def next_t(s: OcrSample) -> int:
        """End of this sample's interval: the next sample time on the fps grid."""
        index = round(s.t_ms * fps / 1000)
        return sample_time_ms(index + 1, fps)

    def close(cur: _Open | None) -> None:
        if cur is None:
            return
        end = cur.end_ms if duration_ms is None else min(cur.end_ms, duration_ms)
        if cur.start_ms >= end:
            return
        conf = sum(cur.confidences) / len(cur.confidences) if cur.confidences else None
        cues.append(
            Cue(
                cur.start_ms, end, cur.representative(), conf, ("ocr_jitter",) if cur.jitter else ()
            )
        )

    cur: _Open | None = None
    for s in samples:
        if s.kind == "blank":
            close(cur)
            cur = None
        elif s.kind == "unreadable":
            continue
        elif (
            cur is not None
            and _same_ocr_text(cur.text, s.text)
            and s.t_ms - cur.end_ms <= merge_gap_ms
        ):
            cur.end_ms = next_t(s)
            cur.jitter = (
                cur.jitter
                or _same_ocr_text(cur.text, s.text)
                and normalize_for_compare(s.text) != normalize_for_compare(cur.text)
            )
            cur.observe(s)
        else:
            close(cur)
            cur = _Open(s.t_ms, next_t(s), s.text)
            cur.observe(s)
    close(cur)
    if min_duration_ms:
        # A brief bad reading must not cut a stable caption into two spoken cues.
        # Only bridge matching neighbours; a real blank always ends the caption.
        stable: list[Cue] = []
        gap_limit = max(merge_gap_ms, min_duration_ms)

        def connected(left: Cue, right: Cue) -> bool:
            return (
                right.start_ms - left.end_ms <= gap_limit
                and _same_ocr_text(left.text, right.text)
                and not any(
                    s.kind == "blank" and left.end_ms <= s.t_ms < right.start_ms for s in samples
                )
            )

        for index, cue in enumerate(cues):
            prior = stable[-1] if stable else None
            joins_prior = prior is not None and connected(prior, cue)
            if cue.end_ms - cue.start_ms <= min_duration_ms and not joins_prior:
                supported = False
                for following in cues[index + 1 :]:
                    if following.start_ms - cue.end_ms > gap_limit:
                        break
                    if connected(cue, following):
                        supported = True
                        break
                if not supported:
                    continue
            if prior is not None and joins_prior:
                stable[-1] = Cue(
                    prior.start_ms,
                    cue.end_ms,
                    prior.text,
                    prior.confidence,
                    tuple(dict.fromkeys((*prior.flags, *cue.flags, "ocr_jitter"))),
                )
            else:
                stable.append(cue)
        return [cue for cue in stable if cue.end_ms - cue.start_ms > min_duration_ms]
    return cues


@dataclass(frozen=True)
class CaptionPosition:
    """Where the chosen caption was in one sample; ``glyph_height`` None: not measured."""

    t_ms: int
    rect: NormalizedRect
    glyph_height: float | None = None


def _band_glyph_height(bands: Sequence[object], bounds: NormalizedRect) -> float | None:
    """The measured line height of the band the backend chose (its rect is ``bounds``)."""
    for band in bands:
        rect = getattr(band, "rect", None)
        glyph = getattr(band, "glyph_height", None)
        if rect == bounds and isinstance(glyph, (int, float)) and 0 < glyph <= 1:
            return float(glyph)
    return None


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def cover_keyframes(
    cues: Sequence[Cue],
    samples: Sequence[OcrSample],
    positions: Sequence[CaptionPosition],
    *,
    fps: float,
    duration_ms: int | None,
) -> list[MaskKeyframe]:
    """When and where each caption must be hidden in the source picture.

    One keyframe per cue: the union of that cue's own detected boxes, with the glyph height of
    one line. Its time is the cue's, extended over unreadable samples right before or after it
    (a caption fading in or out is still visible), and started one sample earlier, since the
    caption may have appeared just after the previous sample. Without a measured glyph height
    a keyframe is left as one saved before (``glyph_height`` None, no lead): the render plan
    then gives it the old time allowance. A dialogue-like reading too brief
    to be a cue gets its own one-sample keyframe; other brief text (posters, boards, adverts)
    gets none. Keyframes never overlap.
    """
    from frameflow.media.extraction.cover import (
        centred_in,
        dialogue_sized,
        main_caption_group,
        main_caption_region,
    )

    step_ms = max(1, sample_time_ms(1, fps))
    ordered = sorted(samples, key=lambda x: x.t_ms)

    def next_t(t: int) -> int:
        return sample_time_ms(round(t * fps / 1000) + 1, fps)

    def clamp(t: int) -> int:
        return min(t, duration_ms) if duration_ms else t

    def glyph(found: Sequence[CaptionPosition]) -> float | None:
        measured = [p.glyph_height for p in found if p.glyph_height is not None]
        return _median(measured) if measured else None

    def union(found: Sequence[CaptionPosition]) -> NormalizedRect:
        left, top = min(p.rect.x for p in found), min(p.rect.y for p in found)
        right = max(p.rect.x + p.rect.width for p in found)
        bottom = max(p.rect.y + p.rect.height for p in found)
        return NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)

    spans: list[tuple[int, int, NormalizedRect, float | None]] = []
    for cue in cues:
        found = [p for p in positions if cue.start_ms <= p.t_ms < cue.end_ms]
        if not found:
            continue
        start, end = cue.start_ms, cue.end_ms
        before = [x for x in ordered if x.t_ms < start]
        for x in reversed(before):
            if x.kind != "unreadable":
                break
            start = x.t_ms
        for x in (x for x in ordered if x.t_ms >= end):
            if x.kind != "unreadable" or x.t_ms != end:
                break
            end = clamp(next_t(x.t_ms))
        spans.append((start, end, union(found), glyph(found)))

    cue_frames = tuple(
        MaskKeyframe(start_ms=a, end_ms=b, rect=r, glyph_height=g) for a, b, r, g in spans
    )
    group = main_caption_group(cue_frames)
    if group:
        band = main_caption_region(group)
        measured = all(p.glyph_height is not None for p in positions)
        typical = _median([k.glyph_height or k.rect.height for k in group])
        for p in positions:
            if any(cue.start_ms <= p.t_ms < cue.end_ms for cue in cues):
                continue
            height = p.glyph_height if p.glyph_height is not None else p.rect.height
            if centred_in(p.rect, band) and dialogue_sized(height, typical, measured=measured):
                spans.append((p.t_ms, clamp(p.t_ms + step_ms), p.rect, p.glyph_height))

    keyframes: list[MaskKeyframe] = []
    for start, end, rect, glyph_height in sorted(spans, key=lambda x: (x[0], x[1])):
        prior_end = keyframes[-1].end_ms if keyframes else 0
        start = max(prior_end, start - (step_ms if glyph_height is not None else 0), 0)
        if end <= start:
            continue
        keyframes.append(
            MaskKeyframe(start_ms=start, end_ms=end, rect=rect, glyph_height=glyph_height)
        )
    return keyframes


def _decode_frames(env: ModeEnv, rect: PixelRect, fps: float) -> list[tuple[int, Path]]:
    assert env.probe.video is not None
    frames_dir = env.work_dir / "ocr_frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True)
    argv = [
        str(env.ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(env.source_path),
        "-map",
        f"0:{env.probe.video.index}",
        "-an",
        "-sn",
        "-vf",
        f"fps={fps}:round=near,crop={rect.width}:{rect.height}:{rect.x}:{rect.y}",
        "-start_number",
        "0",
        str(frames_dir / "%06d.png"),
    ]
    env.cancel.raise_if_cancelled()
    cp = env.run(argv, timeout_s=1800, cancel=env.cancel)
    if cp.returncode != 0:
        raise MediaTranscodeFailed("Frame sampling failed")
    out = []
    for path in sorted(frames_dir.glob("*.png")):
        out.append((int(path.stem), path))
    return out


def _ordered_recognition(
    pool: ThreadPoolExecutor,
    frames: Sequence[tuple[int, Path]],
    recognize: Callable[[Path], list[object]],
    workers: int,
) -> Iterator[list[object]]:
    # Inference can finish out of order. Keep only two frames per worker in flight and
    # hand each result back in source order before submitting more work.
    remaining = iter(frames)
    pending: deque[Future[list[object]]] = deque()
    for _ in range(min(len(frames), workers * 2)):
        _, path = next(remaining)
        pending.append(pool.submit(recognize, path))
    while pending:
        yield pending.popleft().result()
        if (frame := next(remaining, None)) is not None:
            pending.append(pool.submit(recognize, frame[1]))


def run_ocr(env: ModeEnv) -> ModeOutcome:
    import cv2

    video = env.probe.video
    width, height = env.probe.display_width, env.probe.display_height
    if video is None or not width or not height:
        return ModeOutcome("unsupported", (), error_code=ErrorCode.MEDIA_PROBE_FAILED)
    if env.ocr is None:
        raise RuntimeError("OCR mode needs an OCR backend")
    region = env.input.region or NormalizedRect(x=0.0, y=0.75, width=1.0, height=0.25)
    rect = region_to_pixels(region, width, height)
    detect_subtitles = getattr(env.ocr, "recognize_subtitles", None)
    # Geometry-aware adapters inspect the entire display frame on every sample,
    # so captions can move between scenes. Legacy adapters keep their crop.
    decode_rect = PixelRect(0, 0, width, height) if detect_subtitles else rect
    fps = env.input.sample_fps
    duration = env.probe.duration_ms or None
    # Named before sampling, which reports nothing until every frame is written.
    env.progress(0.0, "Reading on-screen text")
    frames = [
        (n, p)
        for n, p in _decode_frames(env, decode_rect, fps)
        if duration is None or sample_time_ms(n, fps) < duration
    ]
    observe = getattr(env.ocr, "observe_raw", None)
    samples: list[OcrSample] = []
    positions: list[CaptionPosition] = []
    band_observations: list[tuple[int, list[object]]] = []
    recognize_all = getattr(env.ocr, "recognize_all_subtitles", None)
    select_band = getattr(env.ocr, "select_subtitle_band", None)
    geometry = callable(recognize_all) and callable(select_band)

    def load_frame(path: Path) -> np.ndarray:
        env.cancel.raise_if_cancelled()
        raw = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if raw is None:
            raise MediaTranscodeFailed("A sampled frame could not be read")
        if observe is not None:
            observe(raw)
        return preprocess_frame(raw)

    def recognize_geometry(path: Path) -> list[object]:
        assert callable(recognize_all)
        image = load_frame(path)
        env.cancel.raise_if_cancelled()
        return list(recognize_all(image, region))

    workers = max(1, min(2, getattr(env.ocr, "parallel_workers", 1)))
    with ExitStack() as cleanup:
        recognized = None
        if geometry and observe is None and workers > 1 and len(frames) > 1:
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="frameflow-ocr")
            # Cancel queued frames and let native calls finish before the job releases resources.
            cleanup.callback(pool.shutdown, cancel_futures=True)
            recognized = _ordered_recognition(pool, frames, recognize_geometry, workers)
        for i, (n, path) in enumerate(frames):
            env.cancel.raise_if_cancelled()
            t_ms = sample_time_ms(n, fps)
            bands: list[object] = []
            if callable(recognize_all) and callable(select_band):
                bands = next(recognized) if recognized is not None else recognize_geometry(path)
                env.cancel.raise_if_cancelled()
                # Selection publishes last_subtitle_bounds. Keep it on the consumer thread
                # and read the bounds before selecting the next frame.
                result = select_band(bands, region)
                band_observations.append((t_ms, bands))
            else:
                image = load_frame(path)
                result = detect_subtitles(image, region) if detect_subtitles else env.ocr.recognize(image)
                if callable(recognize_all):
                    bands = list(recognize_all(image, region))
                    band_observations.append((t_ms, bands))
            sample = classify_ocr_result(t_ms, result)
            samples.append(sample)
            bounds = getattr(env.ocr, "last_subtitle_bounds", None)
            if isinstance(bounds, NormalizedRect) and sample.kind == "text":
                positions.append(
                    CaptionPosition(t_ms, bounds, _band_glyph_height(bands, bounds))
                )
            env.progress((i + 1) / len(frames), "Reading on-screen text")
    if geometry and band_observations:
        from frameflow.media.extraction.static_overlay import (
            find_static_overlays,
            strip_static_lines,
        )

        # A line on screen unchanged for most of the video (a disclaimer, a handle) is scene
        # text: choose each frame's caption again without it, and track nothing of it.
        if overlays := find_static_overlays(band_observations):
            assert callable(select_band)
            band_observations = [
                (t, strip_static_lines(bands, overlays)) for t, bands in band_observations
            ]
            samples, positions = [], []
            for t_ms, bands in band_observations:
                env.cancel.raise_if_cancelled()
                sample = classify_ocr_result(t_ms, select_band(bands, region))
                samples.append(sample)
                bounds = getattr(env.ocr, "last_subtitle_bounds", None)
                if isinstance(bounds, NormalizedRect) and sample.kind == "text":
                    positions.append(
                        CaptionPosition(t_ms, bounds, _band_glyph_height(bands, bounds))
                    )
    cues = merge_ocr_samples(
        samples,
        fps=fps,
        merge_gap_ms=env.input.ocr_merge_gap_ms,
        duration_ms=duration,
        min_duration_ms=500,
    )
    caption_tracks: list[dict[str, object]] = []
    if band_observations:
        from frameflow.media.extraction.caption_tracks import CaptionBand, track_bands
        typed_observations = [
            (t, [band for band in bands if isinstance(band, CaptionBand)])
            for t, bands in band_observations
        ]
        caption_tracks, _ = track_bands(
            typed_observations,
            fps=fps,
            duration_ms=duration,
            merge_gap_ms=env.input.ocr_merge_gap_ms,
        )
    if not cues:
        return ModeOutcome(
            "no_content", (), warnings=("no_text_found",), models=(env.ocr.used,),
            caption_tracks=tuple(caption_tracks),
        )
    keyframes = cover_keyframes(cues, samples, positions, fps=fps, duration_ms=duration)
    kept_positions = [k.rect for k in keyframes]
    subtitle_bounds = None
    if kept_positions:
        left = min(r.x for r in kept_positions)
        top = min(r.y for r in kept_positions)
        right = max(r.x + r.width for r in kept_positions)
        bottom = max(r.y + r.height for r in kept_positions)
        subtitle_bounds = NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)
    return ModeOutcome(
        "complete",
        tuple(cues),
        models=(env.ocr.used,),
        subtitle_bounds=subtitle_bounds,
        subtitle_keyframes=tuple(keyframes),
        caption_tracks=tuple(caption_tracks),
    )
