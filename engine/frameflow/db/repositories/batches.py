from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    BatchStatus,
)

T = TypeVar("T")
from frameflow.db.rows import get, insert, update
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.batch import Batch


def insert_batch(tx: Transaction, batch: Batch) -> Batch:
    return insert(tx, "batches", batch)


def get_batch(conn: Connection, batch_id: str) -> Batch | None:
    return get(conn, "batches", Batch, "id", batch_id)


def get_batch_for_project(conn: Connection, batch_id: str, project_id: str) -> Batch | None:
    b = get_batch(conn, batch_id)
    return b if b and b.project_id == project_id else None


def update_batch(
    tx: Transaction,
    batch_id: str,
    *,
    status: BatchStatus | None = None,
    completed_count: int | None = None,
    failed_count: int | None = None,
    started_at: str | None = None,
    completed_at: str | None = None,
) -> Batch:
    b = require(get_batch(tx.conn, batch_id))
    fields = {
        k: v
        for k, v in locals().items()
        if k in ("status", "completed_count", "failed_count", "started_at", "completed_at")
        and v is not None
    }
    fields["revision"] = b.revision + 1
    return update(tx, "batches", Batch.model_validate({**b.model_dump(), **fields}))


def bump_batch_revision(tx: Transaction, batch_id: str) -> int:
    tx.conn.execute("UPDATE batches SET revision=revision+1 WHERE id=?", (batch_id,))
    return require(get_batch(tx.conn, batch_id)).revision
