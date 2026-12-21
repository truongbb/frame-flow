"""Current assembled voice track per source (R8): M4 records, M7 marks stale, M5 pins."""

from __future__ import annotations

import sqlite3

from frameflow.db.connection import Transaction
from frameflow.domain.voice_track import VoiceTrackRef


def _ref(row: sqlite3.Row | None) -> VoiceTrackRef | None:
    if row is None:
        return None
    return VoiceTrackRef(
        source_video_id=row["source_video_id"],
        artifact_id=row["artifact_id"],
        stale=bool(row["stale"]),
        updated_at=row["updated_at"],
        voice_engine=row["voice_engine"],
    )


def record_voice_track(
    tx: Transaction, source_video_id: str, artifact_id: str, *, voice_engine: str | None = None
) -> VoiceTrackRef:
    """Pin the assembled track; ``voice_engine`` is the engine that spoke it (None = unknown)."""
    tx.conn.execute(
        "INSERT INTO source_voice_tracks(source_video_id,artifact_id,stale,updated_at,voice_engine) "
        "VALUES(?,?,0,?,?) ON CONFLICT(source_video_id) DO UPDATE SET "
        "artifact_id=excluded.artifact_id,stale=0,updated_at=excluded.updated_at,"
        "voice_engine=excluded.voice_engine",
        (source_video_id, artifact_id, tx.now_iso, voice_engine),
    )
    ref = get_voice_track(tx.conn, source_video_id)
    assert ref is not None
    return ref


def mark_voice_track_stale(tx: Transaction, source_video_id: str) -> None:
    tx.conn.execute(
        "UPDATE source_voice_tracks SET stale=1,updated_at=? WHERE source_video_id=?",
        (tx.now_iso, source_video_id),
    )


def get_voice_track(conn: sqlite3.Connection, source_video_id: str) -> VoiceTrackRef | None:
    return _ref(
        conn.execute(
            "SELECT * FROM source_voice_tracks WHERE source_video_id=?", (source_video_id,)
        ).fetchone()
    )
