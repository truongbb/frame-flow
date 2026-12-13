"""Verified project-folder relocation with an optimistic final commit."""

from dataclasses import dataclass
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.projects import get_project, update_project_root
from frameflow.domain.enums import ArtifactStatus, JobState
from frameflow.domain.hashing import sha256_file
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    DependenciesStale,
    DuplicateProjectRoot,
    NotFound,
    PathOutsideProject,
    ProjectBusy,
    ProjectRootInvalid,
)
from frameflow.security.paths import resolve_existing_project_file


@dataclass(frozen=True)
class RelocationReport:
    checked: int
    missing_ids: list[str]
    mismatched_ids: list[str]
    updated: bool


def _validate_root(new_root: Path, app_data_dir: Path) -> Path:
    try:
        if not new_root.is_absolute() or not new_root.exists() or not new_root.is_dir():
            raise ValueError("folder")
        resolved = new_root.resolve(strict=True)
        if resolved.is_relative_to(app_data_dir.resolve(strict=True)):
            raise ValueError("app data")
        probe = resolved / (".frameflow-relocate-probe-" + new_id())
        with probe.open("xb"):
            pass
        probe.unlink()
        return resolved
    except (OSError, ValueError, RuntimeError) as exc:
        raise ProjectRootInvalid("Choose an existing writable folder outside app data") from exc


def relocate_project(
    db: Database, *, project_id: str, new_root: Path, app_data_dir: Path, verify_hashes: bool = True
) -> RelocationReport:
    root = _validate_root(new_root, app_data_dir)
    with db.read() as conn:
        project = get_project(conn, project_id)
        if project is None:
            raise NotFound("Project not found")
        duplicate = conn.execute(
            "SELECT id FROM projects WHERE root_path=? AND id<>?", (str(root), project_id)
        ).fetchone()
        if duplicate:
            raise DuplicateProjectRoot("Project folder already registered")
        old_root = project.root_path
        artifacts = [
            a for a in list_artifacts(conn, project_id) if a.status == ArtifactStatus.ready
        ]
        artifact_signatures = {(a.id, a.path, a.sha256, a.size_bytes) for a in artifacts}
        jobs = list_jobs(conn)
        if any(
            j.project_id == project_id and j.state in {JobState.queued, JobState.running}
            for j in jobs
        ):
            raise ProjectBusy("Project has queued or running jobs")
    missing: list[str] = []
    mismatched: list[str] = []
    for artifact in artifacts:
        try:
            path = resolve_existing_project_file(root, artifact.path)
            if verify_hashes and sha256_file(path) != artifact.sha256:
                mismatched.append(artifact.id)
        except PathOutsideProject:
            mismatched.append(artifact.id)
        except (ArtifactMissing, OSError):
            missing.append(artifact.id)
    with db.transaction() as tx:
        current = get_project(tx.conn, project_id)
        if current is None:
            raise NotFound("Project not found")
        if current.root_path != old_root:
            raise DependenciesStale("Project folder changed during relocation")
        live_artifacts = [
            a for a in list_artifacts(tx.conn, project_id) if a.status == ArtifactStatus.ready
        ]
        if {(a.id, a.path, a.sha256, a.size_bytes) for a in live_artifacts} != artifact_signatures:
            raise DependenciesStale("Project artifacts changed during relocation")
        if any(
            j.project_id == project_id and j.state in {JobState.queued, JobState.running}
            for j in list_jobs(tx.conn)
        ):
            raise ProjectBusy("Project has queued or running jobs")
        if missing or mismatched:
            return RelocationReport(len(artifacts), missing, mismatched, False)
        update_project_root(tx, project_id, str(root))
    return RelocationReport(len(artifacts), [], [], True)
