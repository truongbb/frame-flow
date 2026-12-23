"""Workflow-mode Start helpers and the chain → AI run hand-off (spec §5.2, §5.6).

An AI-mode Start builds only the code part of the pipeline (ai_review: up to translate;
ai_auto: download/proxy) and marks the chain's last job with ``{"handoff": {"mode": ...}}``.
When that job completes, ``on_job_completed`` queues the AI run in the same transaction, so a
chain hands off at most once and an active run is never duplicated.
"""

from __future__ import annotations

import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import HANDOFF_KEY, get_job_input, merge_job_input
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.workflow import (
    get_source_workflow,
    get_workflow_settings,
    set_workflow_blocked,
)
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.domain.workflow import WorkflowMode
from frameflow.errors import AIConfigMissing

BLOCKED_AI_CONFIG = "ai_config_missing"
AI_MODES = (WorkflowMode.ai_review, WorkflowMode.ai_auto)


def mark_handoff(tx: Transaction, job_id: str, mode: WorkflowMode) -> None:
    """Merge the hand-off marker into the job's input without touching its other keys."""
    merge_job_input(tx, job_id, {HANDOFF_KEY: {"mode": WorkflowMode(mode).value}})


def handoff_mode(conn: sqlite3.Connection, job_id: str) -> WorkflowMode | None:
    value = get_job_input(conn, job_id)
    marker = value.get(HANDOFF_KEY) if value else None
    if not isinstance(marker, dict):
        return None
    try:
        mode = WorkflowMode(marker.get("mode", ""))
    except ValueError:
        return None
    return mode if mode in AI_MODES else None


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


def start_run_now(tx: Transaction, source: SourceVideo, mode: WorkflowMode) -> str | None:
    """Queue the mode's AI run; None when one is already active. Raises AIConfigMissing."""
    from frameflow.ai.runs import start_mode_run

    _, note = get_source_workflow(tx.conn, source.id)
    run_id = start_mode_run(
        tx, source=source, mode=mode, settings=get_workflow_settings(tx.conn), note=note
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
    mode = handoff_mode(tx.conn, job.id)
    if mode is None:
        return
    source = get_source_video(tx.conn, job.source_video_id)
    if source is None:
        return
    try:
        start_run_now(tx, source, mode)
    except AIConfigMissing:
        set_workflow_blocked(tx, source.id, BLOCKED_AI_CONFIG)
