"""Sidecar and CLI share lock ownership, recovery and worker lifecycle."""

import logging
import threading
from pathlib import Path
from uuid import uuid4

from frameflow.api.context import AppContext
from frameflow.db.reconcile import reconcile_project_artifacts
from frameflow.db.repositories.jobs import list_job_attempts, list_jobs
from frameflow.db.repositories.projects import get_project, list_projects
from frameflow.domain.enums import JobState
from frameflow.errors import FrameFlowError
from frameflow.jobs import handlers
from frameflow.jobs.cleanup import enqueue_cleanup_if_due
from frameflow.jobs.lock import WorkerLock, WorkerLocked
from frameflow.jobs.recovery import recover_on_startup
from frameflow.jobs.worker import JobWorker, default_job_concurrency
from frameflow.security.paths import resolve_project_path
from frameflow.services.deletion import resume_file_deletions
from frameflow.services.project_folder import (
    root_available,
    unavailable_project_ids,
    write_marker,
)

log = logging.getLogger(__name__)


def acquire_worker_and_recover_hook(ctx: AppContext) -> None:
    lock = WorkerLock(ctx.settings.app_data_dir)
    try:
        lock.acquire()
    except WorkerLocked:
        log.info("Another worker owns the queue")
        return
    ctx.worker_lock = lock
    try:
        resume_file_deletions(ctx.db)
        interrupted = [
            (job, list_job_attempts(ctx.db.connection(), job.id))
            for job in list_jobs(ctx.db.connection(), state=JobState.running)
        ]
        for hook in list(handlers.RECOVERY_HOOKS):
            try:
                hook(ctx)
            except Exception:
                log.exception("Recovery hook failed diagnostic_id=%s", uuid4())
        with ctx.db.read() as conn:
            offline = frozenset(unavailable_project_ids(conn))
        recover_on_startup(ctx.db, offline_projects=offline)
        for job, attempts in interrupted:
            project = get_project(ctx.db.connection(), job.project_id) if job.project_id else None
            if project is not None and not root_available(project):
                continue
            root = Path(project.root_path) if project else ctx.settings.app_data_dir
            for attempt in attempts:
                if attempt.id != job.active_attempt_id:
                    continue
                try:
                    work = resolve_project_path(root, attempt.work_path)
                    if work.is_symlink():
                        continue
                    import os

                    for directory, dirs, names in os.walk(work, followlinks=False):
                        dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()]
                        for name in names:
                            if ".partial." in name:
                                path = Path(directory) / name
                                resolve_project_path(
                                    root, path.relative_to(root).as_posix()
                                ).unlink(missing_ok=True)
                except (FrameFlowError, OSError):
                    log.warning("Could not remove interrupted partial output")
        for project in list_projects(ctx.db.connection()):
            # A missing folder (moved, or an unplugged disk) must not stop the engine or mark
            # its files stale: the project waits until it is opened from its new place.
            if not root_available(project):
                log.warning("Project folder not found; its work waits until it is reopened")
                continue
            try:
                write_marker(project)
                reconcile_project_artifacts(ctx.db, project)
                with ctx.db.transaction() as tx:
                    enqueue_cleanup_if_due(tx, project.id)
            except (FrameFlowError, OSError):
                log.exception("Startup check of a project folder failed diagnostic_id=%s", uuid4())
    except BaseException:
        lock.release()
        ctx.worker_lock = None
        raise


def start_job_worker_hook(ctx: AppContext) -> None:
    if not ctx.settings.run_job_worker or ctx.worker is not None:
        return
    if ctx.worker_lock is not None:
        ctx.worker = JobWorker(
            ctx.db,
            app_data_dir=ctx.settings.app_data_dir,
            clock=ctx.clock,
            max_concurrency=default_job_concurrency(),
        )
        ctx.worker.start()
        return
    if ctx.worker_retry_thread is not None:
        return
    stop = threading.Event()
    ctx.worker_retry_stop = stop

    def retry() -> None:
        while not stop.wait(1):
            try:
                # Re-run recovery only after acquiring the single-owner lock.
                acquire_worker_and_recover_hook(ctx)
                if ctx.worker_lock is None:
                    continue
                if stop.is_set():
                    ctx.worker_lock.release()
                    ctx.worker_lock = None
                    return
                ctx.worker = JobWorker(
                    ctx.db,
                    app_data_dir=ctx.settings.app_data_dir,
                    clock=ctx.clock,
                    max_concurrency=default_job_concurrency(),
                )
                ctx.worker.start()
                log.info("Worker acquired the queue after the previous owner exited")
                return
            except Exception:
                log.exception("Worker takeover failed")

    ctx.worker_retry_thread = threading.Thread(target=retry, name="frameflow-worker-takeover", daemon=True)
    ctx.worker_retry_thread.start()


def stop_job_worker_hook(ctx: AppContext) -> None:
    if ctx.worker_retry_stop is not None:
        ctx.worker_retry_stop.set()
    if ctx.worker_retry_thread is not None:
        ctx.worker_retry_thread.join(timeout=10)
        if ctx.worker_retry_thread.is_alive():
            log.error("Worker takeover did not stop; retaining worker lock")
            return
        ctx.worker_retry_thread = None
        ctx.worker_retry_stop = None
    if ctx.worker is not None:
        if hasattr(ctx.worker, "stop"):
            ctx.worker.stop()
        if getattr(ctx.worker, "_thread", None) is None:
            ctx.worker = None
        else:
            log.error("Worker did not stop before shutdown; retaining worker lock")
            return
    if ctx.worker_lock is not None:
        ctx.worker_lock.release()
        ctx.worker_lock = None
