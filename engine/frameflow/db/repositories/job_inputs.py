"""Frozen job inputs in jobs.input_json: the single job-input mechanism for every milestone (R3)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping

from frameflow.db.connection import Transaction
from frameflow.errors import NotFound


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
