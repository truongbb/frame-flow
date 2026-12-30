import json
import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.rows import decode, get, insert, select
from frameflow.domain.enums import JobState
from frameflow.domain.job import Job, JobAttempt
from frameflow.errors import AttemptFenceRejected


def insert_job(tx: Transaction, job: Job) -> Job:
    return insert(tx, "jobs", job)


def get_job(conn: sqlite3.Connection, job_id: str) -> Job | None:
    return get(conn, "jobs", Job, "id", job_id)


def get_job_visible_to_project(
    conn: sqlite3.Connection, job_id: str, project_id: str
) -> Job | None:
    return decode(
        Job,
        conn.execute(
            "SELECT * FROM jobs WHERE id=? AND (project_id=? OR project_id IS NULL)",
            (job_id, project_id),
        ).fetchone(),
    )


def list_jobs(
    conn: sqlite3.Connection, *, state: JobState | None = None, source_video_id: str | None = None
) -> list[Job]:
    q = []
    args: list[object] = []
    if state is not None:
        q.append("state=?")
        args.append(state)
    if source_video_id is not None:
        q.append("source_video_id=?")
        args.append(source_video_id)
    return select(conn, "jobs", Job, " AND ".join(q) or "1", args, "queue_position,created_at")


def next_queued_job(
    conn: sqlite3.Connection,
    *,
    blocked_sources: tuple[str, ...] = (),
    allow_maintenance: bool = True,
    blocked_projects: tuple[str, ...] = (),
) -> Job | None:
    """The job the worker runs next: media prep, then other work, then downloads.

    A video is locked until its (usually instant) proxy step ends, and that step is queued only
    once the download completes. In plain queue order it would wait for every other link to
    download first, and so would any work started on a video that is already usable.
    """
    return decode(
        Job,
        conn.execute(
            "SELECT * FROM jobs AS candidate WHERE candidate.state='queued' "
            "AND NOT EXISTS (SELECT 1 FROM jobs AS active "
            "WHERE active.source_video_id=candidate.source_video_id AND active.state='running') "
            "AND (candidate.source_video_id IS NULL OR candidate.source_video_id NOT IN "
            "(SELECT value FROM json_each(?))) "
            "AND (candidate.project_id IS NULL OR candidate.project_id NOT IN "
            "(SELECT value FROM json_each(?))) "
            "AND NOT EXISTS (SELECT 1 FROM jobs WHERE state='running' "
            "AND kind IN ('cleanup','model_install','tool_update')) "
            "AND (candidate.kind NOT IN ('cleanup','model_install','tool_update') OR "
            "(? AND NOT EXISTS (SELECT 1 FROM jobs WHERE state='running'))) "
            "ORDER BY "
            "CASE kind WHEN 'proxy' THEN 0 WHEN 'download' THEN 2 ELSE 1 END, "
            "queue_position LIMIT 1",
            (json.dumps(blocked_sources), json.dumps(blocked_projects), allow_maintenance),
        ).fetchone(),
    )


def insert_job_attempt(tx: Transaction, attempt: JobAttempt) -> JobAttempt:
    return insert(tx, "job_attempts", attempt)


def get_job_attempt(conn: sqlite3.Connection, attempt_id: str) -> JobAttempt | None:
    return get(conn, "job_attempts", JobAttempt, "id", attempt_id)


def list_job_attempts(conn: sqlite3.Connection, job_id: str) -> list[JobAttempt]:
    return select(conn, "job_attempts", JobAttempt, "job_id=?", (job_id,), "attempt_number")


def check_attempt_fence(
    conn: sqlite3.Connection, *, job_id: str, attempt_id: str, input_snapshot_hash: str
) -> None:
    j = get_job(conn, job_id)
    a = get_job_attempt(conn, attempt_id)
    if (
        j is None
        or a is None
        or a.job_id != j.id
        or j.active_attempt_id != attempt_id
        or j.state != "running"
        or a.state != "running"
        or j.input_snapshot_hash != input_snapshot_hash
        or a.input_snapshot_hash != input_snapshot_hash
    ):
        raise AttemptFenceRejected("Attempt is no longer active for these inputs")
