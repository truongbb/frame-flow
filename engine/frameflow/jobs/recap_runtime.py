import threading
from typing import Any

from frameflow.config import recap_enabled
from frameflow.errors import DatabaseBusy, WorkerLocked
from frameflow.jobs.lock import WorkerLock
from frameflow.jobs.recap_worker import RecapWorker


def start_recap_worker_hook(ctx: Any) -> None:
    if ctx.recap_worker or not ctx.settings.run_job_worker:
        return
    enabled = recap_enabled(ctx.settings)
    if (
        not enabled
        and not ctx.db.connection()
        .execute(
            "SELECT 1 FROM recap_jobs WHERE status='running' "
            "UNION ALL SELECT 1 FROM recap_job_attempts WHERE status='running' LIMIT 1"
        )
        .fetchone()
    ):
        return
    root = ctx.settings.app_data_dir / "recap"
    lease = WorkerLock(root)
    try:
        lease.acquire()
    except WorkerLocked:
        return
    worker = RecapWorker(ctx.db, ctx.clock, publisher=ctx.publisher, app=ctx, work_dir=root / "tmp")

    def loop() -> None:
        try:
            while not worker.stopping.is_set():
                try:
                    if worker.run_once():
                        continue
                except DatabaseBusy:
                    pass
                worker.stopping.wait(0.2)
        finally:
            lease.release()

    # Only the exclusive recap owner can classify interrupted attempts. Never replay
    # an external request that might have succeeded before the process disappeared.
    try:
        with ctx.db.transaction() as tx:
            tx.conn.execute(
                """UPDATE recap_job_attempts SET
                status=CASE WHEN job_id IN (SELECT id FROM recap_jobs WHERE status IN ('paused','cancelled'))
                THEN 'cancelled' ELSE 'failed' END, error_code='interrupted',finished_at=?
                WHERE status='running'""",
                (tx.now_iso,),
            )
            tx.conn.execute("""UPDATE recap_jobs SET status=CASE WHEN stage IN ('import','clip_render','assemble')
                THEN 'paused' ELSE 'needs_review' END WHERE status='running'""")
        if not enabled:
            # A disabled rollout only retires interrupted attempts. Queued jobs stay
            # queued for a later explicit re-enable and are never provider-executed.
            lease.release()
            return
        thread = threading.Thread(target=loop, name="frameflow-recap-worker", daemon=True)
        ctx.recap_worker = worker
        ctx.recap_worker_thread = thread
        thread.start()
    except BaseException:
        lease.release()
        ctx.recap_worker = None
        ctx.recap_worker_thread = None
        raise


def stop_recap_worker_hook(ctx: Any) -> None:
    if ctx.recap_worker:
        ctx.recap_worker.stop()
    if ctx.recap_worker_thread:
        ctx.recap_worker_thread.join()
    ctx.recap_worker_thread = None
    ctx.recap_worker = None
