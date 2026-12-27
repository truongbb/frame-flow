from dataclasses import asdict, dataclass
from statistics import mean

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

    def to_dict(self):
        return asdict(self)


def sample_frames(video_path, ffmpeg, run, duration_ms):
    """Decode bounded, one-per-second grayscale frames for local analysis."""
    import tempfile
    from pathlib import Path

    size = WIDTH * HEIGHT
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "sample.gray"
        cp = run([
            str(ffmpeg), "-nostdin", "-v", "error", "-i", str(video_path),
            "-an", "-sn", "-vf", f"fps=1:start_time=0,scale={WIDTH}:{HEIGHT},format=gray",
            "-threads", "1", "-f", "rawvideo", "-y", str(target),
        ], timeout_s=1800)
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


def build_scene_map(video_path, cues, *, frames=(), duration_ms=None):
    """Segment at visual cuts and preserve uncovered intervals for review."""
    def field(cue, key, default=None):
        return cue.get(key, default) if isinstance(cue, dict) else getattr(cue, key, default)

    indexed = sorted(
        [(field(c, "start_ms"), field(c, "end_ms"), field(c, "confidence")) for c in cues],
        key=lambda item: item[0],
    )
    if duration_ms is None and not indexed:
        return []
    end = duration_ms or max(e for _, e, _ in indexed)
    start = 0 if duration_ms else indexed[0][0]
    boundaries = {start, end}
    if indexed and not duration_ms:
        for (_, previous_end, _), (next_start, _, _) in zip(indexed, indexed[1:]):
            if next_start - previous_end > 1500:
                boundaries.update((previous_end, next_start))
    for (_, previous), (at, current) in zip(frames, frames[1:]):
        difference = sum(abs(a - b) for a, b in zip(previous, current)) / (255 * len(current))
        if start < at < end and difference >= CUT_THRESHOLD:
            boundaries.add(at)
    ordered = sorted(boundaries)
    scenes = []
    for start, end in zip(ordered, ordered[1:]):
        overlapping = [(i, confidence) for i, (s, e, confidence) in enumerate(indexed)
                       if s < end and e > start]
        if not overlapping and duration_ms is None:
            continue
        confidence = mean(c if c is not None else 0.0 for _, c in overlapping) if overlapping else 0.0
        if duration_ms and not any(start <= timestamp < end for timestamp, _ in frames):
            confidence = min(confidence, 0.5)
        scenes.append(Scene(start, end, overlapping[0][0] if overlapping else 0,
                            overlapping[-1][0] + 1 if overlapping else 0, confidence))
    return scenes
