"""Whether the AI connection chosen for the workflow has run out of quota (what the header alerts on)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from frameflow.ai.usage import UsageSnapshot, get_snapshot
from frameflow.db.repositories.workflow import get_workflow_settings


@dataclass(frozen=True)
class QuotaStatus:
    exhausted: bool
    connection_id: str | None
    label: str | None
    runs_affected: int
    enabled_connections: int
    since: str | None
    # The provider's latest quota numbers for this connection; None without a selected connection.
    usage: UsageSnapshot | None = None


def quota_status(conn: sqlite3.Connection) -> QuotaStatus:
    """Exhausted when a live AI run of the workflow's connection stopped as `waiting_quota`.

    A run only reaches `waiting_quota` after its automatic retries of a rate-limit or quota error
    are spent (see ai/coordinator.py), so a run that is still backing off does not count. Runs that
    ended (completed, failed, cancelled) no longer count, and a run pinned to another connection
    does not either: switching the workflow connection clears the alert.
    """
    enabled = int(
        conn.execute("SELECT COUNT(*) FROM ai_connections WHERE enabled=1").fetchone()[0]
    )
    selected = get_workflow_settings(conn).ai_connection_id
    if not selected:
        return QuotaStatus(False, None, None, 0, enabled, None)
    row = conn.execute(
        "SELECT c.label AS label, COUNT(r.id) AS affected, MIN(r.updated_at) AS since "
        "FROM ai_connections c JOIN ai_runs r ON r.connection_id=c.id "
        "WHERE c.id=? AND r.state='waiting_quota' GROUP BY c.id",
        (selected,),
    ).fetchone()
    if row is None:
        label = conn.execute(
            "SELECT label FROM ai_connections WHERE id=?", (selected,)
        ).fetchone()
        return QuotaStatus(
            False, selected, label[0] if label else None, 0, enabled, None, _usage(selected)
        )
    return QuotaStatus(
        True, selected, row["label"], int(row["affected"]), enabled, row["since"], _usage(selected)
    )


def _usage(connection_id: str) -> UsageSnapshot:
    return get_snapshot(connection_id) or UsageSnapshot()
