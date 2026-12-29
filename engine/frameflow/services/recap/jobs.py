from __future__ import annotations

from sqlite3 import Connection
from typing import TYPE_CHECKING, Protocol, cast

from frameflow.config import recap_enabled
from frameflow.db.connection import Transaction
from frameflow.db.repositories.recap import insert_recap_job
from frameflow.db.rows import decode
from frameflow.domain.recap import RecapJob
from frameflow.domain.types import new_id
from frameflow.errors import InvalidStateTransition, NotFound


class RecapWorkerLike(Protocol):
    def cancel(self, job_id: str) -> None: ...


if TYPE_CHECKING:
    from frameflow.api.context import AppContext

STAGES = ("import", "understand", "script", "narration", "clip_render", "assemble")


def require_enabled(ctx: AppContext) -> None:
    if not recap_enabled(ctx.settings):
        raise InvalidStateTransition("AI Recap Studio disabled")


def revision(conn: Connection, rid: str, item: str | None) -> int:
    row = (
        conn.execute(
            "SELECT revision FROM recap_items WHERE id=? AND recap_project_id=?", (item, rid)
        ).fetchone()
        if item
        else conn.execute("SELECT revision FROM recap_projects WHERE id=?", (rid,)).fetchone()
    )
    if not row:
        raise NotFound("Recap input missing")
    return int(row[0])


def enqueue_recap_stage(
    tx: Transaction,
    project_id: str,
    recap_id: str,
    item_id: str | None,
    stage: str,
    input_hash: str,
    *,
    enabled: bool = True,
) -> RecapJob:
    if not enabled:
        raise InvalidStateTransition("AI Recap Studio disabled")
    if stage not in STAGES or (item_id is None) != (stage == "assemble") or not input_hash:
        raise ValueError("Invalid stage input")
    rev = revision(tx.conn, recap_id, item_id)
    existing = decode(
        RecapJob,
        tx.conn.execute(
            """SELECT * FROM recap_jobs WHERE project_id=? AND recap_project_id=? AND item_id IS ? AND stage=? AND input_hash=? AND input_revision=? ORDER BY rowid DESC LIMIT 1""",
            (project_id, recap_id, item_id, stage, input_hash, rev),
        ).fetchone(),
    )
    if existing:
        return existing
    if item_id is None:
        # Inserting a project-level job increments the project revision once.
        active = decode(
            RecapJob,
            tx.conn.execute(
                """SELECT * FROM recap_jobs WHERE project_id=? AND recap_project_id=?
               AND stage='assemble' AND input_hash=? AND input_revision=?
               AND status IN ('queued','running') LIMIT 1""",
                (project_id, recap_id, input_hash, rev - 1),
            ).fetchone(),
        )
        if active:
            return active
    return insert_recap_job(
        tx,
        RecapJob(
            id=new_id(),
            project_id=project_id,
            recap_project_id=recap_id,
            item_id=item_id,
            stage=stage,
            input_revision=rev,
            input_hash=input_hash,
            created_at=tx.now_iso,
        ),
    )


def get_job(conn: Connection, rid: str, jid: str) -> RecapJob:
    job = decode(
        RecapJob,
        conn.execute(
            "SELECT * FROM recap_jobs WHERE recap_project_id=? AND id=?", (rid, jid)
        ).fetchone(),
    )
    if not job:
        raise NotFound("Recap job missing")
    return job


def cancel_recap_job(
    ctx: AppContext, recap_id: str, job_id: str, *, pause: bool = False
) -> RecapJob:
    with ctx.db.transaction() as tx:
        job = get_job(tx.conn, recap_id, job_id)
        if job.status not in ("queued", "running", "paused"):
            raise InvalidStateTransition("Inactive job")
        tx.conn.execute(
            "UPDATE recap_jobs SET status=? WHERE id=?",
            ("paused" if pause else "cancelled", job_id),
        )
        result = get_job(tx.conn, recap_id, job_id)
    if ctx.recap_worker:
        worker = cast(RecapWorkerLike, ctx.recap_worker)
        worker.cancel(job_id)
    return result


def _retry(tx: Transaction, recap_id: str, job_id: str) -> RecapJob:
    job = get_job(tx.conn, recap_id, job_id)
    running = tx.conn.execute(
        "SELECT 1 FROM recap_job_attempts WHERE job_id=? AND status='running'", (job_id,)
    ).fetchone()
    if (
        job.status not in ("failed", "paused", "cancelled")
        or running
        or revision(tx.conn, recap_id, job.item_id) != job.input_revision + int(job.item_id is None)
    ):
        raise InvalidStateTransition("Job cannot be retried")
    tx.conn.execute("UPDATE recap_jobs SET status='queued' WHERE id=?", (job_id,))
    return get_job(tx.conn, recap_id, job_id)


def retry_recap_job(ctx: AppContext, recap_id: str, job_id: str) -> RecapJob:
    require_enabled(ctx)
    with ctx.db.transaction() as tx:
        return _retry(tx, recap_id, job_id)


def resume_recap_item(ctx: AppContext, item_id: str, recap_id: str, *, project_id: str) -> RecapJob:
    require_enabled(ctx)
    with ctx.db.transaction() as tx:
        row = tx.conn.execute(
            """SELECT j.id FROM recap_jobs j
            JOIN recap_projects p ON p.id=j.recap_project_id AND p.project_id=j.project_id
            JOIN recap_items i ON i.id=j.item_id AND i.recap_project_id=p.id
            JOIN recap_artifacts a ON a.id=j.checkpoint_artifact_id
                AND a.project_id=j.project_id AND a.recap_project_id=j.recap_project_id
                AND a.item_id=j.item_id AND a.status='ready'
            WHERE j.item_id=? AND j.recap_project_id=? AND j.project_id=?
            AND j.stage IN ('import','understand','script','narration','clip_render')
            AND j.checkpoint_artifact_id IS NOT NULL
            AND j.input_revision=i.revision ORDER BY j.rowid DESC LIMIT 1""",
            (item_id, recap_id, project_id),
        ).fetchone()
        if not row:
            owned = tx.conn.execute(
                """SELECT 1 FROM recap_items i JOIN recap_projects p ON p.id=i.recap_project_id
                WHERE i.id=? AND i.recap_project_id=? AND p.project_id=?""",
                (item_id, recap_id, project_id),
            ).fetchone()
            if owned:
                raise InvalidStateTransition("No committed checkpoint to resume")
            raise NotFound("No matching stage to resume")
        return _retry(tx, recap_id, row[0])
