"""Reference-checked retention. Rows remain; files are removed only after commit."""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from frameflow.db.connection import Transaction
from frameflow.db.repositories.artifacts import list_artifacts, mark_artifacts_stale
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.jobs import list_job_attempts, list_jobs
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.snapshots import list_render_snapshots
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.voice_tracks import get_voice_track
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.project import Project
from frameflow.domain.time import format_utc
from frameflow.errors import FrameFlowError, NotFound, WorkerLocked
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.jobs.lock import WorkerLock
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.security.paths import normalize_rel_path, resolve_project_path
from frameflow.services.render import get_render_job_input

log = logging.getLogger(__name__)
CLEANUP_RETENTION_DAYS = 7
# Copies made by "apply preset" and "add from library" wait this long: a draft that was left
# unsaved may still point at them (design 7.7).
LIBRARY_COPY_GRACE_DAYS = 30


@dataclass(frozen=True)
class CleanupPlan:
    artifact_ids: list[str]
    files: list[str]


def pinned_artifact_ids(conn: sqlite3.Connection, project_id: str) -> set[str]:
    artifacts = list_artifacts(conn, project_id)
    pinned = {a.id for a in artifacts if a.kind in ("source", "proxy", "thumbnail", "separation")}
    jobs = [j for j in list_jobs(conn) if j.project_id == project_id]
    job_rowids = {
        row[1]: row[0]
        for row in conn.execute(
            "SELECT rowid, id FROM jobs WHERE project_id=? AND kind='preview_render'",
            (project_id,),
        )
    }
    snapshot_ids = set()
    previews: dict[str, tuple[tuple[str, int], str]] = {}
    for job in jobs:
        inp = get_render_job_input(conn, job.id)
        if inp and inp.snapshot_id:
            output = next((a for a in artifacts if a.id == job.output_artifact_id), None)
            if job.state in ("created", "queued", "running", "waiting_review") or (
                job.kind == "render" and output is not None and output.status == "ready"
            ):
                snapshot_ids.add(inp.snapshot_id)
            if job.kind == "preview_render" and job.source_video_id:
                key = (job.created_at, job_rowids.get(job.id, -1))
                old = previews.get(job.source_video_id)
                if old is None or key > old[0]:
                    previews[job.source_video_id] = (key, job.id)
    for _, jid in previews.values():
        inp = get_render_job_input(conn, jid)
        if inp and inp.snapshot_id:
            snapshot_ids.add(inp.snapshot_id)
        latest = next(j for j in jobs if j.id == jid)
        if latest.output_artifact_id:
            pinned.add(latest.output_artifact_id)
    for row in conn.execute("SELECT id FROM source_videos WHERE project_id=?", (project_id,)):
        source = get_source_video(conn, row[0])
        assert source is not None
        settings = source.localization_settings
        if settings is not None and settings.voice.reference_artifact_id:
            pinned.add(settings.voice.reference_artifact_id)
        if source.separation_artifact_ids:
            pinned.add(source.separation_artifact_ids.background_artifact_id)
            if source.separation_artifact_ids.vocals_artifact_id:
                pinned.add(source.separation_artifact_ids.vocals_artifact_id)
        extraction = (
            get_extraction(conn, source.active_extraction_id)
            if source.active_extraction_id
            else None
        )
        if extraction:
            if extraction.result_artifact_id:
                pinned.add(extraction.result_artifact_id)
            for seg in list_active_segments(conn, extraction.id):
                pinned.update(
                    r[0]
                    for r in conn.execute(
                        "SELECT artifact_id FROM voice_artifacts WHERE segment_id=? AND status='ready'",
                        (seg.id,),
                    )
                )
        spec = get_render_spec(conn, source.id)
        if spec:
            if spec.value.subtitle_style.font_artifact_id:
                pinned.add(spec.value.subtitle_style.font_artifact_id)
            pinned.update(
                r.style.font_artifact_id
                for r in spec.value.subtitle_regions
                if r.style is not None and r.style.font_artifact_id
            )
            pinned.update(w.image_artifact_id for w in spec.value.watermarks if w.image_artifact_id)
            pinned.update(w.font_artifact_id for w in spec.value.watermarks if w.font_artifact_id)
            if spec.value.audio.music_artifact_id:
                pinned.add(spec.value.audio.music_artifact_id)
        track = get_voice_track(conn, source.id)
        if track:
            pinned.add(track.artifact_id)
        ready_tracks = [
            a
            for a in artifacts
            if a.source_video_id == source.id and a.kind == "voice_track" and a.status == "ready"
        ]
        if ready_tracks:
            pinned.add(max(ready_tracks, key=lambda a: (a.created_at, a.id)).id)
        for snapshot in list_render_snapshots(conn, source.id):
            if snapshot.id in snapshot_ids:
                body = snapshot.body
                pinned.add(body.source_artifact.artifact_id)
                pinned.update(
                    a.artifact_id for a in [*body.voice_artifacts, *body.assets, *body.separation]
                )
                if body.voice_track:
                    pinned.add(body.voice_track.artifact_id)
    for job in jobs:
        if job.kind == "extract" and job.state == "waiting_review" and job.output_artifact_id:
            pinned.add(job.output_artifact_id)
    # Replacement extraction results are referenced by domain rows before review completion.
    pinned.update(
        r[0]
        for r in conn.execute(
            "SELECT e.result_artifact_id FROM extractions e JOIN source_videos s ON s.id=e.source_video_id WHERE s.project_id=? AND e.status='complete' AND e.result_artifact_id IS NOT NULL AND EXISTS (SELECT 1 FROM jobs j WHERE j.source_video_id=s.id AND j.kind='extract' AND j.state='waiting_review')",
            (project_id,),
        )
    )
    return pinned


def _terminal_work_paths(conn: sqlite3.Connection, project: Project, cutoff: str) -> list[str]:
    """Return eligible attempt work directories using only database state."""
    paths: list[str] = []
    for job in list_jobs(conn):
        if job.project_id != project.id or job.state not in ("completed", "failed", "cancelled"):
            continue
        for attempt in list_job_attempts(conn, job.id):
            if (
                attempt.id == job.active_attempt_id
                or not attempt.finished_at
                or attempt.finished_at >= cutoff
            ):
                continue
            paths.append(attempt.work_path)
    return paths


def _scan_scratch_files(project: Project, work_paths: list[str]) -> list[str]:
    """Walk eligible work directories without holding a database transaction."""
    root = Path(project.root_path)
    files = []
    import os

    for work_path in work_paths:
        try:
            work = resolve_project_path(root, work_path)
        except (FrameFlowError, OSError):
            continue
        # No symlinked directory, even one pointing within the project, is traversed.
        if any(
            p.is_symlink() for p in [work, *work.parents] if p != root and p.is_relative_to(root)
        ):
            continue
        if work.is_dir():
            for directory, dirs, names in os.walk(work, followlinks=False):
                dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()]
                for name in names:
                    files.append((Path(directory) / name).relative_to(root).as_posix())
    return files


def _valid_scanned_scratch(
    conn: sqlite3.Connection,
    project: Project,
    cutoff: str,
    scanned: list[str],
    registered: set[str],
) -> list[str]:
    """Recheck attempt ownership/state after the filesystem scan completed."""
    work_paths = _terminal_work_paths(conn, project, cutoff)
    valid: list[str] = []
    for rel in scanned:
        try:
            normalized = normalize_rel_path(rel)
        except FrameFlowError:
            continue
        if normalized in registered:
            continue
        if any(
            normalized == work or normalized.startswith(work.rstrip("/") + "/")
            for work in work_paths
        ):
            valid.append(normalized)
    return valid


def _expired_library_copy(artifact: Artifact, cutoff: str) -> bool:
    """A project copy of a library file or preset asset that is past its grace period.

    Only ``library_materialize`` copies under ``assets/`` qualify: batch-freeze copies
    (``preset_freeze``) and every other ``assets/`` file stay.
    """
    return (
        artifact.producer_step == "library_materialize"
        and artifact.kind in ("watermark", "font")
        and artifact.path.split("/", 1)[0] == "assets"
        and artifact.created_at < cutoff
    )


def _expired_work(artifact: Artifact, cutoff: str) -> bool:
    return (
        artifact.created_at < cutoff
        and (
            artifact.kind == "voice_track"
            or (artifact.kind == "render" and artifact.producer_step == "preview_render")
        )
        and artifact.path.split("/", 1)[0] not in ("sources", "outputs", "assets", "snapshots")
    )


def plan_cleanup(
    tx: Transaction,
    project: Project,
    *,
    now: datetime,
    scanned_scratch: list[str] | None = None,
) -> CleanupPlan:
    current = get_project(tx.conn, project.id)
    if current is None or current.root_path != project.root_path:
        # A scan of one root must never authorize deletion in a relocated root.
        return CleanupPlan([], [])
    cutoff = format_utc(now - timedelta(days=CLEANUP_RETENTION_DAYS))
    artifacts = list_artifacts(tx.conn, project.id)
    pinned = pinned_artifact_ids(tx.conn, project.id)
    library_cutoff = format_utc(now - timedelta(days=LIBRARY_COPY_GRACE_DAYS))
    candidates = [
        a
        for a in artifacts
        if a.id not in pinned
        and (_expired_library_copy(a, library_cutoff) or _expired_work(a, cutoff))
    ]
    registered = {a.path for a in artifacts}
    # The filesystem scan is deliberately performed by cleanup_handler before
    # opening this write transaction.  Recheck all DB references here because
    # artifacts/jobs may have been added while the scan was in progress.
    scratch = _valid_scanned_scratch(tx.conn, project, cutoff, scanned_scratch or [], registered)
    # A library copy's row is deleted, not marked stale: the editor then answers a draft that still
    # names it with "add it again" (the copy is a throwaway of the library file). The eligibility
    # check above and this delete share the cleanup write transaction, so a save that references
    # the copy at the same moment either committed first (and pinned it) or finds it gone.
    library_copies = [a.id for a in candidates if _expired_library_copy(a, library_cutoff)]
    tx.conn.executemany("DELETE FROM artifacts WHERE id=?", [(i,) for i in library_copies])
    mark_artifacts_stale(tx, [a.id for a in candidates if a.id not in library_copies])
    return CleanupPlan([a.id for a in candidates], [a.path for a in candidates] + scratch)


def _delete(project: Project, files: list[str]) -> None:
    root = Path(project.root_path)
    for rel in files:
        try:
            p = resolve_project_path(root, rel)
            if p.is_file() or p.is_symlink():
                p.unlink(missing_ok=True)
        except (FrameFlowError, OSError):
            log.warning("Cleanup could not delete a planned file")


def cleanup_recap_scratch(app_data_dir: Path) -> None:
    """Remove abandoned TemporaryDirectory trees while the recap lease is free."""
    recap_root = app_data_dir / "recap"
    scratch = recap_root / "tmp"
    if recap_root.is_symlink() or scratch.is_symlink() or not scratch.is_dir():
        return
    lease = WorkerLock(recap_root)
    try:
        lease.acquire()
    except WorkerLocked:
        return
    try:
        for directory in scratch.iterdir():
            if (
                re.fullmatch(r"recap-[A-Za-z0-9_-]{6,64}", directory.name)
                and directory.is_dir()
                and not directory.is_symlink()
            ):
                try:
                    shutil.rmtree(directory)
                except OSError:
                    log.warning("Cleanup could not remove an abandoned recap scratch directory")
    finally:
        lease.release()


def cleanup_handler(ctx: JobContext) -> HandlerOutcome:
    project = get_project(ctx.db.connection(), ctx.job.project_id or "")
    if project is None:
        raise NotFound("Project not found")
    now = ctx.db.clock.now()
    cutoff = format_utc(now - timedelta(days=CLEANUP_RETENTION_DAYS))
    with ctx.db.read() as conn:
        work_paths = _terminal_work_paths(conn, project, cutoff)
    scanned_scratch = _scan_scratch_files(project, work_paths)
    with ctx.db.transaction() as tx:
        plan = plan_cleanup(tx, project, now=now, scanned_scratch=scanned_scratch)
        tx.after_commit(lambda: _delete(project, plan.files))
    # Older lightweight handler fixtures do not carry the optional app-data
    # root. The regular worker always provides it; skip this auxiliary sweep
    # when a caller only exercises project cleanup.
    app_data_dir = getattr(ctx, "app_data_dir", None)
    if app_data_dir is not None:
        cleanup_recap_scratch(app_data_dir)
    return HandlerOutcome("completed")


def enqueue_cleanup_if_due(tx: Transaction, project_id: str) -> Job | None:
    cutoff = format_utc(tx.now - timedelta(days=1))
    if tx.conn.execute(
        "SELECT 1 FROM jobs WHERE project_id=? AND kind='cleanup' AND (state IN ('created','queued','running') OR (state='completed' AND finished_at>=?))",
        (project_id, cutoff),
    ).fetchone():
        return None
    job = create_job(
        tx,
        kind=JobKind.cleanup,
        project_id=project_id,
        source_video_id=None,
        input_snapshot_hash=sha256_json({"cleanup": project_id}),
    )
    return enqueue_job(tx, job.id)
