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
    MaskKeyframe,
    OutputSettings,
    RenderSnapshotBody,
    followed_captions,
    trim_window,
)
from frameflow.domain.types import NormalizedRect
from frameflow.errors import MediaProbeFailed
from frameflow.media.probe import MediaProbe
from frameflow.media.render.encoder import EncoderChoice, encoder_args
from frameflow.media.render.geometry import (
    PixelRect,
    RenderGeometry,
    output_rect_to_pixels,
    rect_to_pixels,
    resolve_render_geometry,
)
from frameflow.media.render.subtitles import expanded_subtitle_rect, to_output_ms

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
    body: RenderSnapshotBody, *, probe: MediaProbe, inputs: RenderInputs, preview: bool
) -> RenderPlan:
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
    for mask in spec.masks:
        if not mask.enabled:
            continue
        region = region_by_mask.get(mask.id)
        if region is not None and not region.enabled:
            continue
        region_segments = [s for s in body.segments if getattr(s, "region_id", None) == (region.id if region else None)] if region else []
        if region is not None:
            windows = _merged([(s.start_ms, min(s.end_ms, probe.duration_ms)) for s in region_segments])
        else:
            windows = _caption_windows(mask.keyframes, body.segments, probe.duration_ms)
        areas: list[tuple[NormalizedRect, int | None, int | None]]
        if region is not None:
            areas = []
            for start, end in windows:
                rect = region.rect
                for s in region_segments:
                    if s.translated_text and s.end_ms > start and s.start_ms < end:
                        rect = expanded_subtitle_rect(rect, s.translated_text, region.style or spec.subtitle_style, geometry)
                areas.append((rect, start, end))
            if not areas:
                continue
        elif mask.id == spec.subtitle_box_mask_id:
            # The one subtitle region: its own rect, on while a caption or line is shown there.
            areas = [(mask.rect, start, end) for start, end in _merged(windows)]
            if captions := followed_captions(spec):
                times = _caption_windows(captions, body.segments, probe.duration_ms)
                areas = []
                for k, (start, end) in zip(captions, times, strict=True):
                    rect = _line_rect(k.rect)
                    for s in body.segments:
                        if s.translated_text and min(s.end_ms, k.end_ms) > max(s.start_ms, k.start_ms):
                            rect = expanded_subtitle_rect(rect, s.translated_text, spec.subtitle_style, geometry)
                    areas.append((_caption_margin(rect), start, end))
            else:
                # The translated cue is rendered in the fixed box.  Expand the blur to the
                # measured line width when its Vietnamese text is wider than the OCR box.
                expanded: list[tuple[NormalizedRect, int | None, int | None]] = []
                for area, area_start, area_end in areas:
                    texts = [
                        s.translated_text for s in body.segments
                        if s.translated_text and (area_start is None or area_end is None or (s.end_ms > area_start and s.start_ms < area_end))
                    ]
                    rect = area
                    for text in texts:
                        rect = expanded_subtitle_rect(rect, text, spec.subtitle_style, geometry)
                    expanded.append((rect, area_start, area_end))
                areas = expanded
        else:
            areas = [
                (_caption_margin(k.rect), start, end)
                for k, (start, end) in zip(mask.keyframes, windows, strict=True)
            ]
        if not areas:
            areas = [(mask.rect, None, None)]
            if mask.id == spec.subtitle_box_mask_id and not followed_captions(spec):
                for i, (area, area_start, area_end) in enumerate(areas):
                    rect = area
                    for text in (s.translated_text for s in body.segments if s.translated_text):
                        rect = expanded_subtitle_rect(rect, text, spec.subtitle_style, geometry)
                    areas[i] = (rect, area_start, area_end)
        for area, area_start, area_end in areas:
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
    for wm in spec.watermarks:
        if not wm.enabled:
            continue
        watermark_rect = output_rect_to_pixels(wm.rect, geometry.output_width, geometry.output_height)
        if str(wm.kind) == "image":
            index = add_input(["-loop", "1", "-i", inputs.watermark_images[wm.id]])
            steps.append(WatermarkImageStep(index, watermark_rect, wm.opacity))
        else:
            steps.append(
                WatermarkTextStep(
                    inputs.watermark_text_files[wm.id],
                    (inputs.watermark_font_files or {}).get(wm.id, inputs.font_file), watermark_rect, wm.opacity,
                    wm.font_color or "#FFFFFFFF", wm.outline_color or "#000000FF",
                    wm.outline_px if wm.outline_px is not None else 2.0,
                    wm.font_size_px,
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


CAPTION_SAMPLE_SLACK_MS = 500  # OCR samples at 2 fps: a caption may show 0.5 s either side


def _caption_windows(
    keyframes: Sequence[MaskKeyframe], segments: Sequence[Any], duration_ms: int | None
) -> list[tuple[int, int]]:
    """When each caption blur is on: its keyframe widened by the sampling slack and by the
    span of every translated line placed on it (the line it overlaps most)."""
    windows = [
        [max(0, k.start_ms - CAPTION_SAMPLE_SLACK_MS), k.end_ms + CAPTION_SAMPLE_SLACK_MS]
        for k in keyframes
    ]
    lookup = CaptionLookup(keyframes)
    for seg in segments:
        if not (seg.translated_text or "").strip():
            continue
        best = lookup.longest_overlap(seg.start_ms, seg.end_ms)
        if best is not None:
            windows[best][0] = min(windows[best][0], seg.start_ms)
            windows[best][1] = max(windows[best][1], seg.end_ms)
    if duration_ms:
        for w in windows:
            w[1] = min(w[1], duration_ms)
    return [(a, b) for a, b in windows]


def _merged(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def _caption_margin(rect: NormalizedRect) -> NormalizedRect:
    """Grow an OCR caption box (it hugs the glyphs) so the blur also hides stroke edges."""
    pad_y = rect.height * 0.35
    pad_x = rect.height * 0.25 + 0.01
    left, top = max(0.0, rect.x - pad_x), max(0.0, rect.y - pad_y)
    right = min(1.0, rect.x + rect.width + pad_x)
    bottom = min(1.0, rect.y + rect.height + pad_y)
    return NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)


def _line_rect(rect: NormalizedRect) -> NormalizedRect:
    """Horizontal room reserved for a Vietnamese line replacing an OCR caption."""
    centre = rect.x + rect.width / 2
    half = max(rect.width / 2, min(0.45, centre, 1 - centre))
    left, right = max(0.0, centre - half), min(1.0, centre + half)
    return NormalizedRect(x=left, y=rect.y, width=right - left, height=rect.height)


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
                    f"gblur=sigma={_num(step.blur_sigma or 1.0)}{blurred}"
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
            chains.append(
                f"[{step.input_index}:v:0]scale={r.w}:{r.h},format=rgba,"
                f"colorchannelmixer=aa={_num(step.opacity)}{mark}"
            )
            chains.append(f"{current}{mark}overlay=x={r.x}:y={r.y}:eof_action=pass:shortest=1{out}")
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
                f":expansion=none:fontsize={step.font_size_px or max(1, round(r.h * 0.8))}:x=0:y=0"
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
