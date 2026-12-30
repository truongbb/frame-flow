"""Locate captions without replacing the active subtitles or generated audio."""

from __future__ import annotations

import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

from frameflow.api.schemas.editor import SubtitleRegionResponse
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.render import MaskKeyframe
from frameflow.domain.types import NormalizedRect
from frameflow.errors import BackendUnavailable, NotFound, ValidationFailed
from frameflow.jobs.priority import run_background
from frameflow.media.extraction.backends import default_backend_registry
from frameflow.media.extraction.cover import main_region_keyframes
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_existing_project_file


def sample_regions(
    ffmpeg: Path, video: Path, backend: Any, spans: list[tuple[int, int]], hint: NormalizedRect
) -> list[MaskKeyframe]:
    """Sample at most eight caption midpoints in display orientation."""
    import numpy as np
    from PIL import Image

    samples = spans if len(spans) <= 8 else [spans[(len(spans) - 1) * i // 7] for i in range(8)]
    found: list[MaskKeyframe] = []
    for start, end in samples:
        cp = run_background(
            [str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error",
             "-ss", str((start + end) / 2000), "-i", str(video), "-frames:v", "1",
             "-vf", "scale=w='min(960,iw)':h=-2", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            timeout_s=10,
        )
        if cp.returncode or not cp.stdout:
            raise ValidationFailed("Could not read video frames to locate subtitles")
        with Image.open(BytesIO(cp.stdout)) as image:
            # RapidOCR receives BGR, matching the existing extraction pipeline.
            frame = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
        result = backend.recognize_subtitles(frame, hint)
        bounds = backend.last_subtitle_bounds
        if result.text.strip() and bounds is not None:
            found.append(MaskKeyframe(start_ms=start, end_ms=end, rect=bounds))
    return found


def detect_caption_region(ctx: Any, project: Any, source_id: str) -> SubtitleRegionResponse:
    from frameflow.api.routes.tools import get_model_registry

    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    if not source.source_path or not source.duration_ms:
        raise ValidationFailed("Download the source video before locating subtitles")
    video = resolve_existing_project_file(Path(project.root_path), source.source_path)
    registry = get_model_registry(ctx)
    model_id = registry.default_model_id("ocr")
    if model_id is None:
        raise BackendUnavailable("Install an OCR model in Settings to locate subtitles")
    backend = default_backend_registry().load_ocr(
        registry.get_spec(model_id), registry.require_installed(model_id)
    )
    if not callable(getattr(backend, "recognize_subtitles", None)):
        raise BackendUnavailable("The installed OCR model cannot locate subtitle positions")
    segments = list_active_segments(conn, source.active_extraction_id) if source.active_extraction_id else []
    spans = [(s.start_ms, s.end_ms) for s in segments]
    if not spans:
        spans = [(source.duration_ms * i // 8, source.duration_ms * (i + 1) // 8) for i in range(8)]
    spec = get_render_spec(conn, source.id)
    hint = spec.value.subtitle_box if spec else None
    ffmpeg, _ = resolve_ffmpeg_tools(ctx.settings).require()
    try:
        positions = sample_regions(
            ffmpeg, video, backend, spans,
            hint or NormalizedRect(x=0, y=0.5, width=1, height=0.4),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValidationFailed("Reading video frames took too long. Try again.") from exc
    found = detection_keyframes(spans, positions)
    if found is None:
        raise NotFound("Could not find visible captions in the sampled frames. Adjust the subtitle box manually.")
    region, keyframes = found
    # Geometry-only result: the user applies/saves this draft; no extraction, text,
    # approval, editor revision or voice data is modified by detection.
    return SubtitleRegionResponse(subtitle_box=region, keyframes=keyframes)


def detection_keyframes(
    spans: list[tuple[int, int]], positions: list[MaskKeyframe]
) -> tuple[NormalizedRect, list[MaskKeyframe]] | None:
    """The subtitle box and one cover keyframe per span: the caption sampled in it, at its own
    place. A span with no sampled caption of its own does not know where its caption is: it gets
    the region (a placement), which the render treats as "place unknown" and the extraction's
    OCR positions can replace later, never a guessed envelope of a few samples."""
    found = main_region_keyframes(tuple(positions))
    if found is None:
        return None
    region, captions = found
    observed = {(k.start_ms, k.end_ms): k for k in captions}
    return region, [
        observed.get((start, end)) or MaskKeyframe(start_ms=start, end_ms=end, rect=region)
        for start, end in spans
    ]
