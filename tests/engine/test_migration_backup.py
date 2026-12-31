import sqlite3
from contextlib import closing

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import migrate


def test_upgrade_backs_up_wal_data_before_changing_schema(tmp_path):
    db = Database(tmp_path / "frameflow.db")
    try:
        migrate(db, target=23)
        conn = db.connection()
        conn.execute("CREATE TABLE backup_probe (value TEXT)")
        conn.execute("INSERT INTO backup_probe VALUES ('keep me')")

        migrate(db, target=24)

        backups = list((tmp_path / "backups").glob("frameflow.db.before-v24-*.sqlite3"))
        assert len(backups) == 1
        with closing(sqlite3.connect(backups[0])) as saved:
            assert saved.execute("PRAGMA user_version").fetchone()[0] == 23
            assert saved.execute("SELECT value FROM backup_probe").fetchone()[0] == "keep me"
            assert saved.execute(
                "SELECT 1 FROM sqlite_master WHERE name='watermark_library'"
            ).fetchone() is None
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 24
        migrate(db, target=24)
        assert list((tmp_path / "backups").iterdir()) == backups
    finally:
        db.close()


def test_fresh_install_does_not_create_a_backup(tmp_path):
    db = Database(tmp_path / "new.db")
    try:
        migrate(db)
        assert not (tmp_path / "backups").exists()
    finally:
        db.close()


def test_failed_backup_leaves_existing_schema_unchanged(tmp_path):
    db = Database(tmp_path / "frameflow.db")
    try:
        migrate(db, target=23)
        (tmp_path / "backups").write_text("not a directory")
        with pytest.raises(FileExistsError):
            migrate(db)
        assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 23
        assert db.connection().execute(
            "SELECT 1 FROM sqlite_master WHERE name='watermark_library'"
        ).fetchone() is None
    finally:
        db.close()
