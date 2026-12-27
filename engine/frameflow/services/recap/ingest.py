from __future__ import annotations
from pathlib import Path
from frameflow.domain.recap import RecapArtifact, RecapItem
from frameflow.domain.types import new_id
from frameflow.db.repositories.recap import insert_recap_artifact, insert_recap_item
from frameflow.media.recap_ingest import normalize_recap_input
from frameflow.errors import PathOutsideProject

def import_local_video(project, recap_id: str, path: str, tx, tools=None) -> RecapItem:
    source = Path(path).expanduser().resolve()
    root = Path(project.root_path).resolve()
    if not source.is_relative_to(root):
        raise PathOutsideProject("Path escapes project")
    item_id = new_id(); work = root / "recap" / recap_id / "items" / item_id
    normalized = normalize_recap_input(Path(path), work, tools)
    artifact = RecapArtifact(id=new_id(), project_id=project.id, recap_project_id=recap_id, item_id=item_id, kind="video", rel_path=f"recap/{recap_id}/items/{item_id}/normalized.mp4", sha256=normalized.sha256, size_bytes=normalized.path.stat().st_size)
    ordinal = tx.conn.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?", (recap_id,)).fetchone()[0]
    if tx.conn.execute("SELECT 1 FROM recap_artifacts WHERE project_id=? AND sha256=?", (project.id, normalized.sha256)).fetchone():
        raise ValueError("Duplicate recap input checksum")
    item = insert_recap_item(tx, project.id, RecapItem(id=item_id, recap_project_id=recap_id, ordinal=ordinal, source_kind="local", source_artifact_id=None, duration_ms=normalized.duration_ms))
    insert_recap_artifact(tx, artifact)
    tx.conn.execute("UPDATE recap_items SET source_artifact_id=? WHERE id=?", (artifact.id, item_id))
    return RecapItem.model_validate({**item.model_dump(), "source_artifact_id": artifact.id})

def import_video_url(project, recap_id: str, url: str, credentials, tx, tools=None) -> RecapItem:
    from frameflow.media.sources.base import SourceInput, parse_source_input
    ref = parse_source_input(SourceInput(kind="url", value=url))
    ordinal = tx.conn.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?", (recap_id,)).fetchone()[0]
    return insert_recap_item(tx, project.id, RecapItem(id=new_id(), recap_project_id=recap_id, ordinal=ordinal, source_kind="url", source_url=ref.source_ref))
