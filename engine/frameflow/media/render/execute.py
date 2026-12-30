"""Imperative shell of the render: pinned inputs -> FFmpeg in the attempt dir -> validated outputs.

Every file FFmpeg reads or writes is a fixed ASCII name inside the attempt work directory
(``cwd``); user text reaches FFmpeg only through files. The final file appears only by atomic
rename after ffprobe validation, and a registered artifact path is never overwritten.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from frameflow.db.repositories.artifacts import (
    get_artifact,
    get_artifact_by_path,
    insert_artifact,
    list_artifacts,
    mark_artifacts_stale,
)
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus
from frameflow.domain.hashing import sha256_bytes, sha256_file, sha256_json
from frameflow.domain.render import PinnedArtifact, RenderSnapshot
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    EncoderUnavailable,
    FfmpegUnavailable,
    FrameFlowError,
    RenderFailed,
    RenderOutputInvalid,
)
from frameflow.jobs.handlers import JobCancelled, JobContext
from frameflow.jobs.reuse import artifact_file_ok
from frameflow.logging.redaction import redact
from frameflow.media.compute import choose_accelerator
from frameflow.media.probe import MediaProbe, probe_media
from frameflow.media.render.encoder import EncoderChoice, missing_render_filters
from frameflow.media.render.fonts import DEFAULT_FONT_FAMILY, bundled_face
from frameflow.media.render.manifest import build_output_manifest
from frameflow.media.render.plan import (
    RenderInputs,
    RenderPlan,
    SubtitleStep,
    WatermarkTextStep,
    build_render_plan,
    compile_ffmpeg_argv,
)
from frameflow.media.render.subtitles import place_subtitles, serialize_srt, serialize_vtt
from frameflow.media.render.watermark_measure import measure_drawtext
from frameflow.media.render.watermark_placement import TextMetrics
from frameflow.media.tools import FfmpegTools
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path
from frameflow.services.render import BUNDLED_FONT_STEP, RenderPurpose

log = logging.getLogger(__name__)

OUTPUT_NAME = "render.partial.mp4"
PROGRESS_NAME = "progress.txt"
SNAPSHOT_STEP = "snapshot"
STDERR_DETAIL_BYTES = 2048
_EXT = re.compile(r"^[a-z0-9]{1,5}$")


@dataclass(frozen=True)
class RenderRuntime:
    tools: FfmpegTools
    encoder: EncoderChoice | None
    ffmpeg_version: str | None


@dataclass(frozen=True)
class RenderResult:
    video: Artifact
    subtitles: list[Artifact]
    manifest: Artifact | None
    reused: bool


def render_config_hash(snapshot: RenderSnapshot, purpose: str) -> str:
    from frameflow.media.render import RENDERER_VERSION

    return sha256_json(
        {
            "snapshot_sha256": snapshot.canonical_sha256,
            "purpose": purpose,
            "renderer_version": RENDERER_VERSION,
            **({"preview_duration_ms": 60_000} if purpose == "preview" else {}),
        }
    )


def _producer_step(purpose: RenderPurpose) -> str:
    return "render" if purpose == "final" else "preview_render"


def _sidecar_names(purpose: RenderPurpose) -> tuple[str, ...]:
    return ("vi.srt", "vi.vtt", "manifest.json") if purpose == "final" else ()


def _ext(path: str, default: str) -> str:
    suffix = Path(path).suffix.lstrip(".").lower()
    return suffix if _EXT.match(suffix) else default


# -- step 2: pins ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Pinned:
    pin: PinnedArtifact
    artifact: Artifact
    path: Path


def _verify_pins(ctx: JobContext, snapshot: RenderSnapshot) -> dict[str, _Pinned]:
    body = snapshot.body
    pins = [body.source_artifact, *body.voice_artifacts, *body.assets, *body.separation]
    if body.voice_track is not None:
        pins.append(body.voice_track)
    conn = ctx.db.connection()
    out: dict[str, _Pinned] = {}
    for pin in pins:
        ctx.cancel.raise_if_cancelled()
        a = get_artifact(conn, pin.artifact_id)
        if a is None or a.project_id != snapshot.project_id or a.status != ArtifactStatus.ready:
            raise ArtifactMissing(f"Pinned artifact {pin.artifact_id} is missing or stale")
        try:
            path = resolve_existing_project_file(ctx.project_root, a.path)
        except FrameFlowError as exc:
            raise ArtifactMissing(f"Pinned artifact {pin.artifact_id} file is missing") from exc
        if sha256_file(path) != pin.sha256:
            raise ArtifactMissing(f"Pinned artifact {pin.artifact_id} file changed")
        out[pin.artifact_id] = _Pinned(pin, a, path)
    return out


# -- step 10: snapshot artifact --------------------------------------------------------------


def _snapshot_rel(snapshot: RenderSnapshot) -> str:
    return f"snapshots/{snapshot.id}.json"


def _fence(ctx: JobContext, tx_conn: sqlite3.Connection) -> None:
    check_attempt_fence(
        tx_conn,
        job_id=ctx.job.id,
        attempt_id=ctx.attempt.id,
        input_snapshot_hash=ctx.job.input_snapshot_hash,
    )


def ensure_snapshot_artifact(ctx: JobContext, snapshot: RenderSnapshot) -> Artifact:
    """Publish ``P/snapshots/<id>.json`` (canonical body) and register it, idempotently."""
    data = snapshot.canonical_bytes
    digest = sha256_bytes(data)
    if digest != snapshot.canonical_sha256:
        raise RenderFailed("The snapshot body does not match its hash")
    rel = _snapshot_rel(snapshot)
    target = resolve_project_path(ctx.project_root, rel)
    existing = get_artifact_by_path(ctx.db.connection(), snapshot.project_id, rel)
    if existing is not None and existing.sha256 != digest:
        raise RenderFailed("A different snapshot file is registered at this path")

    def file_ok() -> bool:
        try:
            return target.is_file() and sha256_file(target) == digest
        except OSError:
            return False

    if not file_ok():
        staging = ctx.work_dir / "snapshot.json"
        staging.write_bytes(data)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, target)
    with ctx.db.transaction() as tx:
        _fence(ctx, tx.conn)
        current = get_artifact_by_path(tx.conn, snapshot.project_id, rel)
        if current is not None:
            if current.status != ArtifactStatus.ready:
                tx.conn.execute("UPDATE artifacts SET status='ready' WHERE id=?", (current.id,))
                current = current.model_copy(update={"status": ArtifactStatus.ready})
            return current
        return insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=snapshot.project_id,
                source_video_id=snapshot.source_video_id,
                kind=ArtifactKind.snapshot,
                path=rel,
                sha256=digest,
                size_bytes=len(data),
                producer_step=SNAPSHOT_STEP,
                producer_config_hash=snapshot.canonical_sha256,
                created_at=tx.now_iso,
            ),
        )


# -- step 3: reuse ---------------------------------------------------------------------------


def _find_reusable(
    ctx: JobContext, snapshot: RenderSnapshot, purpose: RenderPurpose
) -> RenderResult | None:
    conn = ctx.db.connection()
    config = render_config_hash(snapshot, purpose)
    step = _producer_step(purpose)
    videos = [
        a
        for a in list_artifacts(conn, snapshot.project_id, kind=ArtifactKind.render)
        if a.status == ArtifactStatus.ready
        and a.producer_config_hash == config
        and a.producer_step == step
    ]
    broken: list[str] = []
    for video in sorted(videos, key=lambda a: (a.created_at, a.id), reverse=True):
        directory = video.path.rsplit("/", 1)[0]
        sidecars = {
            name: get_artifact_by_path(conn, snapshot.project_id, f"{directory}/{name}")
            for name in _sidecar_names(purpose)
        }
        damaged = [] if artifact_file_ok(ctx.project_root, video) else [video.id]
        for side in sidecars.values():
            if side is not None and not artifact_file_ok(ctx.project_root, side):
                damaged.append(side.id)
        complete = all(
            s is not None and s.status == ArtifactStatus.ready for s in sidecars.values()
        )
        if damaged or not complete:
            broken.extend(damaged)
            continue
        subtitles = [s for n, s in sidecars.items() if n != "manifest.json" and s is not None]
        return RenderResult(video, subtitles, sidecars.get("manifest.json"), reused=True)
    if broken:
        with ctx.db.transaction() as tx:
            mark_artifacts_stale(tx, broken)
    return None


# -- steps 4-7: materialize, plan, run, validate ---------------------------------------------


def _place(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


@dataclass(frozen=True)
class _Materialized:
    inputs: RenderInputs
    probe: MediaProbe
    subtitle_font: Path | None = None  # the uploaded subtitle font, if the style uses one


def _materialize(
    ctx: JobContext,
    runtime: RenderRuntime,
    snapshot: RenderSnapshot,
    pinned: Mapping[str, _Pinned],
) -> _Materialized:
    from frameflow.media.render.geometry import resolve_render_geometry

    body = snapshot.body
    spec = body.render_spec
    wd = ctx.work_dir
    _, ffprobe = runtime.tools.require()
    source = pinned[body.source_artifact.artifact_id]
    source_name = f"source.{_ext(source.artifact.path, 'mp4')}"
    _place(source.path, wd / source_name)
    ctx.cancel.raise_if_cancelled()
    probe = probe_media(ffprobe, wd / source_name, ctx.run_subprocess)
    if probe.display_width is None or probe.display_height is None:
        raise RenderFailed("The source has no video stream")

    fonts_dir = wd / "fonts"
    fonts_dir.mkdir(exist_ok=True)
    font_names: dict[str, str] = {}
    images = {w.image_artifact_id for w in spec.watermarks if w.image_artifact_id}
    bundled: str | None = None
    regular_file = bundled_face(DEFAULT_FONT_FAMILY).file_name
    for asset in body.assets:
        ctx.cancel.raise_if_cancelled()
        p = pinned[asset.artifact_id]
        if asset.artifact_id in images or asset.artifact_id == spec.audio.music_artifact_id:
            continue
        name = f"fonts/{asset.artifact_id}.{_ext(p.artifact.path, 'ttf')}"
        _place(p.path, wd / name)
        font_names[asset.artifact_id] = name
        # The regular face stands in wherever one file is wanted (watermark text).
        if p.artifact.producer_step == BUNDLED_FONT_STEP and (
            bundled is None or p.artifact.path.endswith(regular_file)
        ):
            bundled = name
    style_font = spec.subtitle_style.font_artifact_id
    font_file = font_names.get(style_font) if style_font else None
    font_file = font_file or bundled or next(iter(font_names.values()), "fonts/missing.ttf")

    watermark_images: dict[str, str] = {}
    watermark_texts: dict[str, str] = {}
    # Measured only for watermarks with a placement, so a legacy rect-only watermark never
    # depends on reading its image or font here.
    watermark_sizes: dict[str, tuple[int, int]] = {}
    watermark_metrics: dict[str, TextMetrics] = {}
    for wm in spec.watermarks:
        ctx.cancel.raise_if_cancelled()
        if not wm.enabled:
            continue
        if wm.image_artifact_id is not None:
            p = pinned[wm.image_artifact_id]
            name = f"wm-{wm.id}.{_ext(p.artifact.path, 'png')}"
            _place(p.path, wd / name)
            watermark_images[wm.id] = name
            if wm.placement is not None:
                watermark_sizes[wm.id] = _image_size(wd / name)
        elif wm.text is not None:
            name = f"wm-{wm.id}.txt"
            (wd / name).write_text(wm.text, encoding="utf-8")
            watermark_texts[wm.id] = name
            if wm.placement is not None and wm.font_size_px is not None:
                # The same font file drawtext is given, so the box matches what it draws.
                wm_font = font_names[wm.font_artifact_id] if wm.font_artifact_id else font_file
                watermark_metrics[wm.id] = _measure_text(wd / wm_font, wm.text, wm.font_size_px)

    voice_track = None
    if body.voice_track is not None:
        voice_track = "voice-track.wav"
        _place(pinned[body.voice_track.artifact_id].path, wd / voice_track)
    background = vocals = None
    for pin in body.separation:
        ctx.cancel.raise_if_cancelled()
        p = pinned[pin.artifact_id]
        if p.artifact.kind == ArtifactKind.vocals:
            vocals = "vocals.wav"
            _place(p.path, wd / vocals)
        else:
            background = "background.wav"
            _place(p.path, wd / background)

    music = None
    if spec.audio.music_artifact_id is not None:
        p = pinned[spec.audio.music_artifact_id]
        music = f"music.{_ext(p.artifact.path, 'm4a')}"
        _place(p.path, wd / music)

    final = resolve_render_geometry(
        probe.display_width, probe.display_height, spec.transform, preview=False
    )
    (wd / "subtitles").mkdir(exist_ok=True)
    subtitle_font = wd / font_names[style_font] if style_font in font_names else None
    (wd / "subtitles" / "vi.ass").write_text(
        place_subtitles(body.segments, spec, final, font_path=subtitle_font),
        encoding="utf-8",
    )
    ctx.cancel.raise_if_cancelled()
    return _Materialized(
        RenderInputs(
            source=source_name,
            voice_track=voice_track,
            background=background,
            vocals=vocals,
            watermark_images=watermark_images,
            ass_name="subtitles/vi.ass",
            fonts_dir="fonts",
            font_file=font_file,
            watermark_text_files=watermark_texts,
            watermark_font_files={
                wm.id: font_names[wm.font_artifact_id] if wm.font_artifact_id else font_file
                for wm in spec.watermarks if wm.enabled and wm.kind == "text"
            },
            music=music,
            watermark_image_sizes=watermark_sizes,
            watermark_text_metrics=watermark_metrics,
        ),
        probe,
        subtitle_font,
    )


def _image_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(path) as image:
            return image.size
    except (OSError, ValueError) as exc:
        raise RenderFailed("A watermark image could not be read") from exc


def _measure_text(font: Path, text: str, size: int) -> TextMetrics:
    try:
        return measure_drawtext(font, text, size)
    except (OSError, ValueError) as exc:
        raise RenderFailed("A watermark font could not be read") from exc


def _required_filters(plan: RenderPlan) -> set[str]:
    needed: set[str] = set()
    for step in plan.video_steps:
        if isinstance(step, SubtitleStep):
            needed.add("subtitles")
        elif isinstance(step, WatermarkTextStep):
            needed.add("drawtext")
    return needed


_OUT_TIME = re.compile(rb"out_time_(?:us|ms)=(\d+)")


def _tail_progress(ctx: JobContext, path: Path, expected_ms: int, stop: threading.Event) -> None:
    while not stop.wait(0.5):
        try:
            data = path.read_bytes()[-4096:]
        except OSError:
            continue
        values = _OUT_TIME.findall(data)
        if not values or expected_ms <= 0:
            continue
        out_ms = int(values[-1]) / 1000
        try:
            ctx.progress(min(out_ms / expected_ms, 0.99), "rendering")
        except Exception:
            log.debug("Render progress update failed", exc_info=True)


def _run_ffmpeg(ctx: JobContext, argv: list[str], expected_ms: int) -> None:
    partial = ctx.work_dir / OUTPUT_NAME
    stop = threading.Event()
    tail = threading.Thread(
        target=_tail_progress,
        args=(ctx, ctx.work_dir / PROGRESS_NAME, expected_ms, stop),
        daemon=True,
    )
    tail.start()
    try:
        cp = ctx.run_subprocess(argv)
    except JobCancelled:
        partial.unlink(missing_ok=True)
        raise
    finally:
        stop.set()
        tail.join(2)
    if cp.returncode != 0:
        tail_text = redact(cp.stderr[-STDERR_DETAIL_BYTES:].decode("utf-8", "replace"))
        (ctx.work_dir / "ffmpeg.log").write_text(
            redact(cp.stderr.decode("utf-8", "replace")), encoding="utf-8"
        )
        partial.unlink(missing_ok=True)
        raise RenderFailed(f"FFmpeg exited with status {cp.returncode}: {tail_text}")


def _validate(ctx: JobContext, ffprobe: Path, plan: RenderPlan, source: MediaProbe) -> MediaProbe:
    out = probe_media(ffprobe, ctx.work_dir / OUTPUT_NAME, ctx.run_subprocess)
    problems: list[str] = []
    if not any("mp4" in name for name in out.format_names):
        problems.append("container is not MP4")
    if out.video is None or out.video.codec_name != "h264":
        problems.append("video is not H.264")
    elif (out.display_width, out.display_height) != (plan.encoded_width, plan.encoded_height):
        problems.append(
            f"video is {out.display_width}x{out.display_height}, "
            f"expected {plan.encoded_width}x{plan.encoded_height}"
        )
    if len(out.audio) != 1 or out.audio[0].codec_name != "aac":
        problems.append("expected exactly one AAC audio stream")
    rate = (out.video.frame_rate if out.video else None) or (
        source.video.frame_rate if source.video else None
    )
    tolerance = max(100, math.ceil(2000 / rate)) if rate else 100
    if abs(out.duration_ms - plan.expected_duration_ms) > tolerance:
        problems.append(
            f"duration {out.duration_ms} ms differs from {plan.expected_duration_ms} ms"
        )
    if problems:
        raise RenderOutputInvalid("Rendered output is invalid: " + "; ".join(problems))
    return out


# -- steps 8-9: finalize and register --------------------------------------------------------


def _target_dir(snapshot: RenderSnapshot, purpose: RenderPurpose, attempt_number: int) -> str:
    if purpose == "preview":
        return f"previews/{snapshot.id}/{attempt_number}"
    return f"outputs/{snapshot.source_video_id}/{snapshot.id}/{attempt_number}"


def _free_target_dir(
    conn: sqlite3.Connection, snapshot: RenderSnapshot, purpose: RenderPurpose, attempt_number: int
) -> str:
    """The attempt-qualified directory, skipping numbers that already hold registered files.

    Another job for the same snapshot (a re-render after registered outputs went missing)
    starts its attempts at 1 again; it must never reuse a directory with registered paths.
    """
    n = attempt_number
    while True:
        directory = _target_dir(snapshot, purpose, n)
        prefix = directory + "/"
        row = conn.execute(
            "SELECT 1 FROM artifacts WHERE project_id=? AND substr(path,1,?)=? LIMIT 1",
            (snapshot.project_id, len(prefix), prefix),
        ).fetchone()
        if row is None:
            return directory
        n += 1


def _voices_for_manifest(ctx: JobContext, snapshot: RenderSnapshot) -> list[VoiceArtifact]:
    from frameflow.db.rows import select

    ids = [p.artifact_id for p in snapshot.body.voice_artifacts]
    if not ids:
        return []
    rows = select(
        ctx.db.connection(),
        "voice_artifacts",
        VoiceArtifact,
        "artifact_id IN (" + ",".join("?" for _ in ids) + ")",
        ids,
    )
    by_artifact = {v.artifact_id: v for v in rows}
    return [by_artifact[i] for i in ids if i in by_artifact]


def run_render(
    ctx: JobContext, runtime: RenderRuntime, snapshot: RenderSnapshot, *, purpose: RenderPurpose
) -> RenderResult:
    # 1. runtime
    if runtime.ffmpeg_version is None:
        raise FfmpegUnavailable()
    if runtime.encoder is None:
        raise EncoderUnavailable()
    encoder = runtime.encoder
    if encoder.name == "h264_nvenc" and choose_accelerator("h264_nvenc", encoding=True) == "cpu":
        # NVENC is opportunistic. A second render uses the CPU while the first owns the
        # encoder slot instead of waiting behind it.
        encoder = EncoderChoice(name="libx264", hardware=False)
    ffmpeg, ffprobe = runtime.tools.require()
    ctx.progress(0.0, "verifying inputs")
    # 2. pins
    pinned = _verify_pins(ctx, snapshot)
    mix = snapshot.body.render_spec.audio
    log.info(
        "Render audio source_id=%s snapshot_id=%s purpose=%s mode=%s "
        "original_gain=%.3f voice_gain=%.3f vocals_gain=%.3f added_music_gain=%.3f "
        "has_voice=%s has_music=%s",
        snapshot.source_video_id, snapshot.id, purpose, mix.music_mode,
        mix.original_volume, mix.voice_volume, mix.vocals_volume, mix.music_volume,
        snapshot.body.voice_track is not None, mix.music_artifact_id is not None,
    )
    # 3. reuse
    reused = _find_reusable(ctx, snapshot, purpose)
    if reused is not None:
        log.info("Render reused source_id=%s snapshot_id=%s purpose=%s",
                 snapshot.source_video_id, snapshot.id, purpose)
        ensure_snapshot_artifact(ctx, snapshot)
        return reused
    # 4-5. materialize, probe, plan
    ctx.progress(0.02, "preparing")
    m = _materialize(ctx, runtime, snapshot, pinned)
    plan = build_render_plan(
        snapshot.body,
        probe=m.probe,
        inputs=m.inputs,
        preview=purpose == "preview",
        subtitle_font_path=m.subtitle_font,
    )
    log.info("Render audio sources source_id=%s snapshot_id=%s roles=%s",
             snapshot.source_video_id, snapshot.id,
             ",".join(f"{source.role}:{source.volume:.3f}" for source in plan.audio_sources))
    missing = sorted(_required_filters(plan) & set(missing_render_filters(runtime.tools)))
    if missing:
        raise FfmpegUnavailable("This FFmpeg build lacks required filters: " + ", ".join(missing))
    argv = compile_ffmpeg_argv(
        plan,
        ffmpeg=ffmpeg,
        encoder=encoder,
        output=snapshot.body.render_spec.output,
        output_name=OUTPUT_NAME,
        progress_name=PROGRESS_NAME,
    )
    # 6. run
    ctx.progress(0.05, "rendering")
    _run_ffmpeg(ctx, argv, plan.expected_duration_ms)
    ctx.cancel.raise_if_cancelled()
    # 7. validate
    _validate(ctx, ffprobe, plan, m.probe)
    # 8. finalize
    wd = ctx.work_dir
    files: dict[str, Path] = {"video.mp4": wd / OUTPUT_NAME}
    if purpose == "final":
        source = get_source_video(ctx.db.connection(), snapshot.source_video_id)
        if source is not None and source.thumbnail_path:
            try:
                thumbnail = resolve_existing_project_file(ctx.project_root, source.thumbnail_path)
            except FrameFlowError:
                thumbnail = None
            if thumbnail is not None and thumbnail.is_file():
                shutil.copyfile(thumbnail, wd / "thumbnail.jpg")
                files["thumbnail.jpg"] = wd / "thumbnail.jpg"
        speed = snapshot.body.render_spec.transform.speed
        segments = snapshot.body.segments
        window = (plan.trim_start_ms, plan.trim_end_ms) if plan.trim_end_ms is not None else None
        (wd / "vi.srt").write_text(serialize_srt(segments, speed=speed, window=window), "utf-8")
        (wd / "vi.vtt").write_text(serialize_vtt(segments, speed=speed, window=window), "utf-8")
        files["vi.srt"] = wd / "vi.srt"
        files["vi.vtt"] = wd / "vi.vtt"
        manifest = build_output_manifest(
            snapshot,
            voices=_voices_for_manifest(ctx, snapshot),
            encoder=encoder,
            ffmpeg_version=runtime.ffmpeg_version,
            outputs={name: sha256_file(path) for name, path in files.items()},
            source_duration_ms=m.probe.duration_ms,
        )
        (wd / "manifest.json").write_text(
            redact(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)), "utf-8"
        )
        files["manifest.json"] = wd / "manifest.json"
    ctx.cancel.raise_if_cancelled()
    conn = ctx.db.connection()
    directory = _free_target_dir(conn, snapshot, purpose, ctx.attempt.attempt_number)
    facts: dict[str, tuple[str, int, str]] = {}
    for name, path in files.items():
        facts[name] = (f"{directory}/{name}", path.stat().st_size, sha256_file(path))
    for name, (rel, _, _) in facts.items():
        if get_artifact_by_path(conn, snapshot.project_id, rel) is not None:
            raise RenderFailed("The render output already exists")
    target_dir = resolve_project_path(ctx.project_root, directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    for name, path in files.items():
        # An unregistered file here is a crash leftover of this snapshot's own job.
        os.replace(path, resolve_project_path(ctx.project_root, facts[name][0]))
    # 9. register (fenced)
    config = render_config_hash(snapshot, purpose)
    kinds = {
        "video.mp4": ArtifactKind.render,
        "vi.srt": ArtifactKind.subtitle,
        "vi.vtt": ArtifactKind.subtitle,
        "manifest.json": ArtifactKind.manifest,
        "thumbnail.jpg": ArtifactKind.thumbnail,
    }
    registered: dict[str, Artifact] = {}
    with ctx.db.transaction() as tx:
        _fence(ctx, tx.conn)
        for name, (rel, size, digest) in facts.items():
            registered[name] = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=snapshot.project_id,
                    source_video_id=snapshot.source_video_id,
                    kind=kinds[name],
                    path=rel,
                    sha256=digest,
                    size_bytes=size,
                    producer_step=_producer_step(purpose),
                    producer_config_hash=config,
                    created_at=tx.now_iso,
                ),
            )
    # 10. snapshot file
    ensure_snapshot_artifact(ctx, snapshot)
    ctx.progress(1.0, "rendered")
    return RenderResult(
        video=registered["video.mp4"],
        subtitles=[registered[n] for n in ("vi.srt", "vi.vtt") if n in registered],
        manifest=registered.get("manifest.json"),
        reused=False,
    )
