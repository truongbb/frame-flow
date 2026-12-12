import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from frameflow.db.connection import Database
from frameflow.db.migrate import SCHEMA_VERSION, migrate
from frameflow.domain.job import JobEventDraft
from frameflow.domain.types import new_id
from frameflow.errors import DatabaseBusy, NestedTransactionError, SubscriptionClosed


def draft(project=None, batch=None):
    return JobEventDraft(
        job_id=new_id(),
        project_id=project,
        source_video_id=None,
        job_revision=2,
        batch_id=batch,
        event_type="state_changed",
        state="queued",
        step="queued",
        progress=None,
        artifact_id=None,
        message="queued",
    )


def test_commit_and_rollback_publication_hooks(app_db, publisher, project, make_batch):
    batch = make_batch()
    ran = []
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE batches SET revision=revision+1 WHERE id=?", (batch.id,))
        tx.emit(draft(project.id, batch.id))
        tx.after_commit(lambda: ran.append("committed"))
        assert publisher.published == []
    assert publisher.published[0].batch_revision == 2 and ran == ["committed"]
    publisher.published.clear()
    with pytest.raises(RuntimeError), app_db.transaction() as tx:
        tx.conn.execute("UPDATE projects SET name='bad' WHERE id=?", (project.id,))
        tx.emit(draft(project.id))
        tx.on_rollback(lambda: ran.append("a"))
        tx.on_rollback(lambda: ran.append("b"))
        raise RuntimeError()
    assert publisher.published == [] and ran[-2:] == ["b", "a"]
    assert app_db.connection().execute("SELECT name FROM projects").fetchone()[0] == project.name


def test_pragmas_nested_and_migrations(app_db):
    c = app_db.connection()
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA busy_timeout").fetchone()[0] == 15000
    assert migrate(app_db) == SCHEMA_VERSION
    with app_db.transaction(), pytest.raises(NestedTransactionError), app_db.transaction():
        pass


def test_concurrent_writers_serialize_without_lock_errors(app_db):
    app_db.connection().execute("CREATE TABLE counter(n INTEGER)")
    app_db.connection().execute("INSERT INTO counter VALUES(0)")

    def work(_):
        for i in range(50):
            with app_db.transaction() as tx:
                tx.conn.execute("UPDATE counter SET n=n+1")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, range(2)))
    assert app_db.connection().execute("SELECT n FROM counter").fetchone()[0] == 100


def test_lock_held_past_timeout_raises_database_busy(tmp_path):
    db = Database(tmp_path / "lock.db", busy_timeout_ms=50)
    migrate(db)
    other = sqlite3.connect(db.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(DatabaseBusy) as err, db.transaction():
            pass
        assert err.value.retryable and err.value.status_code == 503
    finally:
        other.rollback()
        other.close()
        db.close()


def test_publisher_sequence_increases_and_overflow_closes(publisher):
    def work(_):
        for i in range(25):
            publisher.publish(draft(), batch_revision=None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work, range(4)))
    assert {e.sequence for e in publisher.published} == set(range(1, 101))
    sub = publisher.subscribe(maxsize=2)
    for i in range(3):
        publisher.publish(draft(), batch_revision=None)
    assert sub.overflowed
    with pytest.raises(SubscriptionClosed):
        asyncio.run(sub.get())
