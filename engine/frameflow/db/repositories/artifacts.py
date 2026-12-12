from collections.abc import Sequence
from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    ArtifactKind,
)

T = TypeVar("T")
from frameflow.db.rows import decode, get, insert, select
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.artifact import Artifact
from frameflow.security.paths import normalize_rel_path


def insert_artifact(tx: Transaction, artifact: Artifact) -> Artifact:
    normalize_rel_path(artifact.path)
    return insert(tx, "artifacts", artifact)


def get_artifact(conn: Connection, artifact_id: str) -> Artifact | None:
    return get(conn, "artifacts", Artifact, "id", artifact_id)


def get_artifact_by_path(conn: Connection, project_id: str, path: str) -> Artifact | None:
    return decode(
        Artifact,
        conn.execute(
            "SELECT * FROM artifacts WHERE project_id=? AND path=?",
            (project_id, normalize_rel_path(path)),
        ).fetchone(),
    )


def get_artifact_for_project(
    conn: Connection, artifact_id: str, project_id: str
) -> Artifact | None:
    a = get_artifact(conn, artifact_id)
    return a if a and a.project_id == project_id else None


def list_artifacts(
    conn: Connection,
    project_id: str,
    *,
    kind: ArtifactKind | None = None,
    source_video_id: str | None = None,
) -> list[Artifact]:
    where = "project_id=?"
    args = [project_id]
    if kind is not None:
        where += " AND kind=?"
        args.append(kind)
    if source_video_id is not None:
        where += " AND source_video_id=?"
        args.append(source_video_id)
    return select(conn, "artifacts", Artifact, where, args)


def mark_artifacts_stale(tx: Transaction, artifact_ids: Sequence[str]) -> None:
    tx.conn.executemany(
        "UPDATE artifacts SET status='stale' WHERE id=?", [(i,) for i in artifact_ids]
    )
