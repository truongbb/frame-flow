from __future__ import annotations
import hashlib, shutil
from dataclasses import dataclass
from pathlib import Path
from frameflow.media.probe import MediaProbe, probe_media
from frameflow.media.tools import FfmpegTools, require_ffmpeg

@dataclass(frozen=True)
class NormalizedVideo:
    path: Path
    sha256: str
    duration_ms: int
    probe: MediaProbe

def normalize_recap_input(source_path: Path, work_dir: Path, tools: FfmpegTools | None = None) -> NormalizedVideo:
    source_path = Path(source_path)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    work_dir.mkdir(parents=True, exist_ok=True)
    destination = work_dir / "normalized.mp4"
    if source_path.resolve() != destination.resolve():
        shutil.copyfile(source_path, destination)
    ffmpeg, ffprobe = require_ffmpeg(tools) if tools else (None, None)
    if ffprobe is None:
        raise RuntimeError("FFmpeg is required")
    probe = probe_media(ffprobe, destination, lambda argv, timeout_s: __import__('subprocess').run(argv, capture_output=True, timeout=timeout_s))
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    return NormalizedVideo(destination, digest, probe.duration_ms, probe)
