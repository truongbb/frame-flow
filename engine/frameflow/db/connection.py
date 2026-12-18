import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from frameflow.domain.job import JobEventDraft
from frameflow.domain.time import Clock, SystemClock, format_utc
from frameflow.errors import DatabaseBusy, NestedTransactionError
from frameflow.jobs.events import EventPublisher

log = logging.getLogger(__name__)


class Transaction:
    def __init__(self, conn: sqlite3.Connection, clock: Clock, immediate: bool = True) -> None:
        self.conn = conn
        self.now = clock.now()
        self.now_iso = format_utc(self.now)
        self.immediate = immediate
        self._drafts: list[JobEventDraft] = []
        self._commit_hooks: list[Callable[[], None]] = []
        self._rollback_hooks: list[Callable[[], None]] = []

    def emit(self, draft: JobEventDraft) -> None:
        self._drafts.append(draft)

    def after_commit(self, fn: Callable[[], None]) -> None:
        self._commit_hooks.append(fn)

    def on_rollback(self, fn: Callable[[], None]) -> None:
        self._rollback_hooks.append(fn)


def _busy(exc: BaseException) -> bool:
    return isinstance(exc, sqlite3.OperationalError) and (
        "locked" in str(exc).lower() or "busy" in str(exc).lower()
    )


class Database:
    def __init__(
        self,
        path: Path,
        *,
        publisher: EventPublisher | None = None,
        clock: Clock | None = None,
        busy_timeout_ms: int = 15000,
    ):
        self.path = Path(path)
        self.publisher = publisher
        self.clock = clock or SystemClock()
        self.busy_timeout_ms = busy_timeout_ms
        self._local = threading.local()
        # Keep the owning thread with each connection. FastAPI/AnyIO may retire
        # request-pool threads, but a thread-local value alone does not close its
        # SQLite connection when that happens.
        self._connections: list[tuple[threading.Thread, sqlite3.Connection]] = []
        self._lock = threading.Lock()

    def _prune_dead_connections(self) -> None:
        """Close SQLite connections owned by threads that have exited."""
        live: list[tuple[threading.Thread, sqlite3.Connection]] = []
        for owner, conn in self._connections:
            if owner.is_alive():
                live.append((owner, conn))
                continue
            conn.close()
        self._connections = live

    def connection(self) -> sqlite3.Connection:
        with self._lock:
            # Prune before opening a replacement connection so recovery still
            # works when the process is already at its FD limit.
            self._prune_dead_connections()
            conn = getattr(self._local, "conn", None)
            if conn is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(
                    self.path,
                    timeout=self.busy_timeout_ms / 1000,
                    isolation_level=None,
                    check_same_thread=False,
                )
                try:
                    conn.row_factory = sqlite3.Row
                    conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
                    conn.execute("PRAGMA foreign_keys=ON")
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=NORMAL")
                except BaseException:
                    conn.close()
                    raise
                self._local.conn = conn
                self._connections.append((threading.current_thread(), conn))
        return cast(sqlite3.Connection, conn)

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[Transaction]:
        conn = self.connection()
        if conn.in_transaction:
            raise NestedTransactionError("Transaction already active in this thread")
        tx = None
        committed = False
        try:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            tx = Transaction(conn, self.clock, immediate)
            yield tx
            revisions = []
            for draft in tx._drafts:
                row = (
                    conn.execute(
                        "SELECT revision FROM batches WHERE id=?", (draft.batch_id,)
                    ).fetchone()
                    if draft.batch_id
                    else None
                )
                revisions.append(row[0] if row else None)
            conn.execute("COMMIT")
            committed = True
        except BaseException as exc:
            if not committed:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if tx:
                    for fn in reversed(tx._rollback_hooks):
                        try:
                            fn()
                        except Exception:
                            log.exception("Rollback hook failed")
            if _busy(exc):
                raise DatabaseBusy("Database is busy; retry the request") from exc
            raise
        assert tx is not None
        if self.publisher:
            for draft, revision in zip(tx._drafts, revisions):
                try:
                    self.publisher.publish(draft, batch_revision=revision)
                except Exception:
                    log.exception("Event publication failed after commit")
        for fn in tx._commit_hooks:
            try:
                fn()
            except Exception:
                log.exception("After commit hook failed")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connection()
        if conn.in_transaction:
            raise NestedTransactionError("Transaction already active in this thread")
        conn.execute("BEGIN")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        with self._lock:
            for _, conn in self._connections:
                conn.close()
            self._connections.clear()
        self._local = threading.local()
