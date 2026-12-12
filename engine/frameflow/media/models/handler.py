"""model_install job handler and idempotent enqueue."""

from __future__ import annotations

import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.rows import decode
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.errors import NotFound
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.models.install import Downloader, install_model
from frameflow.media.models.registry import ModelRegistry


class ModelInstallHandler:
    """JobHandler for JobKind.model_install (project-less: project_root == app_data_dir)."""

    def __init__(self, registry: ModelRegistry, downloader: Downloader) -> None:
        self.registry = registry
        self.downloader = downloader

    def __call__(self, ctx: JobContext) -> HandlerOutcome:
        value = get_job_input(ctx.db.connection(), ctx.job.id) or {}
        model_id = value.get("model_id")
        if not isinstance(model_id, str):
            raise NotFound("The install job names no model")
        # Stage on the models volume so the generation move is a same-volume rename.
        staging = (
            self.registry.models_dir
            / ".staging"
            / ctx.job.id
            / f"attempt-{ctx.attempt.attempt_number}"
        )
        install_model(
            self.registry,
            model_id,
            ctx=ctx,
            downloader=self.downloader,
            staging_dir=staging,
            cancel=ctx.cancel,
            progress=lambda f: ctx.progress(f, f"Installing {model_id}"),
        )
        return HandlerOutcome("completed")


def active_install_job(conn: sqlite3.Connection, input_hash: str) -> Job | None:
    return decode(
        Job,
        conn.execute(
            "SELECT * FROM jobs WHERE kind='model_install' AND state IN ('created','queued','running') "
            "AND input_snapshot_hash=? ORDER BY created_at, id LIMIT 1",
            (input_hash,),
        ).fetchone(),
    )


def install_input_hash(registry: ModelRegistry, model_id: str) -> str:
    spec = registry.get_spec(model_id)
    return sha256_json({"model_id": spec.model_id, "version": spec.version})


def enqueue_model_install(tx: Transaction, model_id: str, *, registry: ModelRegistry) -> Job:
    """Return an existing queued/running install of the same model, else enqueue one."""
    input_hash = install_input_hash(registry, model_id)
    existing = active_install_job(tx.conn, input_hash)
    if existing is not None:
        return existing
    job = create_job(
        tx,
        kind=JobKind.model_install,
        project_id=None,
        source_video_id=None,
        input_snapshot_hash=input_hash,
    )
    set_job_input(tx, job.id, {"model_id": model_id})
    return enqueue_job(tx, job.id)
