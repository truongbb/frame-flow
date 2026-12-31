"""Lazily refresh old source-card thumbnails, outside the request and media queues."""

from __future__ import annotations

import logging
import queue
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from frameflow.db.repositories.artifacts import get_artifact_by_path, insert_artifact
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.project import Project
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import FrameFlowError
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.media.probe import probe_media
from frameflow.media.sources.download_job import (
    THUMBNAIL_PROFILE,
    _thumbnail_argv,
    jpeg_heavily_compressed,
)
from frameflow.media.sources.placement import place_project_file
from frameflow.media.sources.services import get_source_services
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path
from frameflow.services.project_folder import (
    ProjectFolderUnavailable,
    is_moving,
    root_available,
    thumbnail_repair_access,
)

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)
_creation_lock = threading.Lock()


class _RepairCancel(CancelToken):
    def __init__(self, shutdown: CancelToken, project_id: str):
        super().__init__()
        self.shutdown = shutdown
        self.project_id = project_id

    def is_cancelled(self) -> bool:
        return self.shutdown.is_cancelled() or is_moving(self.project_id)

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise JobCancelled()


def _scratch_root(ctx: AppContext) -> Path:
    """Outside the project: a cross-disk move copies the project folder file by file and would
    fail on a scratch file that disappears meanwhile."""
    return ctx.settings.app_data_dir / "tmp" / "thumbnail-repairs"


def _require_folder(project: Project) -> None:
    if is_moving(project.id) or not root_available(project):
        raise ProjectFolderUnavailable(project.id)


def _dimensions(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            return image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return (0, 0)


def _blocky_cover(root: Path, rel: str) -> bool:
    """Reads only the JPEG header; an unreachable folder simply reports False."""
    try:
        return jpeg_heavily_compressed(resolve_existing_project_file(root, rel))
    except (FrameFlowError, OSError):
        return False


def repair_thumbnail(
    ctx: AppContext, expected: SourceVideo, cancel: CancelToken, *, force: bool = False
) -> bool:
    """Write a new artifact and change only the thumbnail pointer, with a CAS fence.

    ``force`` (the user's "use a frame from the video" action) replaces any cover, whatever
    its size or profile.
    """
    with thumbnail_repair_access(expected.project_id):
        try:
            return _repair_thumbnail(
                ctx, expected, _RepairCancel(cancel, expected.project_id), force=force
            )
        except JobCancelled:
            if is_moving(expected.project_id):
                raise ProjectFolderUnavailable(expected.project_id) from None
            raise


def _repair_thumbnail(
    ctx: AppContext, expected: SourceVideo, cancel: CancelToken, *, force: bool = False
) -> bool:
    conn = ctx.db.connection()
    project = get_project(conn, expected.project_id)
    if project is None or not expected.source_path or not expected.thumbnail_path:
        return False
    original = get_artifact_by_path(conn, project.id, expected.source_path)
    thumbnail = get_artifact_by_path(conn, project.id, expected.thumbnail_path)
    if original is None or original.status != "ready" or thumbnail is None:
        return False
    root = Path(project.root_path)
    current_profile = thumbnail.producer_config_hash == sha256_json(THUMBNAIL_PROFILE)
    # A full-size but blocky platform cover (a low-quality preview) is replaced like a tiny one.
    replace_any = force or _blocky_cover(root, expected.thumbnail_path)
    if current_profile and not replace_any:
        return False
    _require_folder(project)
    source_path = resolve_existing_project_file(root, expected.source_path)
    old_path = resolve_existing_project_file(root, expected.thumbnail_path)
    old_width, old_height = _dimensions(old_path)
    scale = min(1.0, THUMBNAIL_PROFILE["max_side"] / max(expected.width or 1, expected.height or 1))
    target = (int((expected.width or 0) * scale), int((expected.height or 0) * scale))
    if not replace_any and old_width >= target[0] and old_height >= target[1]:
        return False
    # The frame will have the target size (give or take a rounded pixel). A cover that is larger
    # on one side is kept anyway, so do not run FFmpeg for it at every start of the app.
    if not replace_any and (old_width > target[0] + 1 or old_height > target[1] + 1):
        return False
    identity = new_id()
    placed: Path | None = None
    staged: Path | None = None
    committed = False
    scratch_root = _scratch_root(ctx)
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch_dir = Path(tempfile.mkdtemp(dir=scratch_root))
    scratch = scratch_dir / "thumbnail.jpg"
    try:
        ffmpeg, ffprobe = get_source_services(ctx).ffmpeg.require()

        def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            return run_cancellable_subprocess(argv, cancel=cancel, timeout_s=30)

        probe = probe_media(ffprobe, source_path, run=run)
        if probe.video is None:
            return False
        argv = _thumbnail_argv(
            ffmpeg, source_path, scratch, duration_ms=probe.duration_ms, index=probe.video.index
        )
        # One decoder thread: fifty old videos listed at once must not slow the real jobs down.
        cp = run_cancellable_subprocess(
            [argv[0], "-threads", "1", *argv[1:]], cancel=cancel, timeout_s=120
        )
        if cp.returncode != 0 or not scratch.is_file():
            return False
        width, height = _dimensions(scratch)
        if width <= 0 or height <= 0:
            return False
        # Never replace a larger cover with a smaller frame (including portrait crops), unless
        # the cover is unusable or the user asked for the frame.
        if not replace_any and (
            width < old_width or height < old_height or (width, height) == (old_width, old_height)
        ):
            return False
        digest, size = sha256_file(scratch), scratch.stat().st_size
        rel = f"sources/{expected.id}/thumbnails/{identity}.jpg"
        with ctx.db.transaction() as tx:
            current = get_source_video(tx.conn, expected.id)
            current_project = get_project(tx.conn, expected.project_id)
            if (
                current is None or current_project is None
                or current_project.root_path != project.root_path
                or current.source_path != expected.source_path
                or current.source_hash != expected.source_hash
                or current.thumbnail_path != expected.thumbnail_path
            ):
                return False
            cancel.raise_if_cancelled()
            _require_folder(current_project)
            staged = resolve_project_path(root, f"sources/{expected.id}/thumbnails/.{identity}.tmp")
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(scratch, staged)  # the project may be on another disk
            placed = place_project_file(tx.conn, project, staged, rel)
            insert_artifact(tx, Artifact(
                id=identity, project_id=project.id, source_video_id=expected.id,
                kind=ArtifactKind.thumbnail, path=rel, sha256=digest, size_bytes=size,
                producer_step="thumbnail", producer_config_hash=sha256_json(THUMBNAIL_PROFILE),
                created_at=tx.now_iso,
            ))
            update_source_video(tx, expected.id, thumbnail_path=rel)
        committed = True
        return True
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
        if staged is not None:
            staged.unlink(missing_ok=True)
        if placed is not None and not committed:
            placed.unlink(missing_ok=True)


class ThumbnailRepairs:
    """One background thread; repeated polls never repeat the work for the same thumbnail.

    A thumbnail is looked at once per app start, whatever the result, except while its project
    folder is unavailable. Videos beyond the queue size are picked up by a later poll.
    """

    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        self.cancel = CancelToken()
        self.queue: queue.Queue[SourceVideo] = queue.Queue(maxsize=128)
        self.seen: set[tuple[str, str | None]] = set()
        self.pending: set[str] = set()
        self.lock = threading.Lock()
        # Left behind if the app was killed during a repair (one engine owns this folder).
        # Cleared here, under the creation lock, before any repair can be using it.
        shutil.rmtree(_scratch_root(ctx), ignore_errors=True)
        self.thread = threading.Thread(target=self._run, name="thumbnail-repairs", daemon=True)
        self.thread.start()

    def enqueue(self, source: SourceVideo) -> None:
        key = (source.id, source.thumbnail_path)
        with self.lock:
            if key in self.seen or source.id in self.pending or self.cancel.is_cancelled():
                return
            try:
                self.queue.put_nowait(source)
            except queue.Full:
                return
            self.seen.add(key)
            self.pending.add(source.id)
            if len(self.seen) > 4096:
                self.seen.pop()

    def _run(self) -> None:
        while not self.cancel.is_cancelled():
            try:
                source = self.queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                repair_thumbnail(self.ctx, source, self.cancel)
            except ProjectFolderUnavailable:
                with self.lock:
                    self.seen.discard((source.id, source.thumbnail_path))
            except Exception:
                log.debug("Thumbnail refresh skipped for source %s", source.id, exc_info=True)
            finally:
                with self.lock:
                    self.pending.discard(source.id)
                self.queue.task_done()


def _repairs(ctx: AppContext) -> ThumbnailRepairs:
    with _creation_lock:
        if not isinstance(ctx.thumbnail_repairs, ThumbnailRepairs):
            ctx.thumbnail_repairs = ThumbnailRepairs(ctx)
        return ctx.thumbnail_repairs


def enqueue_thumbnail_repair(ctx: AppContext, source: SourceVideo) -> None:
    if ctx.worker_lock is None or source.source_status != "downloaded" or not source.thumbnail_path:
        return
    _repairs(ctx).enqueue(source)


def regenerate_thumbnail(ctx: AppContext, source_id: str, project_id: str) -> bool:
    """The user's action: a frame from the video replaces the card image now.

    The background repair may publish a new thumbnail meanwhile; its pointer fence then
    rejects this attempt, which is tried once more on the fresh row.
    """
    repairs = _repairs(ctx)  # its creation clears stale scratch files, never a live repair's
    for _ in range(2):
        source = get_source_video(ctx.db.connection(), source_id)
        if source is None or source.project_id != project_id:
            return False
        if repair_thumbnail(ctx, source, repairs.cancel, force=True):
            return True
        current = get_source_video(ctx.db.connection(), source_id)
        if current is None or current.thumbnail_path == source.thumbnail_path:
            return False
    return False


def stop_thumbnail_repairs(ctx: AppContext) -> None:
    """Stops for good: the stopped object stays, so a late request cannot start a new thread."""
    with _creation_lock:
        repairs = ctx.thumbnail_repairs
    if isinstance(repairs, ThumbnailRepairs):
        repairs.cancel.cancel()
        repairs.thread.join(timeout=5)
