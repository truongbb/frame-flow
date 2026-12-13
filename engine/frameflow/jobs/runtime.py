import logging
from frameflow.api.context import AppContext
from frameflow.jobs.lock import WorkerLock, WorkerLocked
from frameflow.jobs.recovery import recover_on_startup
from frameflow.jobs.worker import JobWorker
from frameflow.jobs import handlers

log = logging.getLogger(__name__)

def acquire_worker_and_recover_hook(ctx: AppContext) -> None:
    try: lock = WorkerLock(ctx.settings.app_data_dir); lock.acquire()
    except WorkerLocked:
        return
    ctx.worker_lock = lock
    for hook in list(handlers.RECOVERY_HOOKS):
        try: hook(ctx)
        except Exception: log.exception("Recovery hook failed")
    try: recover_on_startup(ctx.db)
    except Exception: log.exception("Job recovery failed")

def start_job_worker_hook(ctx: AppContext) -> None:
    if ctx.settings.run_job_worker and ctx.worker_lock is not None:
        ctx.worker = JobWorker(ctx.db, app_data_dir=ctx.settings.app_data_dir, clock=ctx.clock)
        ctx.worker.start()

def stop_job_worker_hook(ctx: AppContext) -> None:
    if ctx.worker is not None: ctx.worker.stop(); ctx.worker = None
    if ctx.worker_lock is not None: ctx.worker_lock.release(); ctx.worker_lock = None
