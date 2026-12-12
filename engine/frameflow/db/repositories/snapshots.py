from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.render import RenderSnapshotBody

T = TypeVar("T")
from frameflow.db.rows import get, insert, select
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.hashing import sha256_json
from frameflow.domain.render import RenderSnapshot
from frameflow.domain.types import new_id
from frameflow.errors import SnapshotCorrupt


def insert_render_snapshot(
    tx: Transaction, *, project_id: str, source_video_id: str, body: RenderSnapshotBody
) -> RenderSnapshot:
    if body.project_id != project_id or body.source_video_id != source_video_id:
        raise ValueError("Snapshot identity mismatch")
    s = RenderSnapshot(
        id=new_id(),
        project_id=project_id,
        source_video_id=source_video_id,
        schema_version=1,
        body=body,
        canonical_sha256=sha256_json(body),
        created_at=tx.now_iso,
    )
    return insert(tx, "render_snapshots", s)


def get_render_snapshot(conn: Connection, snapshot_id: str) -> RenderSnapshot | None:
    s = get(conn, "render_snapshots", RenderSnapshot, "id", snapshot_id)
    if s and sha256_json(s.body) != s.canonical_sha256:
        raise SnapshotCorrupt("Snapshot hash mismatch")
    return s


def list_render_snapshots(conn: Connection, source_video_id: str) -> list[RenderSnapshot]:
    return [
        require(get_render_snapshot(conn, s.id))
        for s in select(
            conn, "render_snapshots", RenderSnapshot, "source_video_id=?", (source_video_id,)
        )
    ]
