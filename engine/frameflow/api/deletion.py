"""Delete only alongside a worker whose actual ownership is known."""

from frameflow.api.context import AppContext
from frameflow.errors import ProjectBusy, WorkerLocked
from frameflow.jobs.lock import WorkerLock
from frameflow.services.deletion import (
    DeletionResult,
    delete_recap_item,
    delete_recap_project,
    delete_workspace,
)


def delete_from_context(
    ctx: AppContext, project_id: str, *, batch_id: str | None = None, source_id: str | None = None
) -> DeletionResult:
    from frameflow.services.project_folder import is_moving

    if is_moving(project_id):
        raise ProjectBusy("This project is being moved. Wait until the move finishes")
    temporary_lock = None
    if ctx.worker_lock is None:
        temporary_lock = WorkerLock(ctx.settings.app_data_dir)
        try:
            temporary_lock.acquire()
        except WorkerLocked:
            raise ProjectBusy(
                "Another FrameFlow window owns the worker. Delete from that window or close it first"
            ) from None
    try:
        return delete_workspace(
            ctx.db,
            project_id,
            batch_id=batch_id,
            source_id=source_id,
            current_job_id=lambda: ctx.worker.current_job_id if ctx.worker else None,
        )
    finally:
        if temporary_lock:
            temporary_lock.release()


def delete_recap_from_context(ctx: AppContext, project_id: str, recap_id: str) -> DeletionResult:
    temporary_lock = None
    if ctx.worker_lock is None:
        temporary_lock = WorkerLock(ctx.settings.app_data_dir)
        try:
            temporary_lock.acquire()
        except WorkerLocked:
            raise ProjectBusy(
                "Another FrameFlow window owns the worker. Delete from that window or close it first"
            ) from None
    try:
        return delete_recap_project(
            ctx.db, project_id, recap_id,
            current_job_id=lambda: ctx.recap_worker.current_job_id if ctx.recap_worker and hasattr(ctx.recap_worker, "current_job_id") else None,
        )
    finally:
        if temporary_lock:
            temporary_lock.release()


def delete_recap_item_from_context(ctx: AppContext, project_id: str, recap_id: str, item_id: str) -> DeletionResult:
    temporary_lock = None
    if ctx.worker_lock is None:
        temporary_lock = WorkerLock(ctx.settings.app_data_dir)
        try:
            temporary_lock.acquire()
        except WorkerLocked:
            raise ProjectBusy(
                "Another FrameFlow window owns the worker. Delete from that window or close it first"
            ) from None
    try:
        return delete_recap_item(ctx.db, project_id, recap_id, item_id)
    finally:
        if temporary_lock:
            temporary_lock.release()
