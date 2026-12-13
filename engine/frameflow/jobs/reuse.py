"""Find a registered, still-valid artifact to reuse instead of recomputing it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus
from frameflow.errors import FrameFlowError
from frameflow.security.paths import resolve_existing_project_file


def artifact_file_ok(project_root: Path, artifact: Artifact) -> bool:
    """The artifact's file exists inside the project with the recorded size."""
    try:
        path = resolve_existing_project_file(project_root, artifact.path)
        return path.stat().st_size == artifact.size_bytes
    except (FrameFlowError, OSError):
        return False


def find_reusable_artifact(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    kind: ArtifactKind,
    path: str | None = None,
    producer_config_hash: str | None = None,
    project_root: Path,
) -> Artifact | None:
    """Newest ready artifact matching the filters whose file is present with the same size."""
    candidates = [
        a
        for a in list_artifacts(conn, project_id, kind=kind)
        if a.status == ArtifactStatus.ready
        and (path is None or a.path == path)
        and (producer_config_hash is None or a.producer_config_hash == producer_config_hash)
    ]
    for a in sorted(candidates, key=lambda a: (a.created_at, a.id), reverse=True):
        if artifact_file_ok(project_root, a):
            return a
    return None
