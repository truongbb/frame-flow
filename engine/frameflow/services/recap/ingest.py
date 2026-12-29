from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frameflow.db.repositories.recap import (
    insert_recap_item,
)
from frameflow.domain.hashing import sha256_json
from frameflow.domain.recap import RecapItem
from frameflow.domain.types import new_id
from frameflow.errors import ValidationFailed
from frameflow.media.sources.local import parse_local_path
from frameflow.media.sources.services import SourceServices, adapter_for

if TYPE_CHECKING:
    from frameflow.db.connection import Transaction
    from frameflow.domain.project import Project


def import_local_video(
    project: Project, recap_id: str, path: str, tx: Transaction, tools: Any = None
) -> RecapItem:
    source = parse_local_path(path).local_path
    assert source is not None  # the local parser always binds a validated absolute file
    root = Path(project.root_path).resolve(strict=True)
    payload: dict[str, Any] = {"rights_acknowledged": True}
    if source.is_relative_to(root):
        payload["path"] = source.relative_to(root).as_posix()
    else:
        # Snapshot external selections while the request still owns the source.
        # Workers must never reopen a user path after it has been queued.
        item_id = new_id()
        rel = Path("recap") / recap_id / "imports" / f"{item_id}{source.suffix.lower()}"
        destination = (root / rel).resolve()
        if not destination.is_relative_to(root):
            raise ValueError("Invalid import destination")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{destination.name}.{new_id()}.tmp")
        digest = hashlib.sha256()
        try:
            with source.open("rb") as inp, temporary.open("xb") as out:
                while block := inp.read(8 * 1024 * 1024):
                    out.write(block)
                    digest.update(block)
                out.flush()
                os.fsync(out.fileno())
            temporary.replace(destination)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        tx.on_rollback(lambda: destination.unlink(missing_ok=True))
        payload.update(path=rel.as_posix(), sha256=digest.hexdigest(), size_bytes=destination.stat().st_size)
        return _queue(project, recap_id, tx, payload, "local", item_id=item_id)
    return _queue(project, recap_id, tx, payload, "local")


def _queue(
    project: Project, recap_id: str, tx: Transaction, payload: dict[str, Any], kind: str, *, item_id: str | None = None
) -> RecapItem:
    row = tx.conn.execute(
        "SELECT settings_json FROM recap_projects WHERE project_id=? AND id=?",
        (project.id, recap_id),
    ).fetchone()
    if not row or not json.loads(row[0]).get("rights_acknowledged"):
        raise ValidationFailed("Rights acknowledgement is required")
    ordinal = tx.conn.execute(
        "SELECT COALESCE(MAX(ordinal),-1)+1 FROM recap_items WHERE recap_project_id=?", (recap_id,)
    ).fetchone()[0]
    item = insert_recap_item(
        tx,
        project.id,
        RecapItem(
            id=item_id or new_id(),
            recap_project_id=recap_id,
            ordinal=ordinal,
            source_kind=kind,
            source_url=payload.get("source_ref"),
        ),
    )
    # Immutable input per item, verified by the job hash. Credentials stay in CredentialStore.
    tx.conn.execute(
        "UPDATE recap_projects SET settings_json=json_set(settings_json,?,json(?)) WHERE id=?",
        (f"$.import_inputs.{item.id}", json.dumps(payload), recap_id),
    )
    from frameflow.services.recap.jobs import enqueue_recap_stage

    enqueue_recap_stage(tx, project.id, recap_id, item.id, "import", sha256_json(payload))
    return item


def import_video_url(
    project: Project, recap_id: str, url: str, services: SourceServices, tx: Transaction
) -> RecapItem:
    from frameflow.media.sources.base import SourceInput, parse_source_input

    ref = parse_source_input(
        SourceInput(kind="url", value=url), disabled=services.disabled_platforms
    )
    adapter = adapter_for(ref.platform, services)
    payload = {
        "source_ref": ref.source_ref,
        "platform": ref.platform.value,
        "platform_source_id": ref.platform_source_id,
        "adapter": adapter.config_id,
        "credential_platform": ref.platform.value,
        "rights_acknowledged": True,
    }
    return _queue(project, recap_id, tx, payload, "url")
