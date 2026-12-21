"""Typed render plan built from a snapshot body, and its FFmpeg argv compiler.

Pure: no filesystem access. Every file the filtergraph references is a fixed
ASCII name relative to the attempt work directory chosen by ``execute.py``; user
text (subtitles, watermark text) only reaches FFmpeg through those files.

Video filter order (fixed): orientation (FFmpeg autorotate) -> source-space masks
-> source-space crop -> horizontal mirror -> scale/pad -> ASS subtitles ->
output-space watermarks -> [preview downscale] -> global speed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from frameflow.domain.render import OutputSettings, RenderSnapshotBody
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
from frameflow.media.render.subtitles import to_output_ms

SAFE_NAME = re.compile(r"^[A-Za-z0-9_./-]+$")
SAMPLE_RATE = 48_000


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


@dataclass(frozen=True)
class PreviewScaleStep:
    width: int
    height: int


@dataclass(frozen=True)
class SpeedStep:
    speed: float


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
    role: Literal["original", "background", "vocals", "voice", "silence"]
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
    duration_ms = probe.duration_ms
    speed = transform.speed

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

    steps: list[VideoStep] = [
        OrientationStep(display_w=display_w, display_h=display_h, rotation=probe.video.rotation)
    ]
    for mask in spec.masks:
        if not mask.enabled:
            continue
        areas: list[tuple[NormalizedRect, int | None, int | None]] = [
            (k.rect, k.start_ms, k.end_ms) for k in mask.keyframes
        ]
        if not areas:
            areas = [(mask.rect, None, None)]
        for area, start, end in areas:
            px = rect_to_pixels(area, display_w, display_h)
            if px is None:
                continue
            steps.append(
                MaskStep(
                    px,
                    "blur" if str(mask.mode) == "blur" else "solid",
                    float(mask.blur_radius or 1) if str(mask.mode) == "blur" else None,
                    mask.fill_rgba,
                    start,
                    end,
                )
            )
    geometry = resolve_render_geometry(display_w, display_h, transform, preview=False)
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
        rect = output_rect_to_pixels(wm.rect, geometry.output_width, geometry.output_height)
        if str(wm.kind) == "image":
            index = add_input(["-loop", "1", "-i", inputs.watermark_images[wm.id]])
            steps.append(WatermarkImageStep(index, rect, wm.opacity))
        else:
            steps.append(
                WatermarkTextStep(
                    inputs.watermark_text_files[wm.id], inputs.font_file, rect, wm.opacity
                )
            )
    encoded_w, encoded_h = geometry.output_width, geometry.output_height
    if preview:
        reduced = resolve_render_geometry(display_w, display_h, transform, preview=True)
        encoded_w, encoded_h = reduced.output_width, reduced.output_height
        if (encoded_w, encoded_h) != (geometry.output_width, geometry.output_height):
            steps.append(PreviewScaleStep(encoded_w, encoded_h))
    if speed != 1.0:
        steps.append(SpeedStep(speed))

    return RenderPlan(
        input_args=input_args,
        video_steps=steps,
        audio_sources=audio_sources,
        speed=speed,
        geometry=geometry,
        encoded_width=encoded_w,
        encoded_height=encoded_h,
        source_duration_ms=duration_ms,
        expected_duration_ms=to_output_ms(duration_ms, speed),
        preview=preview,
        video_stream_index=probe.video.index,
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

    for step in plan.video_steps:
        if isinstance(step, OrientationStep):
            # FFmpeg's default input autorotation applies the display matrix.
            frame_w, frame_h = step.display_w, step.display_h
            push("setpts=PTS-STARTPTS")
            continue
        if isinstance(step, MaskStep):
            r = step.rect
            enable = (
                f":enable='gte(t,{_seconds(step.start_ms)})*lt(t,{_seconds(step.end_ms)})'"
                if step.start_ms is not None and step.end_ms is not None
                else ""
            )
            if step.mode == "blur":
                # overlay snaps x/y to the chroma grid; grow the region to even edges.
                r = _even_aligned(r, frame_w, frame_h)
                base, region, blurred, out = label(), label(), label(), label()
                chains.append(f"{current}split=2{base}{region}")
                chains.append(
                    f"{region}crop={r.w}:{r.h}:{r.x}:{r.y}:exact=1,"
                    f"gblur=sigma={_num(step.blur_sigma or 1.0)}{blurred}"
                )
                chains.append(f"{base}{blurred}overlay=x={r.x}:y={r.y}{enable}{out}")
                current = out
            else:
                push(
                    f"drawbox=x={r.x}:y={r.y}:w={r.w}:h={r.h}"
                    f":color={_drawbox_color(step.fill_rgba)}:t=fill{enable}"
                )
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
            op = _num(step.opacity)
            push(
                f"drawtext=textfile={_safe(step.text_file)}:fontfile={_safe(step.font_file)}"
                f":expansion=none:fontsize={max(1, round(r.h * 0.8))}:x={r.x}:y={r.y}"
                f":fontcolor=white@{op}:borderw=2:bordercolor=black@{op}"
            )
        elif isinstance(step, PreviewScaleStep):
            push(f"scale={step.width}:{step.height},setsar=1")
        elif isinstance(step, SpeedStep):
            push(f"setpts=PTS/{_num(step.speed)}")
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
    tempo = f",atempo={_num(plan.speed)}" if plan.speed != 1.0 else ""
    chains.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first{tempo}[aout]"
    )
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
        "-f",
        "mp4",
        _safe(output_name),
    ]
