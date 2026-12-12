import sqlite3

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.domain.types import new_id
from frameflow.errors import SchemaTooNew


def test_upgrade_preserves_v1_rows_and_idempotent(tmp_path):
    db = Database(tmp_path / "v1.db")
    assert migrate(db, target=1) == 1
    pid = new_id()
    db.connection().execute(
        "INSERT INTO projects VALUES(?,?,?,?,?,?)",
        (
            pid,
            "historical",
            "/synthetic",
            "2026-12-11T08:00:00.000Z",
            "2026-12-11T08:00:00.000Z",
            1,
        ),
    )
    assert migrate(db) == SCHEMA_VERSION and migrate(db) == SCHEMA_VERSION
    assert (
        db.connection().execute("SELECT name FROM projects WHERE id=?", (pid,)).fetchone()[0]
        == "historical"
    )
    db.close()


def test_newer_schema_refused(tmp_path):
    db = Database(tmp_path / "new.db")
    db.connection().execute("PRAGMA user_version=99")
    with pytest.raises(SchemaTooNew):
        migrate(db)
    db.close()


def test_failed_step_rolls_back(tmp_path, monkeypatch):
    from frameflow.db import migrate as module

    db = Database(tmp_path / "bad.db")
    real = module.MIGRATIONS[0]
    bad = tmp_path / "bad.sql"
    bad.write_text("CREATE TABLE partial(a TEXT);\nTHIS IS BROKEN;")
    monkeypatch.setattr(module, "MIGRATIONS", [real, bad])
    with pytest.raises(sqlite3.OperationalError):
        migrate(db, target=2)
    assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 1
    assert (
        db.connection().execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone()
        is None
    )
    db.close()
