"""SQLite state, lease fencing and project-scoped transitions for AI runs."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from frameflow.api.schemas.ai_runs import AIRunCreate, AIRunView
from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import (
    AttemptFenceRejected,
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
)

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

LEASE_SECONDS = 30
TERMINAL = {"completed", "failed", "cancelled"}
JSON_FIELDS = ("connection_snapshot", "checkpoint", "issues", "changes", "usage")


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    for key in JSON_FIELDS:
        if key in result:
            result[key] = json.loads(result[key])
    return result


def _source(conn: sqlite3.Connection, project_id: str, source_id: str) -> SourceVideo:
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    return source


def _scoped(conn: sqlite3.Connection, project_id: str, run_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM ai_runs WHERE id=? AND project_id=?", (run_id, project_id)
    ).fetchone()
    if row is None:
        raise NotFound("AI run not found")
    return _decode(row)


def check_pins(tx: Transaction, run: dict[str, Any]) -> SourceVideo:
    source = _source(tx.conn, run["project_id"], run["source_id"])
    if source.editor_revision != run["expected_editor_revision"]:
        raise RevisionConflict(
            "The editor changed during the AI run",
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
        )
    connection = tx.conn.execute(
        "SELECT revision FROM ai_connections WHERE id=?", (run["connection_id"],)
    ).fetchone()
    if connection is None:
        raise NotFound("The AI run's connection was removed")
    if connection["revision"] != run["connection_revision"]:
        raise RevisionConflict(
            "The AI connection changed. Start a new run with the updated connection.",
            current_revision=connection["revision"],
        )
    return source


def create_run(ctx: AppContext, project_id: str, source_id: str, body: AIRunCreate) -> AIRunView:
    from frameflow.ai.connections import get_connection

    with ctx.db.transaction() as tx:
        source = _source(tx.conn, project_id, source_id)
        connection = get_connection(ctx, body.connection_id)
        if source.editor_revision != body.expected_editor_revision:
            raise RevisionConflict(
                current_revision=source.editor_revision,
                current_active_extraction_id=source.active_extraction_id,
            )
        active = tx.conn.execute(
            "SELECT id FROM ai_runs WHERE source_id=? "
            "AND state NOT IN ('completed','failed','cancelled')",
            (source_id,),
        ).fetchone()
        if active:
            raise InvalidStateTransition("This source already has an active AI run")
        run_id = new_id()
        snapshot = connection.model_dump(mode="json")
        tx.conn.execute(
            """INSERT INTO ai_runs (
                id, project_id, source_id, connection_id, connection_revision,
                connection_snapshot, expected_editor_revision, state, step,
                max_turns, max_repairs, goal, checkpoint, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'initialize', ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                project_id,
                source_id,
                connection.id,
                connection.revision,
                json.dumps(snapshot),
                source.editor_revision,
                body.max_turns,
                body.max_repairs,
                body.goal,
                json.dumps(
                    {
                        "initial_editor_revision": source.editor_revision,
                        "initial_extraction_id": source.active_extraction_id,
                    }
                ),
                tx.now_iso,
                tx.now_iso,
            ),
        )
    return get_run(ctx, project_id, run_id)


_VIEW_COLUMNS = ", ".join(AIRunView.model_fields)


def list_runs(ctx: AppContext, project_id: str, source_id: str) -> list[AIRunView]:
    conn = ctx.db.connection()
    _source(conn, project_id, source_id)
    return [
        AIRunView.model_validate(_decode(row))
        for row in conn.execute(
            f"SELECT {_VIEW_COLUMNS} FROM ai_runs WHERE project_id=? AND source_id=? "
            "ORDER BY created_at DESC, rowid DESC",
            (project_id, source_id),
        )
    ]


def get_run(ctx: AppContext, project_id: str, run_id: str) -> AIRunView:
    row = (
        ctx.db.connection()
        .execute(
            f"SELECT {_VIEW_COLUMNS} FROM ai_runs WHERE id=? AND project_id=?", (run_id, project_id)
        )
        .fetchone()
    )
    if row is None:
        raise NotFound("AI run not found")
    return AIRunView.model_validate(_decode(row))


def cancel_run(ctx: AppContext, project_id: str, run_id: str) -> AIRunView:
    with ctx.db.transaction() as tx:
        run = _scoped(tx.conn, project_id, run_id)
        if run["state"] not in TERMINAL:
            tx.conn.execute(
                "UPDATE ai_runs SET state='cancelled', step='cancelled', lease_token=NULL, "
                "lease_until=NULL, updated_at=? WHERE id=?",
                (tx.now_iso, run_id),
            )
        return AIRunView.model_validate(_scoped(tx.conn, project_id, run_id))


def resume_run(ctx: AppContext, project_id: str, run_id: str) -> AIRunView:
    with ctx.db.transaction() as tx:
        run = _scoped(tx.conn, project_id, run_id)
        if run["state"] not in {"waiting_auth", "waiting_quota", "waiting_review"}:
            raise InvalidStateTransition("This AI run is not paused")
        check_pins(tx, run)
        if run["step"] in {"request_unknown", "tool_unknown"}:
            raise InvalidStateTransition(
                "The previous operation has an unknown outcome. Cancel this run to start again."
            )
        if run["step"] == "review_required" and run["turn_count"] >= run["max_turns"]:
            raise InvalidStateTransition("The AI run exhausted its turn limit")
        step = "gate" if run["state"] == "waiting_review" else run["step"]
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued', step=?, error_detail=NULL, updated_at=? WHERE id=?",
            (step, tx.now_iso, run_id),
        )
        return AIRunView.model_validate(_scoped(tx.conn, project_id, run_id))


def command_id_for(run: dict[str, Any]) -> str:
    return f"{run['id']}:{run['turn_count']}:{run['checkpoint']['call_index']}"


def tool_receipt(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any] | None:
    if "call_index" not in run["checkpoint"]:
        return None
    row = conn.execute(
        "SELECT result FROM ai_content_revisions WHERE run_id=? AND command_id=?",
        (run["id"], command_id_for(run)),
    ).fetchone()
    return _receipt_view(row) if row else None


def _receipt_view(row: sqlite3.Row) -> dict[str, Any]:
    return {"status": "ok", **json.loads(row["result"])}


def claim(db: Database) -> dict[str, Any] | None:
    with db.transaction() as tx:
        now = time.time()
        # A committed content receipt proves the mutation happened before the interruption.
        tx.conn.execute(
            """UPDATE ai_runs SET state='queued', step='tool', lease_token=NULL,
                   lease_until=NULL, updated_at=?
               WHERE state='running' AND lease_until<=? AND step='tool_inflight'
                 AND EXISTS (
                     SELECT 1 FROM ai_content_revisions r WHERE r.run_id=ai_runs.id
                       AND r.command_id=ai_runs.id || ':' || ai_runs.turn_count || ':'
                           || json_extract(ai_runs.checkpoint, '$.call_index')
                 )""",
            (tx.now_iso, now),
        )
        tx.conn.execute(
            """UPDATE ai_runs SET state='waiting_review',
               step=CASE step WHEN 'request_inflight' THEN 'request_unknown' ELSE 'tool_unknown' END,
               error_detail='The previous operation was interrupted and its outcome is unknown.',
               lease_token=NULL, lease_until=NULL, updated_at=?
               WHERE state='running' AND lease_until<=?
               AND step IN ('request_inflight','tool_inflight')""",
            (tx.now_iso, now),
        )
        row = tx.conn.execute(
            """SELECT r.id FROM ai_runs r
               LEFT JOIN jobs j ON j.id=r.job_id AND j.project_id=r.project_id
                                   AND j.source_video_id=r.source_id
               WHERE r.state='queued'
                  OR (r.state='running' AND r.lease_until<=?)
                  OR (r.state='waiting_job' AND (
                    j.id IS NULL OR j.state IN ('completed','failed','cancelled','waiting_review')
                  ))
               ORDER BY r.updated_at, r.rowid LIMIT 1""",
            (now,),
        ).fetchone()
        if row is None:
            return None
        return _decode(
            tx.conn.execute(
                "UPDATE ai_runs SET state='running', lease_token=?, lease_until=?, updated_at=? "
                "WHERE id=? RETURNING *",
                (new_id(), now + LEASE_SECONDS, tx.now_iso, row["id"]),
            ).fetchone()
        )


def leased_run(tx: Transaction, run: dict[str, Any]) -> dict[str, Any]:
    row = tx.conn.execute(
        "SELECT * FROM ai_runs WHERE id=? AND project_id=? AND source_id=? "
        "AND state='running' AND lease_token=? AND lease_until>?",
        (run["id"], run["project_id"], run["source_id"], run.get("lease_token"), time.time()),
    ).fetchone()
    if row is None:
        raise AttemptFenceRejected("AI run lease expired or was cancelled")
    return _decode(row)


def assert_run_write(tx: Transaction, run: dict[str, Any]) -> SourceVideo:
    current = leased_run(tx, run)
    if current["expected_editor_revision"] != run["expected_editor_revision"]:
        raise AttemptFenceRejected("The AI command has a stale editor revision")
    return check_pins(tx, current)


def update_step(tx: Transaction, run: dict[str, Any], **changes: Any) -> dict[str, Any]:
    current = leased_run(tx, run)
    invalid = changes.keys() - {
        "state",
        "step",
        "checkpoint",
        "issues",
        "changes",
        "usage",
        "turn_count",
        "repair_count",
        "error_detail",
        "job_id",
        "expected_editor_revision",
    }
    if invalid:
        raise ValueError(f"Invalid AI run columns: {invalid!r}")
    if changes.get("state", "running") != "running":
        changes.update(lease_token=None, lease_until=None)
    changes["updated_at"] = tx.now_iso
    values = [json.dumps(value) if col in JSON_FIELDS else value for col, value in changes.items()]
    assignments = ", ".join(f"{col}=?" for col in changes)
    tx.conn.execute(f"UPDATE ai_runs SET {assignments} WHERE id=?", (*values, current["id"]))
    current.update(changes)
    return current
