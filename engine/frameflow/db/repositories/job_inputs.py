"""Frozen job inputs in jobs.input_json: the single job-input mechanism for every milestone (R3)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping

from frameflow.db.connection import Transaction
from frameflow.errors import NotFound

# Workflow hand-off marker (``{"mode": ...}``) merged into a chain's last job input. Typed job
# inputs forbid extra keys, so their loaders drop it (see without_handoff).
HANDOFF_KEY = "handoff"


def set_job_input(tx: Transaction, job_id: str, value: Mapping[str, object]) -> None:
    """Upsert: replaces any existing input for the job."""
    data = json.dumps(dict(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    cur = tx.conn.execute("UPDATE jobs SET input_json=? WHERE id=?", (data, job_id))
    if cur.rowcount != 1:
        raise NotFound("Job not found")


def get_job_input(conn: sqlite3.Connection, job_id: str) -> dict[str, object] | None:
    row = conn.execute("SELECT input_json FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None or row[0] is None:
        return None
    value = json.loads(row[0])
    return value if isinstance(value, dict) else None


def merge_job_input(tx: Transaction, job_id: str, extra: Mapping[str, object]) -> None:
    """Add keys to a job's input, keeping every key it already has."""
    current = get_job_input(tx.conn, job_id) or {}
    set_job_input(tx, job_id, {**current, **extra})


def without_handoff(value: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in value.items() if k != HANDOFF_KEY}
