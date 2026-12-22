"""What the UI sees: the ML runtime state machine, re-reading the store on every call."""

from __future__ import annotations

from typing import Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.job import Job
from frameflow.ml_runtime.layout import ActivePointer, RuntimeStore, verify_generation
from frameflow.ml_runtime.loader import LoadResult

MlRuntimeState = Literal[
    "not_needed", "missing", "installing", "restart_required", "installed", "mismatch", "damaged"
]


class MlRuntimeView(ApiModel):
    state: MlRuntimeState
    job_id: str | None = None
    download_bytes: int | None = None
    detail: str | None = None
    other_jobs_active: bool = False


class MlRuntimeVerifyResult(ApiModel):
    ok: bool
    detail: str | None = None
    checked_files: int = 0


def runtime_status(
    load: LoadResult,
    *,
    import_failure: str | None,
    active_job: Job | None,
    other_jobs_active: bool,
) -> MlRuntimeView:
    if load.bundle is None or load.store is None:
        return MlRuntimeView(state="not_needed")

    def view(state: MlRuntimeState, detail: str | None = None, job_id: str | None = None) -> MlRuntimeView:
        return MlRuntimeView(
            state=state,
            job_id=job_id,
            download_bytes=load.bundle.download_bytes if load.bundle else None,
            detail=detail,
            other_jobs_active=other_jobs_active,
        )

    if active_job is not None:
        return view("installing", job_id=active_job.id)
    # The store may have changed since start-up (an install or reinstall finished): a valid
    # pointer to a generation other than the one this process started with needs a restart.
    pointer = load.store.read_pointer()
    started_with = load.pointer.generation if load.pointer is not None else None
    if (
        pointer is not None
        and pointer.lock_id == load.bundle.lock_id
        and pointer.generation != started_with
    ):
        problem = _verified(load.store, pointer)
        return view("restart_required") if problem is None else view("damaged", problem)
    if load.state == "damaged":
        return view("damaged", load.reason)
    if load.state == "loaded":
        if import_failure is not None:
            return view("damaged", f"A library failed to load: {import_failure}")
        return view("installed")
    if pointer is not None and pointer.lock_id != load.bundle.lock_id:
        return view("mismatch", "installed for another app version")
    return view("missing")


# A full walk of ~35k files takes seconds; a pointer names an immutable generation, so the
# result is kept per (store, generation, inventory hash) for the life of the process.
_VERIFIED: dict[tuple[str, str, str], str | None] = {}


def _verified(store: RuntimeStore, pointer: ActivePointer) -> str | None:
    key = (str(store.root), pointer.generation, pointer.inventory_sha256)
    if key not in _VERIFIED:
        _VERIFIED[key] = verify_generation(store, pointer)
    return _VERIFIED[key]
