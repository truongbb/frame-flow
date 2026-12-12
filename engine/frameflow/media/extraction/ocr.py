"""Burned-in subtitle OCR: sample a region of the display frame and merge samples."""

from __future__ import annotations

import math
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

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
    return OcrSample(t_ms, "text", clean_text(result.text), result.confidence)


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


def merge_ocr_samples(
    samples: Sequence[OcrSample], *, fps: float, merge_gap_ms: int, duration_ms: int | None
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
        cues.append(Cue(cur.start_ms, end, cur.text, conf))

    cur: _Open | None = None
    for s in samples:
        if s.kind == "blank":
            close(cur)
            cur = None
        elif s.kind == "unreadable":
            continue
        elif (
            cur is not None
            and normalize_for_compare(s.text) == normalize_for_compare(cur.text)
            and s.t_ms - cur.end_ms <= merge_gap_ms
        ):
            cur.end_ms = next_t(s)
            if s.confidence is not None:
                cur.confidences.append(s.confidence)
        else:
            close(cur)
            cur = _Open(s.t_ms, next_t(s), s.text)
            if s.confidence is not None:
                cur.confidences.append(s.confidence)
    close(cur)
    return cues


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
    fps = env.input.sample_fps
    duration = env.probe.duration_ms or None
    frames = [
        (n, p)
        for n, p in _decode_frames(env, rect, fps)
        if duration is None or sample_time_ms(n, fps) < duration
    ]
    observe = getattr(env.ocr, "observe_raw", None)
    samples: list[OcrSample] = []
    for i, (n, path) in enumerate(frames):
        env.cancel.raise_if_cancelled()
        raw = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if raw is None:
            raise MediaTranscodeFailed("A sampled frame could not be read")
        if observe is not None:
            observe(raw)
        samples.append(
            classify_ocr_result(sample_time_ms(n, fps), env.ocr.recognize(preprocess_frame(raw)))
        )
        env.progress((i + 1) / max(1, len(frames)), "Reading on-screen text")
    cues = merge_ocr_samples(
        samples, fps=fps, merge_gap_ms=env.input.ocr_merge_gap_ms, duration_ms=duration
    )
    if not cues:
        return ModeOutcome("no_content", (), warnings=("no_text_found",), models=(env.ocr.used,))
    return ModeOutcome("complete", tuple(cues), models=(env.ocr.used,))
