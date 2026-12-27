from __future__ import annotations

import json
import shutil
from pathlib import Path

from frameflow.db.repositories.recap import (
    insert_recap_artifact,
    insert_recap_item,
    insert_recap_job,
)
from frameflow.domain.hashing import sha256_json
from frameflow.domain.recap import RecapArtifact, RecapItem, RecapJob
from frameflow.domain.types import new_id
from frameflow.errors import PathOutsideProject, ValidationFailed
from frameflow.media.recap_ingest import normalize_recap_input
from frameflow.media.sources.services import adapter_for
from frameflow.security.paths import resolve_project_path


def import_local_video(project, recap_id: str, path: str, tx, tools=None) -> RecapItem:
    source = Path(path).expanduser().resolve()
    root = Path(project.root_path).resolve()
    if not source.is_relative_to(root):
        raise PathOutsideProject("Path escapes project")
    item_id = new_id()
    work = resolve_project_path(root, f"recap/{recap_id}/items/{item_id}")
    if work.resolve() != work:
        raise PathOutsideProject("Recap output cannot use symlinks")
    work.mkdir(parents=True)
    try:
        normalized = normalize_recap_input(source, work, tools)
        artifact = RecapArtifact(id=new_id(), project_id=project.id, recap_project_id=recap_id, item_id=item_id, kind="video", rel_path=f"recap/{recap_id}/items/{item_id}/normalized.mp4", sha256=normalized.sha256, size_bytes=normalized.path.stat().st_size)
        ordinal = tx.conn.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?", (recap_id,)).fetchone()[0]
        if tx.conn.execute("SELECT 1 FROM recap_artifacts WHERE project_id=? AND sha256=?", (project.id, normalized.sha256)).fetchone():
            raise ValueError("Duplicate recap input checksum")
        item = insert_recap_item(tx, project.id, RecapItem(id=item_id, recap_project_id=recap_id, ordinal=ordinal, source_kind="local", source_artifact_id=None, duration_ms=normalized.duration_ms))
        insert_recap_artifact(tx, artifact)
        tx.conn.execute("UPDATE recap_items SET source_artifact_id=? WHERE id=?", (artifact.id, item_id))
        return RecapItem.model_validate({**item.model_dump(), "source_artifact_id": artifact.id})
    
    except Exception:
        shutil.rmtree(work)
        raise

def import_video_url(project, recap_id: str, url: str, services, tx) -> RecapItem:
    from frameflow.media.sources.base import SourceInput, parse_source_input
    ref = parse_source_input(SourceInput(kind="url", value=url),disabled=services.disabled_platforms)
    adapter = adapter_for(ref.platform, services)
    row = tx.conn.execute("SELECT settings_json FROM recap_projects WHERE project_id=? AND id=?", (project.id,recap_id)).fetchone()
    if not row or not json.loads(row[0]).get("rights_acknowledged"):
        raise ValidationFailed("Rights acknowledgement is required")
    ordinal = tx.conn.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?", (recap_id,)).fetchone()[0]
    item = insert_recap_item(tx, project.id, RecapItem(id=new_id(), recap_project_id=recap_id, ordinal=ordinal, source_kind="url", source_url=ref.source_ref))
    payload = {"source_ref": ref.source_ref, "platform": ref.platform.value, "platform_source_id": ref.platform_source_id, "adapter": adapter.config_id, "credential_platform": ref.platform.value, "rights_acknowledged": True}
    # Immutable input per item, verified by the job hash. Credentials stay in CredentialStore.
    tx.conn.execute("UPDATE recap_projects SET settings_json=json_set(settings_json,?,json(?)) WHERE id=?", (f"$.import_inputs.{item.id}",json.dumps(payload),recap_id))
    insert_recap_job(tx, RecapJob(id=new_id(), project_id=project.id, recap_project_id=recap_id, item_id=item.id, stage="import", input_revision=item.revision, input_hash=sha256_json(payload), created_at=tx.now_iso))
    return item
