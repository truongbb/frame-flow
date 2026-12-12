from dataclasses import dataclass
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.domain.hashing import sha256_file
from frameflow.domain.project import Project
from frameflow.errors import ArtifactMissing, PathOutsideProject
from frameflow.security.paths import resolve_existing_project_file


@dataclass(frozen=True)
class ReconcileReport:
    checked: int
    stale_ids: list[str]


def reconcile_project_artifacts(
    db: Database, project: Project, *, verify_hashes: bool = False
) -> ReconcileReport:
    with db.read() as conn:
        artifacts = [a for a in list_artifacts(conn, project.id) if a.status == "ready"]
    candidates = []
    for a in artifacts:
        try:
            path = resolve_existing_project_file(Path(project.root_path), a.path)
            if path.stat().st_size != a.size_bytes or (
                verify_hashes and sha256_file(path) != a.sha256
            ):
                candidates.append(a)
        except (ArtifactMissing, PathOutsideProject):
            candidates.append(a)
    stale = []
    with db.transaction() as tx:
        for a in candidates:
            c = tx.conn.execute(
                "UPDATE artifacts SET status='stale' WHERE id=? AND status='ready' AND sha256=? AND path=? AND size_bytes=?",
                (a.id, a.sha256, a.path, a.size_bytes),
            )
            if c.rowcount:
                stale.append(a.id)
    return ReconcileReport(checked=len(artifacts), stale_ids=stale)
