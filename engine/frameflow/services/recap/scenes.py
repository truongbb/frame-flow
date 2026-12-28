from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict

from frameflow.media.audio import RunFn
from frameflow.media.extraction.cues import Cue

WIDTH = 320
HEIGHT = 180
CUT_THRESHOLD = 0.23


@dataclass(frozen=True)
class Scene:
    start_ms: int
    end_ms: int
    cue_start: int
    cue_end: int
    confidence: float

    def to_dict(self) -> dict[str, int | float]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "cue_start": self.cue_start,
            "cue_end": self.cue_end,
            "confidence": self.confidence,
        }


class TimedCue(TypedDict):
    start_ms: int
    end_ms: int
    confidence: NotRequired[float | None]


def sample_frames(
    video_path: Path, ffmpeg: Path, run: RunFn, duration_ms: int
) -> list[tuple[int, bytes]]:
    """Decode bounded, one-per-second grayscale frames for local analysis."""

    size = WIDTH * HEIGHT
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "sample.gray"
        cp = run(
            [
                str(ffmpeg),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-an",
                "-sn",
                "-vf",
                f"fps=1:start_time=0,scale={WIDTH}:{HEIGHT},format=gray",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-y",
                str(target),
            ],
            timeout_s=1800,
        )
        if cp.returncode or not target.is_file():
            return []
        with target.open("rb") as data:
            frames = []
            for i in range((duration_ms + 999) // 1000):
                frame = data.read(size)
                if len(frame) != size:
                    break
                frames.append((i * 1000, frame))
            return frames


def build_scene_map(
    video_path: Path | str,
    cues: Sequence[Cue | TimedCue],
    *,
    frames: Sequence[tuple[int, bytes]] = (),
    duration_ms: int | None = None,
) -> list[Scene]:
    """Segment at visual cuts and preserve uncovered intervals for review."""
    indexed = sorted(
        [
            (cue["start_ms"], cue["end_ms"], cue.get("confidence"))
            if isinstance(cue, dict)
            else (cue.start_ms, cue.end_ms, cue.confidence)
            for cue in cues
        ],
        key=lambda item: item[0],
    )
    if duration_ms is None and not indexed:
        return []
    end = duration_ms or max(e for _, e, _ in indexed)
    start = 0 if duration_ms else indexed[0][0]
    boundaries = {start, end}
    if indexed and not duration_ms:
        for (_, previous_end, _), (next_start, _, _) in pairwise(indexed):
            if next_start - previous_end > 1500:
                boundaries.update((previous_end, next_start))
    for (_, previous), (at, current) in pairwise(frames):
        difference = sum(abs(a - b) for a, b in zip(previous, current)) / (255 * len(current))
        if start < at < end and difference >= CUT_THRESHOLD:
            boundaries.add(at)
    ordered = sorted(boundaries)
    scenes = []
    for start, end in pairwise(ordered):
        overlapping = [
            (i, confidence) for i, (s, e, confidence) in enumerate(indexed) if s < end and e > start
        ]
        if not overlapping and duration_ms is None:
            continue
        confidence = (
            mean(c if c is not None else 0.0 for _, c in overlapping) if overlapping else 0.0
        )
        if duration_ms and not any(start <= timestamp < end for timestamp, _ in frames):
            confidence = min(confidence, 0.5)
        scenes.append(
            Scene(
                start,
                end,
                overlapping[0][0] if overlapping else 0,
                overlapping[-1][0] + 1 if overlapping else 0,
                confidence,
            )
        )
    return scenes
