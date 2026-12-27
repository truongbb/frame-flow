from __future__ import annotations
from pathlib import Path
from frameflow.domain.recap import RecapArtifact, RecapItem
from frameflow.domain.types import new_id
from frameflow.db.repositories.recap import insert_recap_artifact, insert_recap_item
from frameflow.media.recap_ingest import normalize_recap_input

def import_local_video(project, recap_id: str, path: str, tx, tools=None) -> RecapItem:
    item_id = new_id(); work = Path(project.root_path) / "recap" / recap_id / "items" / item_id
    normalized = normalize_recap_input(Path(path), work, tools)
    artifact = RecapArtifact(id=new_id(), project_id=project.id, recap_project_id=recap_id, item_id=item_id, kind="video", rel_path=f"recap/{recap_id}/items/{item_id}/normalized.mp4", sha256=normalized.sha256, size_bytes=normalized.path.stat().st_size)
    item = insert_recap_item(tx, project.id, RecapItem(id=item_id, recap_project_id=recap_id, ordinal=0, source_kind="local", source_artifact_id=None, duration_ms=normalized.duration_ms))
    insert_recap_artifact(tx, artifact)
    tx.conn.execute("UPDATE recap_items SET source_artifact_id=? WHERE id=?", (artifact.id, item_id))
    return RecapItem.model_validate({**item.model_dump(), "source_artifact_id": artifact.id})

def import_video_url(project, recap_id: str, url: str, credentials, tx, tools=None) -> RecapItem:
    raise NotImplementedError("URL imports are queued by the source adapter")
