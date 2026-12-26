"""model_install job handler and idempotent enqueue."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.rows import decode
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.errors import ModelDownloadFailed, NotFound
from frameflow.jobs.handlers import CancelToken, HandlerOutcome, JobContext
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.models.install import (
    Downloader,
    FreeBytes,
    check_install_space,
    install_model,
)
from frameflow.media.models.registry import ModelRegistry

RuntimeInstaller = Callable[[CancelToken], None]


class ModelInstallHandler:
    """JobHandler for JobKind.model_install (project-less: project_root == app_data_dir)."""

    def __init__(
        self,
        registry: ModelRegistry,
        downloader: Downloader,
        free_bytes: FreeBytes | None = None,
        *,
        runtime_installers: Mapping[str, RuntimeInstaller] | None = None,
    ) -> None:
        self.registry = registry
        self.downloader = downloader
        self.free_bytes = free_bytes
        # ModelSpec.runtime -> installer of that engine's isolated libraries (e.g. "vieneu").
        self.runtime_installers = dict(runtime_installers or {})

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
        # Free-space check first: before any runtime/library install or download.
        spec = self.registry.get_spec(model_id)
        check_install_space(spec, staging, self.free_bytes, include_extra=True)
        if spec.runtime is not None:
            installer = self.runtime_installers.get(spec.runtime)
            if installer is None:
                raise ModelDownloadFailed(f"No library installer for the {spec.runtime} runtime")
            # Libraries first: the model is activated only once its runtime is complete.
            ctx.progress(0.0, f"Installing {model_id} libraries")
            installer(ctx.cancel)
        install_model(
            self.registry,
            model_id,
            ctx=ctx,
            downloader=self.downloader,
            staging_dir=staging,
            cancel=ctx.cancel,
            progress=lambda f: ctx.progress(f, f"Installing {model_id}"),
            free_bytes=self.free_bytes,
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


def latest_install_job(conn: sqlite3.Connection, input_hash: str) -> Job | None:
    """Last request for this model version, including a terminal outcome.

    Insertion order breaks timestamp ties without relying on random UUID ordering.
    A successful or cancelled retry supersedes a previous failure.
    """
    return decode(
        Job,
        conn.execute(
            "SELECT * FROM jobs WHERE kind='model_install' AND input_snapshot_hash=? "
            "ORDER BY rowid DESC LIMIT 1",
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
