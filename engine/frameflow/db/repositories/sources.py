from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    Platform,
)
from frameflow.domain.preset import LocalizationSettings

T = TypeVar("T")
from frameflow.db.rows import decode, get, insert, select, update
from frameflow.errors import NotFound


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
