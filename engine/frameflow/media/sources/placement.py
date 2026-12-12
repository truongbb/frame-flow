"""Move a finished file into the project tree without ever overwriting a registered artifact."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from frameflow.db.repositories.artifacts import get_artifact_by_path
from frameflow.domain.project import Project
from frameflow.errors import ErrorCode, FrameFlowError
from frameflow.security.paths import normalize_rel_path, resolve_project_path


def place_project_file(conn: sqlite3.Connection, project: Project, src: Path, rel: str) -> Path:
    rel = normalize_rel_path(rel)
    dest = resolve_project_path(Path(project.root_path), rel)
    if dest.exists() or dest.is_symlink():
        if get_artifact_by_path(conn, project.id, rel) is not None:
            raise FrameFlowError(
                ErrorCode.INTERNAL_ERROR,
                "Refusing to overwrite a registered artifact",
                status_code=500,
            )
        # Left behind by a crashed or fenced attempt of this same generation.
        dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Re-check containment after creating parents (a parent could be a symlink).
    dest = resolve_project_path(Path(project.root_path), rel)
    os.replace(src, dest)
    return dest
