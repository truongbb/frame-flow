"""Local processing libraries (ML runtime): status, install, full verification."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Response

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.errors import InvalidStateTransition
from frameflow.ml_runtime import loader
from frameflow.ml_runtime.handler import active_runtime_install_job, enqueue_runtime_install
from frameflow.ml_runtime.layout import verify_generation_hashes
from frameflow.ml_runtime.status import MlRuntimeVerifyResult, MlRuntimeView, runtime_status

router = APIRouter(tags=["runtime"])


def _other_jobs_active(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM jobs WHERE kind<>'runtime_install' AND state IN ('queued','running') LIMIT 1"
    ).fetchone()
    return row is not None


def current_view(conn: sqlite3.Connection) -> MlRuntimeView:
    load = loader.LOAD_RESULT
    return runtime_status(
        load,
        import_failure=loader.IMPORT_FAILURE,
        active_job=active_runtime_install_job(conn) if load.bundle is not None else None,
        other_jobs_active=_other_jobs_active(conn),
    )


@router.get("/runtime/ml", response_model=MlRuntimeView, responses=ERROR_RESPONSES)
def ml_runtime(ctx: ContextDep) -> MlRuntimeView:
    return current_view(ctx.db.connection())


@router.post(
    "/runtime/ml/install",
    response_model=MlRuntimeView,
    status_code=202,
    responses={**ERROR_RESPONSES, 200: {"model": MlRuntimeView}},
)
def install_ml_runtime(ctx: ContextDep, response: Response) -> MlRuntimeView:
    view = current_view(ctx.db.connection())
    bundle = loader.LOAD_RESULT.bundle
    if view.state == "not_needed" or bundle is None:
        raise InvalidStateTransition("This build does not need the local processing libraries")
    if view.state in ("installed", "restart_required"):
        response.status_code = 200
        return view
    with ctx.db.transaction() as tx:
        enqueue_runtime_install(tx, bundle)
    return current_view(ctx.db.connection())


@router.post("/runtime/ml/verify", response_model=MlRuntimeVerifyResult, responses=ERROR_RESPONSES)
def verify_ml_runtime(ctx: ContextDep) -> MlRuntimeVerifyResult:
    store = loader.LOAD_RESULT.store
    pointer = store.read_pointer() if store is not None else None
    if store is None or pointer is None:
        return MlRuntimeVerifyResult(ok=False, detail="The libraries are not installed")
    problem, checked = verify_generation_hashes(store, pointer)
    if problem is not None:
        loader.report_import_failure(f"verification: {problem}")
    return MlRuntimeVerifyResult(ok=problem is None, detail=problem, checked_files=checked)
