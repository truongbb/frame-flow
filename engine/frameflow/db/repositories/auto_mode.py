"""Small durable state for the automatic scheduler, independent of media jobs."""

from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.domain.auto_mode import AutoModeSettings


def get_settings(conn: Connection) -> AutoModeSettings:
    row = conn.execute("SELECT settings_json FROM auto_mode WHERE id=1").fetchone()
    return AutoModeSettings.model_validate_json(row[0]) if row else AutoModeSettings()


def put_settings(tx: Transaction, value: AutoModeSettings) -> None:
    tx.conn.execute(
        "INSERT INTO auto_mode(id,settings_json,updated_at) VALUES(1,?,?) "
        "ON CONFLICT(id) DO UPDATE SET settings_json=excluded.settings_json, "
        "updated_at=excluded.updated_at",
        (value.model_dump_json(), tx.now_iso),
    )


def log_action(
    tx: Transaction,
    action: str,
    *,
    source_id: str | None = None,
    project_id: str | None = None,
    detail: str | None = None,
) -> None:
    tx.conn.execute(
        "INSERT INTO auto_mode_log(at,project_id,source_id,action,detail) VALUES(?,?,?,?,?)",
        (tx.now_iso, project_id, source_id, action, detail),
    )
    tx.conn.execute(
        "DELETE FROM auto_mode_log WHERE id NOT IN "
        "(SELECT id FROM auto_mode_log ORDER BY id DESC LIMIT 200)"
    )
