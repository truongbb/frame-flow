import sqlite3
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.errors import SchemaTooNew

SCHEMA_VERSION = 3
MIGRATIONS = sorted((Path(__file__).parent / "migrations").glob("*.sql"))


def migrate(db: Database, target: int | None = None) -> int:
    conn = db.connection()
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > SCHEMA_VERSION:
        raise SchemaTooNew("Database schema is newer than this application")
    target = SCHEMA_VERSION if target is None else target
    for v in range(current + 1, target + 1):
        sql = _sql(v)
        try:
            conn.execute("BEGIN IMMEDIATE")
            statement = ""
            for line in sql.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ""
            if statement.strip():
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version={v}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return target


def _sql(v: int) -> str:
    return Path(MIGRATIONS[v - 1]).read_text()
