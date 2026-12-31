"""The chain → AI run hand-off.

A Start that still has download/proxy work to do marks the chain's last job with
``{"handoff": {"mode": "ai_auto"}}``. When that job completes, ``on_job_completed`` queues the
AI run in the same transaction, so a chain hands off at most once and an active run is never
duplicated.
"""

from __future__ import annotations

import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import HANDOFF_KEY, get_job_input, merge_job_input
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.workflow import (
    get_source_workflow_note,
    get_workflow_settings,
    set_workflow_blocked,
)
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.errors import AIConfigMissing

BLOCKED_AI_CONFIG = "ai_config_missing"


def mark_handoff(tx: Transaction, job_id: str) -> None:
    """Merge the hand-off marker into the job's input without touching its other keys."""
    merge_job_input(tx, job_id, {HANDOFF_KEY: {"mode": "ai_auto"}})


def has_handoff(conn: sqlite3.Connection, job_id: str) -> bool:
    """A marker written by an older version (any mode) still hands off to the AI."""
    value = get_job_input(conn, job_id)
    return value is not None and isinstance(value.get(HANDOFF_KEY), dict)


def active_run_id(conn: sqlite3.Connection, source_id: str) -> str | None:
    row = conn.execute(
        "SELECT id FROM ai_runs WHERE source_id=? "
        "AND state NOT IN ('completed','failed','cancelled') ORDER BY created_at DESC LIMIT 1",
        (source_id,),
    ).fetchone()
    return row[0] if row else None


def has_ai_run(conn: sqlite3.Connection, source_id: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM ai_runs WHERE source_id=? LIMIT 1", (source_id,)).fetchone()
        is not None
    )


def start_run_now(
    tx: Transaction, source: SourceVideo, *, start_from: str | None = None
) -> str | None:
    """Queue the AI run; None when one is already active. Raises AIConfigMissing."""
    from frameflow.ai.runs import start_workflow_run

    note = get_source_workflow_note(tx.conn, source.id)
    run_id = start_workflow_run(
        tx,
        source=source,
        settings=get_workflow_settings(tx.conn),
        note=note,
        start_from=start_from,
    )
    if run_id is not None:
        set_workflow_blocked(tx, source.id, None)
    return run_id


def on_job_completed(tx: Transaction, job: Job) -> None:
    """Called by ``transition_job`` when a job completes: hand a marked chain over to the AI.

    A missing or invalid AI connection never fails the job: the source is flagged
    ``workflow_blocked='ai_config_missing'`` and the chain completes normally.
    """
    if job.source_video_id is None:
        return
    if not has_handoff(tx.conn, job.id):
        return
    source = get_source_video(tx.conn, job.source_video_id)
    if source is None:
        return
    try:
        start_run_now(tx, source)
    except AIConfigMissing:
        set_workflow_blocked(tx, source.id, BLOCKED_AI_CONFIG)
