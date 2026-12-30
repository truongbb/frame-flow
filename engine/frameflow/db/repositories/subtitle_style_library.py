"""The app-wide subtitle style library: presentation styles that presets and videos pick from."""

from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.db.repositories.presets import list_presets, require
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.library import SubtitleStyleLibraryItem
from frameflow.domain.preset import Preset
from frameflow.errors import RevisionConflict

TABLE = "subtitle_style_library"


def insert_style_item(tx: Transaction, item: SubtitleStyleLibraryItem) -> SubtitleStyleLibraryItem:
    return insert(tx, TABLE, item)


def get_style_item(conn: Connection, item_id: str) -> SubtitleStyleLibraryItem | None:
    return get(conn, TABLE, SubtitleStyleLibraryItem, "id", item_id)


def list_style_items(conn: Connection) -> list[SubtitleStyleLibraryItem]:
    return select(conn, TABLE, SubtitleStyleLibraryItem, order="name, created_at, rowid")


def style_name_taken(conn: Connection, name: str, *, exclude_id: str | None = None) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM {TABLE} WHERE name=? AND id<>? LIMIT 1", (name, exclude_id or "")
    ).fetchone()
    return row is not None


def update_style_item(
    tx: Transaction, item: SubtitleStyleLibraryItem, *, expected_revision: int
) -> SubtitleStyleLibraryItem:
    """Store ``item`` over the row with its id; bumps ``revision`` and ``updated_at``.

    Raises ``NotFound`` for a missing row and ``RevisionConflict`` for a stale revision.
    """
    old = require(get_style_item(tx.conn, item.id))
    if old.revision != expected_revision:
        raise RevisionConflict(current_revision=old.revision)
    result = SubtitleStyleLibraryItem.model_validate(
        {
            **item.model_dump(),
            "revision": old.revision + 1,
            "created_at": old.created_at,
            "updated_at": tx.now_iso,
        }
    )
    return update(tx, TABLE, result)


def delete_style_item(tx: Transaction, item_id: str) -> SubtitleStyleLibraryItem:
    """Delete the row and return it, so the caller can unlink its font after the commit.

    The in-use check (``presets_using_style``) is the caller's, in the same transaction.
    """
    item = require(get_style_item(tx.conn, item_id))
    tx.conn.execute(f"DELETE FROM {TABLE} WHERE id=?", (item_id,))
    return item


def presets_using_style(conn: Connection, item_id: str) -> list[Preset]:
    return [p for p in list_presets(conn) if p.subtitle_style_id == item_id]


def find_same_content(
    conn: Connection, item: SubtitleStyleLibraryItem
) -> SubtitleStyleLibraryItem | None:
    """An existing item with the same style fields and the same font file hash."""
    for existing in list_style_items(conn):
        if (
            existing.id != item.id
            and existing.style == item.style
            and existing.font_sha256 == item.font_sha256
        ):
            return existing
    return None
