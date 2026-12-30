import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.errors import SchemaTooNew

SCHEMA_VERSION = 24
FK_OFF_DIRECTIVE = "-- frameflow:foreign-keys-off"
MIGRATIONS = sorted((Path(__file__).parent / "migrations").glob("*.sql"))


def migrate(db: Database, target: int | None = None) -> int:
    conn = db.connection()
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > SCHEMA_VERSION:
        raise SchemaTooNew("Database schema is newer than this application")
    target = SCHEMA_VERSION if target is None else target
    if 0 < current < target:
        _backup_before_upgrade(db, target)
    for v in range(current + 1, target + 1):
        sql = _sql(v)
        # Table rebuilds (SQLite's 12-step ALTER procedure) need foreign keys off;
        # the pragma is a no-op inside a transaction, so it is switched before BEGIN.
        fk_off = sql.startswith(FK_OFF_DIRECTIVE)
        if fk_off:
            conn.execute("PRAGMA foreign_keys=OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            # The local recap preview used version 21 before main acquired its
            # AI-auto migration. Its recap tables survive the idempotent v23
            # migration, but it still needs main's workflow normalization.
            if v == 23 and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recap_projects'"
            ).fetchone():
                conn.execute(
                    "UPDATE source_videos SET workflow_mode='ai_auto' "
                    "WHERE workflow_mode IN ('manual', 'ai_review')"
                )
                conn.execute(
                    "UPDATE workflow_settings SET value_json=json_remove(value_json, '$.default_mode') "
                    "WHERE json_extract(value_json, '$.default_mode') IS NOT NULL"
                )
                conn.execute(
                    "UPDATE ai_runs SET mode='ai_auto' WHERE mode IN ('manual_tab', 'ai_review')"
                )
            statement = ""
            for line in sql.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ""
            if statement.strip():
                conn.execute(statement)
            if fk_off and conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.IntegrityError(f"Migration {v} left foreign key violations")
            conn.execute(f"PRAGMA user_version={v}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            if fk_off:
                conn.execute("PRAGMA foreign_keys=ON")
    return target


def _backup_before_upgrade(db: Database, target: int) -> None:
    """Keep the previous database, including WAL data, before an irreversible upgrade."""
    directory = db.path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    # A unique name preserves the original backup even after a failed migration is retried.
    with tempfile.NamedTemporaryFile(
        prefix=f"{db.path.name}.before-v{target}-",
        suffix=".sqlite3",
        dir=directory,
        delete=False,
    ) as file:
        path = Path(file.name)
    try:
        with closing(sqlite3.connect(path)) as backup:
            db.connection().backup(backup)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _sql(v: int) -> str:
    return Path(MIGRATIONS[v - 1]).read_text(encoding="utf-8")
