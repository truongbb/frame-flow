from collections.abc import Sequence
from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    Platform,
    SourceStatus,
)
from frameflow.domain.preset import LocalizationSettings

T = TypeVar("T")
from frameflow.db.rows import decode, get, insert, select, update
from frameflow.errors import ErrorCode, NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


import sqlite3

from frameflow.domain.source import SourceVideo
from frameflow.errors import DuplicateSource


def find_duplicate_source(
    conn: Connection,
    project_id: str,
    *,
    platform: Platform,
    platform_source_id: str | None,
    source_hash: str | None,
) -> SourceVideo | None:
    return decode(
        SourceVideo,
        conn.execute(
            "SELECT * FROM source_videos WHERE project_id=? AND ((platform=? AND platform_source_id=? AND platform_source_id IS NOT NULL) OR (source_hash=? AND source_hash IS NOT NULL)) LIMIT 1",
            (project_id, platform, platform_source_id, source_hash),
        ).fetchone(),
    )


def insert_source_video(tx: Transaction, source: SourceVideo) -> SourceVideo:
    try:
        return insert(tx, "source_videos", source)
    except sqlite3.IntegrityError:
        old = find_duplicate_source(
            tx.conn,
            source.project_id,
            platform=source.platform,
            platform_source_id=source.platform_source_id,
            source_hash=source.source_hash,
        )
        if old:
            raise DuplicateSource(existing_source_id=old.id) from None
        raise


def _source_filter(
    project_id: str, batch_id: str | None, status: SourceStatus | None, search: str
) -> tuple[list[str], list[object]]:
    where = ["project_id=?"]
    args: list[object] = [project_id]
    if batch_id is not None:
        where.append("batch_id=?")
        args.append(batch_id)
    if status is not None:
        where.append("source_status=?")
        args.append(SourceStatus(status))
    if search.strip():
        where.append("instr(lower(coalesce(title, '') || ' ' || source_ref), lower(?))>0")
        args.append(search.strip())
    return where, args


def list_sources_for_project(
    conn: Connection,
    project_id: str,
    *,
    limit: int,
    after: tuple[str, str] | None = None,
    offset: int | None = None,
    batch_id: str | None = None,
    status: SourceStatus | None = None,
    search: str = "",
) -> list[SourceVideo]:
    """Newest first; ``after`` is the (created_at, id) of the last row already returned, ``offset`` a row skip."""
    where, args = _source_filter(project_id, batch_id, status, search)
    if after is not None and offset is None:
        where.append("(created_at<? OR (created_at=? AND id<?))")
        args.extend([after[0], after[0], after[1]])
    tail = " LIMIT ? OFFSET ?" if offset is not None else " LIMIT ?"
    page: tuple[object, ...] = (limit, offset) if offset is not None else (limit,)
    rows = conn.execute(
        f"SELECT * FROM source_videos WHERE {' AND '.join(where)} "
        f"ORDER BY created_at DESC, id DESC{tail}",
        (*args, *page),
    ).fetchall()
    return [s for s in (decode(SourceVideo, r) for r in rows) if s is not None]


def count_sources_for_project(
    conn: Connection,
    project_id: str,
    *,
    batch_id: str | None = None,
    status: SourceStatus | None = None,
    search: str = "",
) -> int:
    where, args = _source_filter(project_id, batch_id, status, search)
    row = conn.execute(
        f"SELECT count(*) FROM source_videos WHERE {' AND '.join(where)}", args
    ).fetchone()
    return int(row[0])


def find_source_by_ref(
    conn: Connection, project_id: str, *, platform: Platform, source_ref: str
) -> SourceVideo | None:
    return decode(
        SourceVideo,
        conn.execute(
            "SELECT * FROM source_videos WHERE project_id=? AND platform=? AND source_ref=? "
            "ORDER BY created_at, id LIMIT 1",
            (project_id, Platform(platform), source_ref),
        ).fetchone(),
    )


def mark_sources_status(
    tx: Transaction,
    *,
    from_status: SourceStatus,
    to_status: SourceStatus,
    error_code: ErrorCode | None,
    source_ids: Sequence[str] | None = None,
) -> list[str]:
    """Conditionally move sources between statuses; returns the IDs that changed."""
    if source_ids is not None and not source_ids:
        return []
    where = "source_status=?"
    args: list[object] = [SourceStatus(from_status)]
    if source_ids is not None:
        where += f" AND id IN ({','.join('?' for _ in source_ids)})"
        args.extend(source_ids)
    ids = [r[0] for r in tx.conn.execute(f"SELECT id FROM source_videos WHERE {where}", args)]
    if ids:
        tx.conn.execute(
            f"UPDATE source_videos SET source_status=?, error_code=?, updated_at=? "
            f"WHERE id IN ({','.join('?' for _ in ids)})",
            (SourceStatus(to_status), error_code, tx.now_iso, *ids),
        )
    return ids


def get_source_video(conn: Connection, source_id: str) -> SourceVideo | None:
    return get(conn, "source_videos", SourceVideo, "id", source_id)


def get_source_video_for_project(
    conn: Connection, source_id: str, project_id: str
) -> SourceVideo | None:
    s = get_source_video(conn, source_id)
    return s if s and s.project_id == project_id else None


def list_sources_by_batch(conn: Connection, batch_id: str) -> list[SourceVideo]:
    return select(conn, "source_videos", SourceVideo, "batch_id=?", (batch_id,))


def update_source_video(tx: Transaction, source_id: str, **fields: object) -> SourceVideo:
    allowed = {
        "source_hash",
        "source_path",
        "proxy_path",
        "thumbnail_path",
        "duration_ms",
        "width",
        "height",
        "frame_rate",
        "source_status",
        "separation_artifact_ids",
        "preset_id",
        "preset_revision",
        "platform_source_id",
        "title",
        "error_code",
        "duplicate_of_source_id",
    }
    if fields.keys() - allowed:
        raise ValueError("Only media facts may be updated")
    s = require(get_source_video(tx.conn, source_id))
    return update(
        tx,
        "source_videos",
        SourceVideo.model_validate({**s.model_dump(), **fields, "updated_at": tx.now_iso}),
    )


def set_localization_settings(
    tx: Transaction, source_id: str, settings: LocalizationSettings
) -> SourceVideo:
    s = require(get_source_video(tx.conn, source_id))
    return update(
        tx,
        "source_videos",
        s.model_copy(update={"localization_settings": settings, "updated_at": tx.now_iso}),
    )


def set_active_extraction(
    tx: Transaction, source_id: str, extraction_id: str | None
) -> SourceVideo:
    s = require(get_source_video(tx.conn, source_id))
    return update(
        tx,
        "source_videos",
        s.model_copy(update={"active_extraction_id": extraction_id, "updated_at": tx.now_iso}),
    )
