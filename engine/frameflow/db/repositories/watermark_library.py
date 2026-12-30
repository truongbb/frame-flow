"""The app-wide watermark library: watermarks that presets and videos pick from."""

from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.db.repositories.presets import list_presets, require
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.library import WatermarkLibraryItem, effective_watermark_slots
from frameflow.domain.preset import Preset
from frameflow.errors import RevisionConflict

TABLE = "watermark_library"
# Fields that make two items the same content (ids, names, revisions and paths aside).
_CONTENT_FIELDS = (
    "kind",
    "text",
    "image_sha256",
    "font_sha256",
    "font_size_px",
    "font_color",
    "outline_color",
    "outline_px",
    "opacity",
    "placement",
)


def insert_watermark_item(tx: Transaction, item: WatermarkLibraryItem) -> WatermarkLibraryItem:
    return insert(tx, TABLE, item)


def get_watermark_item(conn: Connection, item_id: str) -> WatermarkLibraryItem | None:
    return get(conn, TABLE, WatermarkLibraryItem, "id", item_id)


def list_watermark_items(conn: Connection) -> list[WatermarkLibraryItem]:
    return select(conn, TABLE, WatermarkLibraryItem, order="name, created_at, rowid")


def watermark_name_taken(conn: Connection, name: str, *, exclude_id: str | None = None) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM {TABLE} WHERE name=? AND id<>? LIMIT 1", (name, exclude_id or "")
    ).fetchone()
    return row is not None


def update_watermark_item(
    tx: Transaction, item: WatermarkLibraryItem, *, expected_revision: int
) -> WatermarkLibraryItem:
    """Store ``item`` over the row with its id; bumps ``revision`` and ``updated_at``.

    Raises ``NotFound`` for a missing row and ``RevisionConflict`` for a stale revision.
    """
    old = require(get_watermark_item(tx.conn, item.id))
    if old.revision != expected_revision:
        raise RevisionConflict(current_revision=old.revision)
    result = WatermarkLibraryItem.model_validate(
        {
            **item.model_dump(),
            "revision": old.revision + 1,
            "created_at": old.created_at,
            "updated_at": tx.now_iso,
        }
    )
    return update(tx, TABLE, result)


def delete_watermark_item(tx: Transaction, item_id: str) -> WatermarkLibraryItem:
    """Delete the row and return it, so the caller can unlink its files after the commit.

    The in-use check (``presets_using_watermark``) is the caller's, in the same transaction.
    """
    item = require(get_watermark_item(tx.conn, item_id))
    tx.conn.execute(f"DELETE FROM {TABLE} WHERE id=?", (item_id,))
    return item


def presets_using_watermark(conn: Connection, item_id: str) -> list[Preset]:
    return [
        p
        for p in list_presets(conn)
        if any(s.library_id == item_id for s in effective_watermark_slots(p))
    ]


def find_same_content(conn: Connection, item: WatermarkLibraryItem) -> WatermarkLibraryItem | None:
    """An existing item with the same content as ``item`` (same file hashes and fields)."""
    want = item.model_dump(include=set(_CONTENT_FIELDS))
    for existing in list_watermark_items(conn):
        if existing.id != item.id and existing.model_dump(include=set(_CONTENT_FIELDS)) == want:
            return existing
    return None
