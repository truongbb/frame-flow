from collections.abc import Sequence
from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction

T = TypeVar("T")
from frameflow.db.rows import get, insert, select, update
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.segment import Segment


def insert_segments(tx: Transaction, segments: Sequence[Segment]) -> None:
    for s in segments:
        insert(tx, "segments", s)


def get_segment(conn: Connection, segment_id: str) -> Segment | None:
    return get(conn, "segments", Segment, "id", segment_id)


def list_active_segments(conn: Connection, extraction_id: str) -> list[Segment]:
    return select(
        conn,
        "segments",
        Segment,
        "extraction_id=? AND deleted_at IS NULL",
        (extraction_id,),
        "ordinal",
    )


def update_segment(tx: Transaction, segment: Segment) -> Segment:
    segment = Segment.model_validate(segment.model_dump())
    return update(tx, "segments", segment.model_copy(update={"updated_at": tx.now_iso}))


def tombstone_segments(tx: Transaction, segment_ids: Sequence[str]) -> None:
    tx.conn.executemany(
        "UPDATE segments SET deleted_at=?,updated_at=? WHERE id=?",
        [(tx.now_iso, tx.now_iso, i) for i in segment_ids],
    )


def list_user_edited_segment_ids(conn: Connection, extraction_id: str) -> list[str]:
    """Segments carrying manual-edit provenance; an automatic needs_review cannot erase it."""
    return [
        r[0]
        for r in conn.execute(
            "SELECT id FROM segments WHERE extraction_id=? AND (user_edited_at IS NOT NULL "
            "OR deleted_at IS NOT NULL OR review_status IN ('edited','approved')) ORDER BY ordinal",
            (extraction_id,),
        )
    ]
