"""Source-time H.264/AAC faststart proxy for WebView playback when the original won't play."""

from __future__ import annotations

import platform
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.db.repositories.artifacts import get_artifact_by_path, insert_artifact
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.sources import get_source_video_for_project, update_source_video
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, SourceStatus
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.types import new_id
from frameflow.errors import ArtifactMissing, FrameFlowError, MediaTranscodeFailed, NotFound
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.logging.redaction import redact
from frameflow.media.compute import job_cpu_threads
from frameflow.media.probe import MediaProbe, probe_media
from frameflow.media.sources.placement import place_project_file
from frameflow.security.paths import resolve_existing_project_file

if TYPE_CHECKING:
    from frameflow.media.sources.services import SourceServices

PROXY_PROFILE = {
    "vcodec": "libx264",
    "preset": "veryfast",
    "crf": 23,
    "pix_fmt": "yuv420p",
    "max_side": 1280,
    "acodec": "aac",
    "audio_bitrate": "128k",
    "faststart": True,
    "version": 1,
}
PLAYABLE_CONTAINER_EXTS = frozenset({"mp4", "m4v", "mov"})
PROXY_SCALE = (
    "scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
)


def proxy_required(probe: MediaProbe, ext: str) -> bool:
    video = probe.video
    if video is None:
        return True
    # WebView2's decoder support varies with the installed Windows codecs. A
    # normalized H.264/AAC proxy keeps playback deterministic even when the
    # source itself would appear to be browser-compatible.
    if platform.system() == "Windows":
        return True
    dims = (probe.display_width or 0, probe.display_height or 0)
    return not (
        ext.lower().lstrip(".") in PLAYABLE_CONTAINER_EXTS
        and video.codec_name == "h264"
        and video.pix_fmt == "yuv420p"
        and video.rotation == 0
        and all(a.codec_name == "aac" for a in probe.audio)
        and max(dims) <= 1920
    )


def proxy_argv(
    ffmpeg: Path,
    src: Path,
    dest: Path,
    *,
    video_stream_index: int,
    audio_stream_index: int | None,
    threads: int | None = None,
) -> list[str]:
    audio_map = ["-map", f"0:{audio_stream_index}"] if audio_stream_index is not None else []
    audio_codec = (
        ["-c:a", "aac", "-b:a", "128k", "-ac", "2"] if audio_stream_index is not None else []
    )
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-n",
        "-i",
        str(src),
        "-map",
        f"0:{video_stream_index}",
        *audio_map,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-vf",
        PROXY_SCALE,
        "-fps_mode",
        "passthrough",
        *audio_codec,
        "-movflags",
        "+faststart",
        "-map_metadata",
        "-1",
        # The worker's CPU share for this job; libx264 would otherwise use every core.
        *(["-threads", str(threads)] if threads else []),
        str(dest),
    ]


def _last_line(data: bytes) -> str:
    lines = [line.strip() for line in data.decode("utf-8", "replace").splitlines() if line.strip()]
    return redact(lines[-1])[:300] if lines else ""


def handle_proxy(ctx: JobContext, *, services: SourceServices) -> HandlerOutcome:
    ctx.cancel.raise_if_cancelled()
    conn = ctx.db.connection()
    if ctx.job.project_id is None or ctx.job.source_video_id is None:
        raise NotFound("Proxy job has no source")
    project = get_project(conn, ctx.job.project_id)
    source = get_source_video_for_project(conn, ctx.job.source_video_id, ctx.job.project_id)
    if project is None or source is None:
        raise NotFound("Source not found")
    if source.source_status != SourceStatus.downloaded or not source.source_path:
        raise ArtifactMissing("The source has not been downloaded")
    src_artifact = get_artifact_by_path(conn, project.id, source.source_path)
    if src_artifact is None or src_artifact.status != ArtifactStatus.ready:
        raise ArtifactMissing("The source file is not available")
    original = resolve_existing_project_file(Path(project.root_path), src_artifact.path)
    if original.stat().st_size != src_artifact.size_bytes:
        raise ArtifactMissing("The source file changed on disk")
    ffmpeg, ffprobe = services.ffmpeg.require()
    probe = probe_media(ffprobe, original, run=ctx.run_subprocess)
    if probe.video is None:
        raise ArtifactMissing("The source has no video stream")
    audio_index = probe.audio[0].index if probe.audio else None
    expected_hash = sha256_json(
        {
            "profile": PROXY_PROFILE,
            "source_artifact_id": src_artifact.id,
            "source_hash": src_artifact.sha256,
            "video_stream_index": probe.video.index,
            "audio_stream_index": audio_index,
        }
    )
    if source.proxy_path:
        current = get_artifact_by_path(conn, project.id, source.proxy_path)
        if (
            current is not None
            and current.status == ArtifactStatus.ready
            and current.producer_config_hash == expected_hash
        ):
            try:
                path = resolve_existing_project_file(Path(project.root_path), current.path)
                if (
                    path.stat().st_size == current.size_bytes
                    and sha256_file(path) == current.sha256
                ):
                    ctx.progress(1.0, "Proxy already available")
                    return HandlerOutcome("completed", output_artifact_id=current.id)
            except (FrameFlowError, OSError):
                pass
    ext = Path(src_artifact.path).suffix
    if not proxy_required(probe, ext):
        ctx.progress(1.0, "Proxy not needed")
        return HandlerOutcome("completed")
    ctx.progress(0.05, "Creating preview proxy")
    work = ctx.work_dir / "proxy.mp4"
    cp = ctx.run_subprocess(
        proxy_argv(
            ffmpeg,
            original,
            work,
            video_stream_index=probe.video.index,
            audio_stream_index=audio_index,
            threads=job_cpu_threads(),
        )
    )
    if cp.returncode != 0 or not work.is_file():
        raise MediaTranscodeFailed(f"Proxy encoding failed: {_last_line(cp.stderr)}")
    out = probe_media(ffprobe, work, run=ctx.run_subprocess)
    tolerance = max(100, round(2000 / probe.video.frame_rate)) if probe.video.frame_rate else 100
    if (
        out.video is None
        or out.video.codec_name != "h264"
        or out.video.pix_fmt != "yuv420p"
        or max(out.display_width or 0, out.display_height or 0) > 1280
        or abs(out.duration_ms - probe.duration_ms) > tolerance
    ):
        raise MediaTranscodeFailed("The proxy does not match the source")
    sha, size = sha256_file(work), work.stat().st_size
    rel = f"sources/{source.id}/generations/{ctx.attempt.id}/proxy.mp4"
    dest = place_project_file(conn, project, work, rel)
    artifact_id = new_id()
    try:
        with ctx.db.transaction() as tx:
            check_attempt_fence(
                tx.conn,
                job_id=ctx.job.id,
                attempt_id=ctx.attempt.id,
                input_snapshot_hash=ctx.job.input_snapshot_hash,
            )
            insert_artifact(
                tx,
                Artifact(
                    id=artifact_id,
                    project_id=project.id,
                    source_video_id=source.id,
                    kind=ArtifactKind.proxy,
                    path=rel,
                    sha256=sha,
                    size_bytes=size,
                    producer_step="proxy",
                    producer_config_hash=expected_hash,
                    created_at=tx.now_iso,
                ),
            )
            update_source_video(tx, source.id, proxy_path=rel)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    ctx.progress(1.0, "Proxy ready")
    return HandlerOutcome("completed", output_artifact_id=artifact_id)
