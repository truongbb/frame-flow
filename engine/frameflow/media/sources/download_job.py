"""The download job: inspect, dedupe, download, probe, thumbnail, then a fenced promotion."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import get_artifact_by_path, insert_artifact
from frameflow.db.repositories.extractions import set_extraction_config_source_hash
from frameflow.db.repositories.jobs import check_attempt_fence, get_job
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.sources import (
    get_source_video_for_project,
    mark_sources_status,
    update_source_video,
)
from frameflow.db.repositories.tool_installs import get_active_tool_install
from frameflow.db.rows import decode
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, Platform, SourceStatus
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.project import Project
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import (
    AttemptFenceRejected,
    ErrorCode,
    FrameFlowError,
    MediaProbeFailed,
    MediaTranscodeFailed,
    NotFound,
    SourceFailureError,
)
from frameflow.jobs.handlers import HandlerOutcome, JobCancelled, JobContext
from frameflow.logging.redaction import redact
from frameflow.media.probe import probe_media
from frameflow.media.sources.base import reference_from_source
from frameflow.media.sources.placement import place_project_file
from frameflow.security.paths import resolve_existing_project_file

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.media.sources.services import SourceServices

log = logging.getLogger(__name__)
THUMBNAIL_PROFILE = {"max_side": 1280, "quality": 2, "version": 2}


def _thumbnail_meets_quality(
    path: Path, *, source_width: int | None, source_height: int | None
) -> bool:
    """Accept a downloader cover only when it can fill the card without upscaling.

    yt-dlp's ``original.jpg`` is often a tiny platform preview.  Promoting that file
    directly makes the source card enlarge already pixelated pixels.  A frame from the
    downloaded video is a better fallback. Compare both axes so a tall, narrow preview
    cannot pass just because its longest side is large.
    """
    try:
        with Image.open(path) as image:
            width, height = image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return False  # an odd cover must never fail a finished download
    if width <= 0 or height <= 0:
        return False
    if not source_width or not source_height:
        return False
    scale = min(1.0, THUMBNAIL_PROFILE["max_side"] / max(source_width, source_height))
    return (
        width >= int(source_width * scale)
        and height >= int(source_height * scale)
        and _readable_image(path)
        and not jpeg_heavily_compressed(path)
    )


# Average of the 64 luma quantization steps. IJG quality 50 gives about 58 and quality 25
# about 115; a platform preview at the bottom of the scale reaches 255 (every step at the
# maximum). The frame from the video is far better than such a cover, even at its full size.
POOR_JPEG_LUMA_STEP = 110.0


def jpeg_heavily_compressed(path: Path) -> bool:
    """True for a JPEG saved at a very low quality setting, a full-size but blocky cover."""
    try:
        with Image.open(path) as image:
            if image.format != "JPEG":
                return False
            tables = getattr(image, "quantization", None) or {}
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
    luma = tables.get(0)
    if not luma:
        return False
    return bool(sum(luma) / len(luma) >= POOR_JPEG_LUMA_STEP)


def _other_duplicate(
    conn: sqlite3.Connection,
    source: SourceVideo,
    *,
    platform_source_id: str | None,
    source_hash: str | None,
) -> SourceVideo | None:
    if platform_source_id:
        found = decode(
            SourceVideo,
            conn.execute(
                "SELECT * FROM source_videos WHERE project_id=? AND platform=? "
                "AND platform_source_id=? AND id<>? ORDER BY created_at, id LIMIT 1",
                (source.project_id, Platform(source.platform), platform_source_id, source.id),
            ).fetchone(),
        )
        if found is not None:
            return found
    if source_hash:
        return decode(
            SourceVideo,
            conn.execute(
                "SELECT * FROM source_videos WHERE project_id=? AND source_hash=? AND id<>? "
                "ORDER BY created_at, id LIMIT 1",
                (source.project_id, source_hash, source.id),
            ).fetchone(),
        )
    return None


def _fence(ctx: JobContext, conn: sqlite3.Connection) -> None:
    check_attempt_fence(
        conn,
        job_id=ctx.job.id,
        attempt_id=ctx.attempt.id,
        input_snapshot_hash=ctx.job.input_snapshot_hash,
    )


def _existing_result(
    conn: sqlite3.Connection, project: Project, source: SourceVideo
) -> Artifact | None:
    if source.source_status != SourceStatus.downloaded or not source.source_path:
        return None
    artifact = get_artifact_by_path(conn, project.id, source.source_path)
    if artifact is None or artifact.status != ArtifactStatus.ready:
        return None
    try:
        path = resolve_existing_project_file(Path(project.root_path), artifact.path)
        if path.stat().st_size != artifact.size_bytes or sha256_file(path) != artifact.sha256:
            return None
    except (FrameFlowError, OSError):
        return None
    return artifact


def _fail(
    ctx: JobContext,
    source: SourceVideo,
    code: ErrorCode,
    *,
    existing: str | None = None,
    detail: str | None = None,
) -> HandlerOutcome:
    _drop_partial_download(ctx)
    with ctx.db.transaction() as tx:
        _fence(ctx, tx.conn)
        update_source_video(
            tx,
            source.id,
            source_status=SourceStatus.failed,
            error_code=code,
            duplicate_of_source_id=existing,
        )
    return HandlerOutcome("failed", error_code=code, error_detail=detail)


def _thumbnail_argv(
    ffmpeg: Path, src: Path, dest: Path, *, duration_ms: int, index: int
) -> list[str]:
    seek = min(1.0, duration_ms / 2000)
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-ss",
        f"{seek:.3f}",
        "-i",
        str(src),
        "-map",
        f"0:{index}",
        "-frames:v",
        "1",
        "-vf",
        "scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease:flags=lanczos",
        "-q:v",
        "2",
        "-n",
        str(dest),
    ]


def _readable_image(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    return True


def _drop_partial_download(ctx: JobContext) -> None:
    """Each attempt downloads into its own folder: a failed one must not leave gigabytes behind."""
    shutil.rmtree(ctx.work_dir / "download", ignore_errors=True)


def handle_download(ctx: JobContext, *, services: SourceServices) -> HandlerOutcome:
    from frameflow.media.sources.services import adapter_for

    ctx.cancel.raise_if_cancelled()
    conn = ctx.db.connection()
    if ctx.job.project_id is None or ctx.job.source_video_id is None:
        raise NotFound("Download job has no source")
    project = get_project(conn, ctx.job.project_id)
    source = get_source_video_for_project(conn, ctx.job.source_video_id, ctx.job.project_id)
    if project is None or source is None:
        raise NotFound("Source not found")
    existing = _existing_result(conn, project, source)
    if existing is not None:
        ctx.progress(1.0, "Already downloaded")
        return HandlerOutcome("completed", output_artifact_id=existing.id)
    with ctx.db.transaction() as tx:
        _fence(ctx, tx.conn)
        update_source_video(
            tx,
            source.id,
            source_status=SourceStatus.downloading,
            error_code=None,
            duplicate_of_source_id=None,
        )
    placed: list[Path] = []
    # Only the source tool talks to the network; a later ffprobe/FFmpeg timeout is a local
    # problem that downloading the whole video again (ten times) would not solve.
    on_network = source.platform != Platform.local
    try:
        ref = reference_from_source(source)
        adapter = adapter_for(Platform(source.platform), services)
        ctx.progress(0.02, "Reading video details")
        meta = adapter.inspect(ref, ctx)
        ctx.cancel.raise_if_cancelled()
        pid = meta.platform_source_id or source.platform_source_id
        dup = _other_duplicate(conn, source, platform_source_id=pid, source_hash=None)
        if dup is not None:
            return _fail(ctx, source, ErrorCode.DUPLICATE_SOURCE, existing=dup.id)
        if meta.title:
            with ctx.db.transaction() as tx:
                _fence(ctx, tx.conn)
                # Show the real title during a long transfer, without claiming its unique
                # platform identity before the final download/hash deduplication.
                update_source_video(tx, source.id, title=meta.title)
        ctx.progress(0.15, "Downloading video")
        dl = adapter.download(ref, ctx, ctx.work_dir / "download")
        on_network = False
        ctx.progress(0.7, "Checking downloaded video")
        ctx.cancel.raise_if_cancelled()
        dup = _other_duplicate(conn, source, platform_source_id=None, source_hash=dl.sha256)
        if dup is not None:
            dl.path.unlink(missing_ok=True)
            return _fail(ctx, source, ErrorCode.DUPLICATE_SOURCE, existing=dup.id)
        ffmpeg, ffprobe = services.ffmpeg.require()
        probe = probe_media(ffprobe, dl.path, run=ctx.run_subprocess)
        if probe.video is None:
            raise MediaProbeFailed("The downloaded file has no video stream")
        ctx.cancel.raise_if_cancelled()
        thumb = (
            dl.thumbnail_path
            if dl.thumbnail_path
            and _thumbnail_meets_quality(
                dl.thumbnail_path,
                source_width=probe.display_width,
                source_height=probe.display_height,
            )
            else ctx.work_dir / "thumbnail.jpg"
        )
        if thumb == ctx.work_dir / "thumbnail.jpg":
            cp = ctx.run_subprocess(
                _thumbnail_argv(
                    ffmpeg, dl.path, thumb, duration_ms=probe.duration_ms, index=probe.video.index
                ),
                timeout_s=120,
            )
            if cp.returncode != 0 or not thumb.is_file():
                # A video stream shorter than the seek point gives no frame: a small platform
                # cover is still better than refusing the whole video.
                if not dl.thumbnail_path or not _readable_image(dl.thumbnail_path):
                    raise MediaTranscodeFailed("Could not create a thumbnail")
                thumb = dl.thumbnail_path
        generation = f"sources/{source.id}/generations/{ctx.attempt.id}"
        source_rel = f"{generation}/original.{dl.ext}"
        thumb_rel = f"{generation}/thumbnail.jpg"
        thumb_sha, thumb_size = sha256_file(thumb), thumb.stat().st_size
        placed.append(place_project_file(conn, project, dl.path, source_rel))
        placed.append(place_project_file(conn, project, thumb, thumb_rel))
        tool = get_active_tool_install(conn, "yt-dlp")
        source_artifact_id = new_id()
        try:
            with ctx.db.transaction() as tx:
                _fence(ctx, tx.conn)
                insert_artifact(
                    tx,
                    Artifact(
                        id=source_artifact_id,
                        project_id=project.id,
                        source_video_id=source.id,
                        kind=ArtifactKind.source,
                        path=source_rel,
                        sha256=dl.sha256,
                        size_bytes=dl.size_bytes,
                        producer_step="download",
                        producer_config_hash=sha256_json(
                            {
                                "input_hash": ctx.job.input_snapshot_hash,
                                "adapter": adapter.config_id,
                                "ytdlp_version": tool.version
                                if tool and source.platform != Platform.local
                                else None,
                            }
                        ),
                        created_at=tx.now_iso,
                    ),
                )
                insert_artifact(
                    tx,
                    Artifact(
                        id=new_id(),
                        project_id=project.id,
                        source_video_id=source.id,
                        kind=ArtifactKind.thumbnail,
                        path=thumb_rel,
                        sha256=thumb_sha,
                        size_bytes=thumb_size,
                        producer_step="thumbnail",
                        producer_config_hash=sha256_json(THUMBNAIL_PROFILE),
                        created_at=tx.now_iso,
                    ),
                )
                update_source_video(
                    tx,
                    source.id,
                    platform_source_id=pid,
                    title=meta.title,
                    source_hash=dl.sha256,
                    source_path=source_rel,
                    thumbnail_path=thumb_rel,
                    duration_ms=probe.duration_ms,
                    width=probe.display_width,
                    height=probe.display_height,
                    frame_rate=probe.video.frame_rate,
                    source_status=SourceStatus.downloaded,
                    error_code=None,
                )
                set_extraction_config_source_hash(tx, source.id, dl.sha256)
        except sqlite3.IntegrityError:
            # A concurrent import won the unique identity/hash index.
            for p in placed:
                p.unlink(missing_ok=True)
            placed = []
            dup = _other_duplicate(conn, source, platform_source_id=pid, source_hash=dl.sha256)
            if dup is None:
                raise
            return _fail(ctx, source, ErrorCode.DUPLICATE_SOURCE, existing=dup.id)
    except (SourceFailureError, MediaProbeFailed, MediaTranscodeFailed) as exc:
        for p in placed:
            p.unlink(missing_ok=True)
        return _fail(ctx, source, exc.code, detail=redact(exc.message))
    except JobCancelled:
        _drop_partial_download(ctx)
        for p in placed:
            p.unlink(missing_ok=True)
        with ctx.db.transaction() as tx:
            job = get_job(tx.conn, ctx.job.id)
            # A retry may already run a newer attempt that owns the source status.
            if job is not None and job.active_attempt_id in (None, ctx.attempt.id):
                mark_sources_status(
                    tx,
                    from_status=SourceStatus.downloading,
                    to_status=SourceStatus.queued,
                    error_code=None,
                    source_ids=[source.id],
                )
        raise
    except AttemptFenceRejected:
        # Superseded attempt: it must not write anything, including the failure.
        _drop_partial_download(ctx)
        for p in placed:
            p.unlink(missing_ok=True)
        raise
    except FrameFlowError as exc:
        # Prerequisites such as a missing yt-dlp/FFmpeg or unreadable cookies.
        for p in placed:
            p.unlink(missing_ok=True)
        return _fail(ctx, source, exc.code, detail=redact(exc.message))
    except subprocess.TimeoutExpired:
        for p in placed:
            p.unlink(missing_ok=True)
        if not on_network:
            return _fail(
                ctx, source, ErrorCode.MEDIA_PROBE_FAILED, detail="Checking the video file timed out"
            )
        return _fail(
            ctx, source, ErrorCode.SOURCE_NETWORK_ERROR, detail="The source tool timed out"
        )
    except BaseException:
        for p in placed:
            p.unlink(missing_ok=True)
        _drop_partial_download(ctx)
        _record_unexpected_failure(ctx, source)
        raise
    # Committed: the files belong to the registered artifacts and the source is
    # downloaded. A failing checkpoint here must not unlink or re-mark anything.
    ctx.progress(1.0, "Source ready")
    return HandlerOutcome("completed", output_artifact_id=source_artifact_id)


def _record_unexpected_failure(ctx: JobContext, source: SourceVideo) -> None:
    """Best effort: never leave the source stuck in ``downloading`` after a crash-free error."""
    try:
        with ctx.db.transaction() as tx:
            _fence(ctx, tx.conn)
            mark_sources_status(
                tx,
                from_status=SourceStatus.downloading,
                to_status=SourceStatus.failed,
                error_code=ErrorCode.INTERNAL_ERROR,
                source_ids=[source.id],
            )
    except Exception:
        log.exception("Could not record the download failure")


def fail_interrupted_downloads(db: Database) -> list[str]:
    with db.transaction() as tx:
        return mark_sources_status(
            tx,
            from_status=SourceStatus.downloading,
            to_status=SourceStatus.failed,
            error_code=ErrorCode.SIDECAR_INTERRUPTED,
        )


def mark_interrupted_downloads(ctx: AppContext) -> None:
    """Recovery hook (R18): runs only under the worker lock."""
    ids = fail_interrupted_downloads(ctx.db)
    if ids:
        log.info("Marked %d interrupted download(s) as failed", len(ids))
