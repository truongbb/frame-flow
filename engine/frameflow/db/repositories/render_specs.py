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
from frameflow.domain.segment import Segment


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


def name_region_ids(conn: Connection, source_video_id: str) -> set[str]:
    """Regions holding character name cards ("label"): shown translated, never voiced."""
    spec = get_render_spec(conn, source_video_id)
    return {r.id for r in spec.value.subtitle_regions if r.kind == "label"} if spec else set()


def is_voiced(segment: Segment, name_regions: set[str]) -> bool:
    """The one rule for whether a cue is spoken: its own flag, and never a name card."""
    return segment.voice_enabled and (segment.region_id is None or segment.region_id not in name_regions)


def voice_view(conn: Connection, source_video_id: str, segments: list[Segment]) -> list[Segment]:
    """``segments`` as voicing sees them: a cue in a character name region is not voice-enabled."""
    names = name_region_ids(conn, source_video_id)
    if not names:
        return segments
    return [
        s if is_voiced(s, names) or not s.voice_enabled else s.model_copy(update={"voice_enabled": False})
        for s in segments
    ]
