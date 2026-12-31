"""Typed render plan built from a snapshot body, and its FFmpeg argv compiler.

Pure: no filesystem access. Every file the filtergraph references is a fixed
ASCII name relative to the attempt work directory chosen by ``execute.py``; user
text (subtitles, watermark text) only reaches FFmpeg through those files.

Video filter order (fixed): orientation (FFmpeg autorotate) -> source-space masks
-> source-space crop -> horizontal mirror -> scale/pad -> ASS subtitles ->
output-space watermarks -> [preview downscale] -> trim offset and global speed.

Frames outside the kept part are dropped first, but keep their source timestamps, so masks and
subtitles need no shifting; the last step moves the kept part to output time zero.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from frameflow.domain.render import (
    CaptionLookup,
    OutputSettings,
    RenderSnapshotBody,
    followed_captions,
    trim_window,
)
from frameflow.domain.types import NormalizedRect
from frameflow.errors import MediaProbeFailed
from frameflow.media.probe import MediaProbe
from frameflow.media.render.caption_cover import (
    CAPTION_SAMPLE_STEP_MS,
    caption_windows,
    cover_pad,
    glyph_of,
    has_own_rect,
    lined_region_ids,
    lineless_dialogue_masks,
    region_caption,
)
from frameflow.media.render.encoder import EncoderChoice, encoder_args
from frameflow.media.render.geometry import (
    PixelRect,
    RenderGeometry,
    output_rect_to_pixels,
    rect_to_pixels,
    resolve_render_geometry,
)
from frameflow.media.render.subtitles import (
    drawn_line_rect,
    drawn_lines,
    line_rect,
    to_output_ms,
    unplaced_covers,
)
from frameflow.media.render.watermark_placement import (
    ImageSize,
    TextMetrics,
    resolve_watermark_rect,
    text_inset,
)

SAFE_NAME = re.compile(r"^[A-Za-z0-9_./-]+$")
SAMPLE_RATE = 48_000
PREVIEW_DURATION_MS = 60_000


@dataclass(frozen=True)
class OrientationStep:
    display_w: int
    display_h: int
    rotation: int


@dataclass(frozen=True)
class MaskStep:
    rect: PixelRect
    mode: Literal["blur", "solid"]
    blur_sigma: float | None
    fill_rgba: str | None
    start_ms: int | None = None
    end_ms: int | None = None


@dataclass(frozen=True)
class CropStep:
    rect: PixelRect


@dataclass(frozen=True)
class MirrorStep:
    pass


@dataclass(frozen=True)
class ScalePadStep:
    geometry: RenderGeometry


@dataclass(frozen=True)
class SubtitleStep:
    ass_name: str
    fonts_dir: str


@dataclass(frozen=True)
class WatermarkImageStep:
    input_index: int
    rect: PixelRect
    opacity: float
    # A placed image's rect already has the image's aspect: fit inside it and center. A rect-only
    # image keeps the stretch-to-rect scale.
    fit: bool = False


@dataclass(frozen=True)
class WatermarkTextStep:
    text_file: str
    font_file: str
    rect: PixelRect
    opacity: float
    font_color: str = "#FFFFFFFF"
    outline_color: str = "#000000FF"
    outline_px: float = 2.0
    font_size_px: int | None = None
    # Where drawtext's origin sits inside the rect: (0, 0) unless the watermark has a placement.
    text_x: int = 0
    text_y: int = 0


@dataclass(frozen=True)
class PreviewScaleStep:
    width: int
    height: int


@dataclass(frozen=True)
class SpeedStep:
    speed: float
    start_ms: int = 0  # source time that becomes output time zero


VideoStep = (
    OrientationStep
    | MaskStep
    | CropStep
    | MirrorStep
    | ScalePadStep
    | SubtitleStep
    | WatermarkImageStep
    | WatermarkTextStep
    | PreviewScaleStep
    | SpeedStep
)

_STEP_NAMES: dict[type, str] = {
    OrientationStep: "orientation",
    MaskStep: "mask",
    CropStep: "crop",
    MirrorStep: "mirror",
    ScalePadStep: "scale_pad",
    SubtitleStep: "subtitles",
    WatermarkImageStep: "watermark_image",
    WatermarkTextStep: "watermark_text",
    PreviewScaleStep: "preview_scale",
    SpeedStep: "speed",
}


@dataclass(frozen=True)
class AudioSource:
    input_index: int
    volume: float
    role: Literal["original", "background", "vocals", "voice", "silence", "music"]
    # Absolute stream index inside the input (None = its first audio stream) and the
    # signed offset of that stream from source time zero (the selected video start).
    stream_index: int | None = None
    start_offset_ms: int = 0


@dataclass(frozen=True)
class RenderInputs:
    """File names relative to the attempt work dir (produced by ``execute`` materialize)."""

    source: str
    voice_track: str | None
    background: str | None
    vocals: str | None
    watermark_images: Mapping[str, str]  # watermark id -> file name
    ass_name: str
    fonts_dir: str
    font_file: str
    watermark_text_files: Mapping[str, str]  # watermark id -> file name
    music: str | None = None
    watermark_font_files: Mapping[str, str] | None = None
    # Measured by ``execute`` materialize so the plan stays pure; read only for watermarks that
    # have a ``placement``.
    watermark_image_sizes: Mapping[str, tuple[int, int]] | None = None  # id -> (width, height)
    watermark_text_metrics: Mapping[str, TextMetrics] | None = None


@dataclass(frozen=True)
class RenderPlan:
    input_args: list[list[str]]  # one argv fragment per input, in index order
    video_steps: list[VideoStep]
    audio_sources: list[AudioSource]
    speed: float
    # Always the final-resolution geometry; encoded dimensions may be reduced for previews.
    geometry: RenderGeometry
    encoded_width: int
    encoded_height: int
    source_duration_ms: int
    expected_duration_ms: int
    preview: bool
    video_stream_index: int = 0  # absolute index of the probe-selected video stream
    trim_start_ms: int = 0
    trim_end_ms: int | None = None  # None: the source's own end
    music: AudioSource | None = None  # in output time: looped, never sped up or trimmed


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def build_render_plan(
    body: RenderSnapshotBody,
    *,
    probe: MediaProbe,
    inputs: RenderInputs,
    preview: bool,
    subtitle_font_path: Path | None = None,
) -> RenderPlan:
    """``subtitle_font_path``: the uploaded subtitle font, if any, which the covers measure the
    Vietnamese lines with, as ``place_subtitles`` does when it places them."""
    if probe.video is None or probe.display_width is None or probe.display_height is None:
        raise MediaProbeFailed("The source has no video stream")
    spec = body.render_spec
    transform = spec.transform
    display_w, display_h = probe.display_width, probe.display_height
    # Preview is a quick quality check, never an accidental full-video render.
    speed = transform.speed
    start_ms, end_ms = trim_window(transform, probe.duration_ms)
    if preview:
        end_ms = min(end_ms, start_ms + round(PREVIEW_DURATION_MS * speed))
    trimmed = start_ms > 0 or end_ms < probe.duration_ms
    # Source time that has to be read: everything up to the end of the kept part.
    duration_ms = end_ms

    input_args: list[list[str]] = [["-i", inputs.source]]
    audio_sources: list[AudioSource] = []
    mix = spec.audio
    mode = str(mix.music_mode)

    def add_input(fragment: list[str]) -> int:
        input_args.append(fragment)
        return len(input_args) - 1

    music: list[AudioSource] = []
    if mode == "original":
        if probe.audio:
            original = probe.audio[0]
            music.append(
                AudioSource(
                    0,
                    mix.original_volume,
                    "original",
                    stream_index=original.index,
                    start_offset_ms=original.source_start_ms,
                )
            )
        else:
            silence = add_input(
                [
                    "-f",
                    "lavfi",
                    "-t",
                    _seconds(duration_ms),
                    "-i",
                    f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                ]
            )
            music.append(AudioSource(silence, mix.original_volume, "silence"))
    voice_index = add_input(["-i", inputs.voice_track]) if inputs.voice_track else None
    if mode in ("background_only", "background_plus_vocals"):
        if inputs.background is None:
            raise ValueError("Music mode needs the separated background stem")
        music.append(
            AudioSource(add_input(["-i", inputs.background]), mix.original_volume, "background")
        )
    if mode == "background_plus_vocals":
        if inputs.vocals is None:
            raise ValueError("Music mode needs the separated vocals stem")
        music.append(AudioSource(add_input(["-i", inputs.vocals]), mix.vocals_volume, "vocals"))
    audio_sources.extend(music)
    if voice_index is not None:
        audio_sources.append(AudioSource(voice_index, mix.voice_volume, "voice"))
    added_music = None
    if mix.music_artifact_id is not None:
        if inputs.music is None:
            raise ValueError("The added music file is missing")
        added_music = AudioSource(
            add_input(["-stream_loop", "-1", "-i", inputs.music]), mix.music_volume, "music"
        )

    steps: list[VideoStep] = [
        OrientationStep(display_w=display_w, display_h=display_h, rotation=probe.video.rotation)
    ]
    geometry = resolve_render_geometry(display_w, display_h, transform, preview=False)
    region_by_mask = {r.mask_id: r for r in spec.subtitle_regions if r.mask_id}
    style = spec.subtitle_style
    main_segments = [s for s in body.segments if getattr(s, "region_id", None) is None]
    translated = [s for s in main_segments if (s.translated_text or "").strip()]
    aspect = display_h / display_w if display_w else 1.0
    font_path = subtitle_font_path
    # A line with a background: its box is grown to hold the caption it replaces (see
    # ``place_subtitles``), so the cover under it stays on the caption's own glyphs and never
    # shows around the box. Bare text has no box: its cover is as wide as the text as well.
    boxed = style.background_rgba is not None

    def lines_in(
        placement: NormalizedRect, start: int | None, end: int | None, line_style: Any = style,
        segments: Sequence[Any] = translated,
    ) -> list[NormalizedRect]:
        """Where the Vietnamese lines shown during [start, end) are drawn in ``placement``."""
        drawn = (
            drawn_line_rect(placement, s.translated_text, line_style, geometry, font_path)
            for s in segments
            if s.translated_text and (start is None or end is None or (s.end_ms > start and s.start_ms < end))
        )
        return [r for r in drawn if r is not None]

    lineless = {m.id for m in lineless_dialogue_masks(spec, lined_region_ids(body.segments))}
    for mask in spec.masks:
        if not mask.enabled:
            continue
        region = region_by_mask.get(mask.id)
        if region is not None and not region.enabled:
            continue
        areas: list[tuple[NormalizedRect, int | None, int | None]]
        if region is not None and mask.id in lineless:
            # A dialogue region whose lines are back in the main track: the main lines replace
            # its captions, so each one is blurred where and while it is on (the main lines'
            # boxes hold these covers, see ``place_subtitles``).
            areas = [
                (cover_pad(k.rect, glyph_of(k), aspect), start, end)
                for k, (start, end) in zip(
                    mask.keyframes, caption_windows(mask.keyframes, probe.duration_ms), strict=True
                )
                if end > start
            ]
            if not areas:
                continue
        elif region is not None:
            region_segments = [s for s in body.segments if getattr(s, "region_id", None) == region.id]
            windows = [
                (s.start_ms, min(s.end_ms, probe.duration_ms))
                for s in region_segments
                if min(s.end_ms, probe.duration_ms) > s.start_ms
            ]
            region_style = region.style or style
            if region_style.background_rgba is not None:
                region_segments = []  # as below: the line's own box holds this cover
            areas = [
                (
                    _cover_rect(
                        *region_caption(region, mask, start, end),
                        lines_in(region.rect, start, end, region_style, region_segments),
                        aspect=aspect,
                    ),
                    start,
                    end,
                )
                for start, end in windows
            ]
            areas = _merged_areas(
                areas, touch_ms=0 if region_style.background_rgba is not None else WINDOW_TOUCH_MS
            )
            if not areas:
                continue
        elif mask.id == spec.subtitle_box_mask_id:
            placement = spec.subtitle_box or mask.rect
            unplaced: list[tuple[NormalizedRect, int | None, int | None]] = [
                (c.rect, c.start_ms, c.end_ms)
                for c in unplaced_covers(
                    spec, body.segments, geometry, font_path=font_path,
                    duration_ms=probe.duration_ms, aspect=aspect,
                )
            ]
            if captions := followed_captions(spec):
                # Each caption is covered where it is; its Vietnamese line is drawn on it.
                times = caption_windows(captions, probe.duration_ms)
                lookup = CaptionLookup(captions)
                placed: dict[int, list[Any]] = {}
                for s in () if boxed else translated:
                    best = lookup.longest_overlap(s.start_ms, s.end_ms)
                    if best is not None:
                        placed.setdefault(best, []).append(s)
                areas = []
                for index, (k, (start, end)) in enumerate(zip(captions, times, strict=True)):
                    lines = [
                        r
                        for s in placed.get(index, [])
                        if (
                            r := drawn_line_rect(
                                line_rect(k.rect), s.translated_text, style, geometry, font_path
                            )
                        )
                        is not None
                    ]
                    areas.append((_cover_rect(k.rect, glyph_of(k), lines, aspect=aspect), start, end))
            elif mask.keyframes:
                # Each caption at its own place: as tall as its glyphs; under bare text as wide
                # as the line over it too. Under a background, the line's box holds it, and a
                # caption whose place is unknown is covered only where a box is drawn over it.
                windows = caption_windows(mask.keyframes, probe.duration_ms)
                drawn = drawn_lines(placement, translated, style, geometry, font_path)
                areas = []
                for k, (start, end) in zip(mask.keyframes, windows, strict=True):
                    if has_own_rect(k, spec, mask):
                        lines = [] if boxed else drawn.during(start, end)
                        areas.append((_cover_rect(k.rect, glyph_of(k), lines, aspect=aspect), start, end))
                    elif not boxed:
                        areas.append((_cover_rect(k.rect, 0.0, drawn.during(start, end)), start, end))
                areas += unplaced
            elif boxed and translated:
                # A box without caption positions under a line with a background (automatic or
                # drawn by the user): only where, and as long as, a line's box is drawn over it.
                areas = list(unplaced)
            elif spec.subtitle_box_user_set or not main_segments:
                # A box the user drew on purpose, or no subtitle timing to go by: always on.
                areas = [(_cover_rect(mask.rect, 0.0, lines_in(placement, None, None)), None, None)]
            else:
                # An automatic box without caption positions: on around each subtitle line.
                spans = _merged(
                    [
                        (
                            max(0, s.start_ms - CAPTION_SAMPLE_STEP_MS),
                            min(s.end_ms + LINE_TAIL_MS, probe.duration_ms),
                        )
                        for s in main_segments
                    ]
                )
                areas = [
                    (_cover_rect(mask.rect, 0.0, lines_in(placement, start, end)), start, end)
                    for start, end in spans
                ]
            # Under a background, the box is on exactly when each cover is: no joining across
            # a gap the box does not bridge.
            areas = _merged_areas(areas, touch_ms=0 if boxed else WINDOW_TOUCH_MS)
            if not areas:
                continue
        else:
            windows = caption_windows(mask.keyframes, probe.duration_ms)
            areas = [
                (cover_pad(k.rect, glyph_of(k), aspect), start, end)
                for k, (start, end) in zip(mask.keyframes, windows, strict=True)
            ]
        if not areas:
            areas = [(mask.rect, None, None)]
        for area, area_start, area_end in areas:
            if (
                area_start is not None
                and area_end is not None
                and (area_end <= start_ms or area_start >= end_ms)
            ):
                # Never on in the rendered part (a preview is 60 s): it would only cost time.
                continue
            px = rect_to_pixels(area, display_w, display_h)
            if px is None:
                continue
            steps.append(
                MaskStep(
                    px,
                    "blur" if str(mask.mode) == "blur" else "solid",
                    float(mask.blur_radius or 1) if str(mask.mode) == "blur" else None,
                    mask.fill_rgba,
                    area_start,
                    area_end,
                )
            )
    crop = PixelRect(geometry.crop_x, geometry.crop_y, geometry.crop_width, geometry.crop_height)
    if crop != PixelRect(0, 0, display_w, display_h):
        steps.append(CropStep(crop))
    if transform.mirror:
        steps.append(MirrorStep())
    steps.append(ScalePadStep(geometry))
    if any(s.translated_text and s.translated_text.strip() for s in body.segments):
        steps.append(SubtitleStep(inputs.ass_name, inputs.fonts_dir))
    image_sizes = inputs.watermark_image_sizes or {}
    text_metrics = inputs.watermark_text_metrics or {}
    for wm in spec.watermarks:
        if not wm.enabled:
            continue
        # Placement resolves against the full output frame (final geometry, also for a preview,
        # whose downscale comes after the watermarks). No placement: the stored rect.
        size = image_sizes.get(wm.id)
        resolved = resolve_watermark_rect(
            wm,
            geometry.output_width,
            geometry.output_height,
            image_size=ImageSize(*size) if size else None,
            measure=lambda w: text_metrics.get(w.id),
        )
        watermark_rect = output_rect_to_pixels(resolved, geometry.output_width, geometry.output_height)
        if str(wm.kind) == "image":
            index = add_input(["-loop", "1", "-i", inputs.watermark_images[wm.id]])
            steps.append(
                WatermarkImageStep(index, watermark_rect, wm.opacity, fit=wm.placement is not None)
            )
        else:
            inset_x, inset_y = text_inset(wm)
            steps.append(
                WatermarkTextStep(
                    inputs.watermark_text_files[wm.id],
                    (inputs.watermark_font_files or {}).get(wm.id, inputs.font_file), watermark_rect, wm.opacity,
                    wm.font_color or "#FFFFFFFF", wm.outline_color or "#000000FF",
                    wm.outline_px if wm.outline_px is not None else 2.0,
                    wm.font_size_px,
                    round(inset_x),
                    round(inset_y),
                )
            )
    encoded_w, encoded_h = geometry.output_width, geometry.output_height
    if preview:
        reduced = resolve_render_geometry(display_w, display_h, transform, preview=True)
        encoded_w, encoded_h = reduced.output_width, reduced.output_height
        if (encoded_w, encoded_h) != (geometry.output_width, geometry.output_height):
            steps.append(PreviewScaleStep(encoded_w, encoded_h))
    if speed != 1.0 or start_ms > 0:
        steps.append(SpeedStep(speed, start_ms))

    return RenderPlan(
        input_args=input_args,
        video_steps=steps,
        audio_sources=audio_sources,
        speed=speed,
        geometry=geometry,
        encoded_width=encoded_w,
        encoded_height=encoded_h,
        source_duration_ms=duration_ms,
        expected_duration_ms=to_output_ms(end_ms - start_ms, speed),
        preview=preview,
        video_stream_index=probe.video.index,
        trim_start_ms=start_ms,
        trim_end_ms=end_ms if trimmed else None,
        music=added_music,
    )


def plan_step_names(plan: RenderPlan) -> list[str]:
    return [_STEP_NAMES[type(step)] for step in plan.video_steps]


def _safe(name: str) -> str:
    if not SAFE_NAME.match(name) or name.startswith(("-", "/")) or ".." in name.split("/"):
        raise ValueError(f"Unsafe file name for FFmpeg: {name!r}")
    return name


def _num(value: float) -> str:
    return f"{value:g}"


def _drawbox_color(rgba: str | None) -> str:
    value = (rgba or "#000000FF").lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", value):
        raise ValueError(f"Invalid mask color {rgba!r}")
    alpha = int(value[6:8], 16) / 255 if len(value) == 8 else 1.0
    return f"0x{value[:6].upper()}@{alpha:.4f}"


# Without caption positions, a subtitle line's burned-in caption may outlast its timing.
LINE_TAIL_MS = 500
# Windows this close are one: an end and a start rounded to different milliseconds.
WINDOW_TOUCH_MS = 40


def _merged(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(windows):
        if end <= start:
            continue
        if merged and start <= merged[-1][1] + WINDOW_TOUCH_MS:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def _merged_areas(
    areas: list[tuple[NormalizedRect, int | None, int | None]],
    *,
    touch_ms: int = WINDOW_TOUCH_MS,
) -> list[tuple[NormalizedRect, int | None, int | None]]:
    """Join timed areas with the same rect whose windows overlap or touch; drop empty ones.
    An area on the whole time (no window) is kept as it is."""
    out: list[tuple[NormalizedRect, int | None, int | None]] = [
        a for a in areas if a[1] is None or a[2] is None
    ]
    timed = sorted(
        (a for a in areas if a[1] is not None and a[2] is not None and a[2] > a[1]),
        key=lambda a: (a[1] or 0, a[2] or 0),
    )
    first_timed = len(out)
    for rect, start, end in timed:
        assert start is not None and end is not None
        joined = False
        for i in range(len(out) - 1, first_timed - 1, -1):
            prior_rect, prior_start, prior_end = out[i]
            assert prior_start is not None and prior_end is not None
            if prior_end + touch_ms < start:
                break
            if prior_rect == rect:
                out[i] = (rect, prior_start, max(prior_end, end))
                joined = True
                break
        if not joined:
            out.append((rect, start, end))
    return out


def _cover_rect(
    caption: NormalizedRect,
    glyph: float,
    lines: Sequence[NormalizedRect],
    *,
    aspect: float = 1.0,
) -> NormalizedRect:
    """The blur for one caption: exactly as tall as its glyphs (padded a little), and as wide
    as the caption or the bare Vietnamese line drawn over it, whichever reaches further. A line
    drawn elsewhere (no vertical overlap) keeps its own outline and needs no blur."""
    rect = cover_pad(caption, glyph, aspect)
    left, right = rect.x, rect.x + rect.width
    for line in lines:
        if line.y < rect.y + rect.height and line.y + line.height > rect.y:
            left, right = min(left, line.x), max(right, line.x + line.width)
    if (left, right) == (rect.x, rect.x + rect.width):
        return rect
    return rect.model_copy(update={"x": left, "width": right - left})


def _even_aligned(r: PixelRect, frame_w: int, frame_h: int) -> PixelRect:
    """Outward to even x/y/right/bottom edges, kept inside the frame."""
    x0, y0 = r.x - r.x % 2, r.y - r.y % 2
    x1 = min(r.x + r.w + (r.x + r.w) % 2, frame_w or r.x + r.w)
    y1 = min(r.y + r.h + (r.y + r.h) % 2, frame_h or r.y + r.h)
    return PixelRect(x0, y0, max(1, x1 - x0), max(1, y1 - y0))


def _video_graph(plan: RenderPlan) -> list[str]:
    chains: list[str] = []
    # Source time zero is the selected video stream's first frame (attached artwork skipped).
    current = f"[0:{plan.video_stream_index}]"
    counter = 0
    frame_w = frame_h = 0

    def label() -> str:
        nonlocal counter
        counter += 1
        return f"[v{counter}]"

    def push(filters: str) -> None:
        nonlocal current
        out = label()
        chains.append(f"{current}{filters}{out}")
        current = out

    def masks(group: list[MaskStep]) -> None:
        # Every blur region branches from ONE split of the unmasked frame. Splitting each
        # blur's output again nests the graph so deeply that FFmpeg's cost grows
        # exponentially (caption-tracking masks give dozens of keyframes).
        nonlocal current
        blurs = [m for m in group if m.mode == "blur"]
        regions: list[str] = []
        if blurs:
            base, regions = label(), [label() for _ in blurs]
            chains.append(f"{current}split={len(blurs) + 1}{base}{''.join(regions)}")
            current = base
        for step in group:
            r = step.rect
            enable = (
                f":enable='gte(t,{_seconds(step.start_ms)})*lt(t,{_seconds(step.end_ms)})'"
                if step.start_ms is not None and step.end_ms is not None
                else ""
            )
            if step.mode == "blur":
                # overlay snaps x/y to the chroma grid; grow the region to even edges.
                r = _even_aligned(r, frame_w, frame_h)
                blurred = label()
                chains.append(
                    f"{regions.pop(0)}crop={r.w}:{r.h}:{r.x}:{r.y}:exact=1,"
                    # Blur only while the cover is shown; off, its frames pass through unseen.
                    f"gblur=sigma={_num(step.blur_sigma or 1.0)}{enable}{blurred}"
                )
                push_out = label()
                chains.append(f"{current}{blurred}overlay=x={r.x}:y={r.y}{enable}{push_out}")
                current = push_out
            else:
                push(
                    f"drawbox=x={r.x}:y={r.y}:w={r.w}:h={r.h}"
                    f":color={_drawbox_color(step.fill_rgba)}:t=fill{enable}"
                )

    steps = plan.video_steps
    index = 0
    while index < len(steps):
        step = steps[index]
        index += 1
        if isinstance(step, OrientationStep):
            # FFmpeg's default input autorotation applies the display matrix.
            frame_w, frame_h = step.display_w, step.display_h
            kept = ""
            if plan.trim_end_ms is not None:
                kept = (
                    f",trim=start={_seconds(plan.trim_start_ms)}:end={_seconds(plan.trim_end_ms)}"
                )
            push(f"setpts=PTS-STARTPTS{kept}")
            continue
        if isinstance(step, MaskStep):
            group = [step]
            while index < len(steps) and isinstance(steps[index], MaskStep):
                group.append(steps[index])  # type: ignore[arg-type]
                index += 1
            masks(group)
        elif isinstance(step, CropStep):
            r = step.rect
            push(f"crop={r.w}:{r.h}:{r.x}:{r.y}:exact=1")
        elif isinstance(step, MirrorStep):
            push("hflip")
        elif isinstance(step, ScalePadStep):
            g = step.geometry
            push(
                f"scale={g.content_width}:{g.content_height},"
                f"pad={g.output_width}:{g.output_height}:{g.content_x}:{g.content_y}:black,"
                "setsar=1"
            )
        elif isinstance(step, SubtitleStep):
            push(f"subtitles=filename={_safe(step.ass_name)}:fontsdir={_safe(step.fonts_dir)}")
        elif isinstance(step, WatermarkImageStep):
            r = step.rect
            mark, out = label(), label()
            fitted = ":force_original_aspect_ratio=decrease" if step.fit else ""
            chains.append(
                f"[{step.input_index}:v:0]scale={r.w}:{r.h}{fitted},format=rgba,"
                f"colorchannelmixer=aa={_num(step.opacity)}{mark}"
            )
            # ``w``/``h`` are the overlay's own size, so a fitted image sits centered in its rect.
            at = (
                f"x={r.x}+floor(({r.w}-w)/2):y={r.y}+floor(({r.h}-h)/2)"
                if step.fit
                else f"x={r.x}:y={r.y}"
            )
            chains.append(f"{current}{mark}overlay={at}:eof_action=pass:shortest=1{out}")
            current = out
        elif isinstance(step, WatermarkTextStep):
            r = step.rect
            def draw_color(value: str, alpha: float) -> str:
                raw = value.lstrip("#")
                if not re.fullmatch(r"[0-9A-Fa-f]{8}", raw):
                    raise ValueError(f"Invalid watermark color {value!r}")
                return f"0x{raw[:6].upper()}@{int(raw[6:8], 16) / 255 * alpha:g}"
            # Draw on a patch of the frame so overflow is clipped to the same box as the live preview.
            base, patch, marked, out = label(), label(), label(), label()
            chains.append(f"{current}format=yuv444p,split=2{base}{patch}")
            chains.append(
                f"{patch}crop={r.w}:{r.h}:{r.x}:{r.y}:exact=1,"
                f"drawtext=textfile={_safe(step.text_file)}:fontfile={_safe(step.font_file)}"
                f":expansion=none:fontsize={step.font_size_px or max(1, round(r.h * 0.8))}:x={step.text_x}:y={step.text_y}"
                f":fontcolor={draw_color(step.font_color, step.opacity)}"
                f":borderw={max(0, round(step.outline_px))}:bordercolor={draw_color(step.outline_color, step.opacity)}{marked}"
            )
            chains.append(f"{base}{marked}overlay=x={r.x}:y={r.y}:format=auto:eof_action=pass:shortest=1{out}")
            current = out
        elif isinstance(step, PreviewScaleStep):
            push(f"scale={step.width}:{step.height},setsar=1")
        elif isinstance(step, SpeedStep):
            shifted = f"(PTS-{_seconds(step.start_ms)}/TB)" if step.start_ms else "PTS"
            push(
                f"setpts={shifted}/{_num(step.speed)}" if step.speed != 1.0 else f"setpts={shifted}"
            )
    if chains:
        chains[-1] = chains[-1][: -len(current)] + "[vout]"
    else:
        chains.append(f"{current}null[vout]")
    return chains


def _align_audio(start_offset_ms: int) -> str:
    """Move an audio stream onto source time (source zero = the selected video start)."""
    if start_offset_ms > 0:
        return f"asetpts=PTS-STARTPTS,adelay={start_offset_ms}:all=1"
    if start_offset_ms < 0:
        # atrim works on timestamps: rebase first so the pre-roll is measured from
        # the stream's first sample, then rebase the trimmed result again.
        return (
            f"asetpts=PTS-STARTPTS,atrim=start={abs(start_offset_ms) / 1000:.3f},"
            "asetpts=PTS-STARTPTS"
        )
    return "asetpts=PTS-STARTPTS"


def _audio_graph(plan: RenderPlan) -> list[str]:
    if not plan.audio_sources:
        raise ValueError("A render needs at least one audio source")
    seconds = _seconds(plan.source_duration_ms)
    chains = []
    labels = []
    for i, source in enumerate(plan.audio_sources):
        stream = "a:0" if source.stream_index is None else str(source.stream_index)
        chains.append(
            f"[{source.input_index}:{stream}]{_align_audio(source.start_offset_ms)},"
            f"aformat=sample_rates={SAMPLE_RATE}"
            f":channel_layouts=stereo,volume={_num(source.volume)},apad,"
            f"atrim=duration={seconds}[a{i}]"
        )
        labels.append(f"[a{i}]")
    after = (
        f",atrim=start={_seconds(plan.trim_start_ms)},asetpts=PTS-STARTPTS"
        if plan.trim_start_ms
        else ""
    )
    after += f",atempo={_num(plan.speed)}" if plan.speed != 1.0 else ""
    music = plan.music
    chains.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first{after}"
        f"{'[mix]' if music else '[aout]'}"
    )
    if music is not None:
        # Joined after the speed change, so the music keeps its own tempo and starts with the output.
        chains.append(
            f"[{music.input_index}:a:0]aformat=sample_rates={SAMPLE_RATE}:channel_layouts=stereo,"
            f"volume={_num(music.volume)},atrim=duration={_seconds(plan.expected_duration_ms)}[music]"
        )
        chains.append("[mix][music]amix=inputs=2:normalize=0:duration=first[aout]")
    return chains


def compile_ffmpeg_argv(
    plan: RenderPlan,
    *,
    ffmpeg: Path,
    encoder: EncoderChoice,
    output: OutputSettings,
    output_name: str,
    progress_name: str,
) -> list[str]:
    """argv for one render; run with ``cwd`` = the attempt work directory."""
    input_argv: list[str] = []
    for fragment in plan.input_args:
        lavfi = "-f" in fragment and fragment[fragment.index("-f") + 1] == "lavfi"
        if not lavfi:
            _safe(fragment[fragment.index("-i") + 1])
        input_argv.extend(fragment)
    graph = ";".join([*_video_graph(plan), *_audio_graph(plan)])
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-n",
        "-progress",
        _safe(progress_name),
        *input_argv,
        "-filter_complex",
        graph,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        *encoder_args(encoder, output, preview=plan.preview),
        "-c:a",
        "aac",
        "-b:a",
        "96k" if plan.preview else "192k",
        "-movflags",
        "+faststart",
        *(["-t", _seconds(plan.expected_duration_ms)] if plan.preview else []),
        "-f",
        "mp4",
        _safe(output_name),
    ]
