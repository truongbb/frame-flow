from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction

T = TypeVar("T")
from frameflow.db.rows import get, insert, update
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import RenderSpec


def upsert_render_spec(tx: Transaction, spec: RenderSpec) -> RenderSpec:
    src = require(get_source_video(tx.conn, spec.source_video_id))
    if spec.revision != src.editor_revision:
        raise ValueError("Render spec revision must equal current editor revision")
    spec = spec.model_copy(update={"updated_at": tx.now_iso})
    if get_render_spec(tx.conn, spec.source_video_id):
        return update(tx, "render_specs", spec, key="source_video_id")
    return insert(tx, "render_specs", spec)


def get_render_spec(conn: Connection, source_video_id: str) -> RenderSpec | None:
    return get(conn, "render_specs", RenderSpec, "source_video_id", source_video_id)
