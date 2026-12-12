from collections.abc import Sequence
from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    VoiceArtifactStatus,
)

T = TypeVar("T")
from frameflow.db.rows import insert, select
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.artifact import VoiceArtifact


def insert_voice_artifact(tx: Transaction, voice: VoiceArtifact) -> VoiceArtifact:
    return insert(tx, "voice_artifacts", voice)


def list_voice_artifacts(
    conn: Connection, segment_ids: Sequence[str], *, status: VoiceArtifactStatus | None = None
) -> list[VoiceArtifact]:
    if not segment_ids:
        return []
    where = "segment_id IN (" + ",".join("?" for _ in segment_ids) + ")"
    args = list(segment_ids)
    if status is not None:
        where += " AND status=?"
        args.append(status)
    return select(conn, "voice_artifacts", VoiceArtifact, where, args)


def set_voice_artifact_status(
    tx: Transaction, voice_artifact_ids: Sequence[str], status: VoiceArtifactStatus
) -> None:
    tx.conn.executemany(
        "UPDATE voice_artifacts SET status=? WHERE id=?", [(status, i) for i in voice_artifact_ids]
    )
