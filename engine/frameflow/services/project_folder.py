"""Project folders that can go missing, be found again, or be moved.

A project's state lives in the database with paths relative to its folder, so a folder that
was moved only needs its new location recorded: every video then resumes where it stopped.
While a folder is missing (or being moved) its jobs, recap jobs and AI runs simply wait.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from frameflow.db.connection import Database, Transaction
from frameflow.db.reconcile import reconcile_project_artifacts
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.db.repositories.projects import get_project, list_projects, update_project_root
from frameflow.domain.hashing import sha256_file
from frameflow.domain.project import Project
from frameflow.domain.types import new_id
from frameflow.errors import (
    DependenciesStale,
    DuplicateProjectRoot,
    NotFound,
    ProjectBusy,
    ProjectFolderMissing,
    ProjectRootInvalid,
)

log = logging.getLogger(__name__)

MARKER = ".frameflow-project.json"

_moving: set[str] = set()
_moving_lock = threading.Lock()
_repairing_thumbnails: set[str] = set()
_folder_activity = threading.Condition(_moving_lock)


class ProjectFolderUnavailable(Exception):
    """Background work can try again when the folder is available."""


@contextmanager
def thumbnail_repair_access(project_id: str) -> Iterator[None]:
    """A move can start, but must wait for the thumbnail repair to close its files."""
    with _folder_activity:
        if project_id in _moving or project_id in _repairing_thumbnails:
            raise ProjectFolderUnavailable(project_id)
        _repairing_thumbnails.add(project_id)
    try:
        yield
    finally:
        with _folder_activity:
            _repairing_thumbnails.remove(project_id)
            _folder_activity.notify_all()


def root_available(project: Project) -> bool:
    try:
        return Path(project.root_path).is_dir()
    except OSError:
        return False


def is_moving(project_id: str) -> bool:
    with _moving_lock:
        return project_id in _moving


def unavailable_project_ids(conn: sqlite3.Connection) -> set[str]:
    """Projects whose work must wait: the folder is missing, or it is being moved."""
    with _moving_lock:
        moving = set(_moving)
    return moving | {p.id for p in list_projects(conn) if not root_available(p)}


def require_available(project: Project) -> None:
    if is_moving(project.id):
        raise ProjectBusy("This project is being moved. Wait until the move finishes")
    if not root_available(project):
        raise ProjectFolderMissing(
            "The project folder was not found. Open it from its new location or delete the project"
        )


def write_marker(project: Project, root: Path | None = None) -> None:
    """Best effort: the marker lets "Open project" recognise the folder after a move."""
    target = (root or Path(project.root_path)) / MARKER
    try:
        current = json.loads(target.read_text("utf-8")) if target.is_file() else None
        if isinstance(current, dict) and current.get("project_id") == project.id:
            return
        tmp = target.with_name(f"{MARKER}.{new_id()}.tmp")
        tmp.write_text(json.dumps({"project_id": project.id, "name": project.name}), "utf-8")
        os.replace(tmp, target)
    except (OSError, ValueError):
        log.warning("Could not write the project folder marker")


def _read_marker(root: Path) -> str | None:
    try:
        data = json.loads((root / MARKER).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("project_id") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _validate_folder(path: Path, app_data_dir: Path) -> Path:
    try:
        if not path.is_absolute():
            raise ValueError("absolute")
        root = path.resolve(strict=True)
        if not root.is_dir() or root.is_relative_to(app_data_dir.resolve()):
            raise ValueError("folder")
        probe = root / (".frameflow-write-probe-" + new_id())
        try:
            with probe.open("xb"):
                pass
        finally:
            probe.unlink(missing_ok=True)
        return root
    except (OSError, ValueError, RuntimeError) as exc:
        raise ProjectRootInvalid(
            "Choose an existing writable folder outside app data",
            field_errors={"body.root_path": ["Invalid project folder"]},
        ) from exc


HASH_BUDGET_BYTES = 512 * 1024**2
PROJECT_SUBFOLDERS = ("sources", "work", "outputs")


def _matching_files(conn: sqlite3.Connection, project_id: str, root: Path) -> tuple[int, int]:
    """(recorded files found in ``root``, recorded files); (0, n) when any checked content differs.

    Files match by recorded size; the smallest of them are also checked by hash, within a byte
    budget, so a folder of look-alike files of the same size is not taken for the project.
    """
    # Every recorded file is identity evidence, stale ones included.
    artifacts = list_artifacts(conn, project_id)
    present = []
    for a in artifacts:
        try:
            path = root.joinpath(*a.path.split("/"))
            if not path.is_symlink() and path.is_file() and path.stat().st_size == a.size_bytes:
                present.append((a, path))
        except (OSError, ValueError):
            continue
    budget = HASH_BUDGET_BYTES
    for index, (a, path) in enumerate(sorted(present, key=lambda item: item[0].size_bytes)):
        # The smallest file is always hashed, so a size match alone never decides.
        if index and a.size_bytes > budget:
            break
        budget -= a.size_bytes
        try:
            if sha256_file(path) != a.sha256:
                return 0, len(artifacts)
        except OSError:
            return 0, len(artifacts)
    return len(present), len(artifacts)


def _looks_like_project(root: Path) -> bool:
    return all((root / name).is_dir() for name in PROJECT_SUBFOLDERS)


def _belongs(conn: sqlite3.Connection, project: Project, root: Path) -> bool:
    """Positive evidence that ``root`` holds this project's files, marker or not."""
    found, total = _matching_files(conn, project.id, root)
    if total:
        return found > 0
    # Nothing recorded to compare: accept only a folder laid out like a FrameFlow project.
    return _looks_like_project(root)


def _identify(conn: sqlite3.Connection, root: Path) -> Project:
    marked = _read_marker(root)
    if marked:
        project = get_project(conn, marked)
        if project is not None and _belongs(conn, project, root):
            return project
    # Folders moved before the marker existed: pick the missing project whose files are there.
    scored = []
    for project in list_projects(conn):
        if root_available(project):
            continue
        found, total = _matching_files(conn, project.id, root)
        if found:
            scored.append((found / total, found, project))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    if scored and (len(scored) == 1 or scored[0][:2] != scored[1][:2]):
        return scored[0][2]
    raise ProjectRootInvalid(
        "This folder is not a FrameFlow project that the app knows",
        field_errors={"body.root_path": ["Not a known project folder"]},
    )


def _repoint(tx: Transaction, project: Project, root: Path) -> Project:
    old_root = project.root_path
    updated = update_project_root(tx, project.id, str(root))
    # Committed file clean-ups name the folder by absolute path.
    tx.conn.execute(
        "UPDATE pending_file_deletions SET root_path=? WHERE root_path=?", (str(root), old_root)
    )
    return updated


def open_project_folder(
    db: Database, *, root_path: Path, app_data_dir: Path, project_id: str | None = None
) -> Project:
    """Reconnect a registered project to the folder it now lives in."""
    root = _validate_folder(root_path, app_data_dir)
    with db.read() as conn:
        if project_id is None:
            project = _identify(conn, root)
        else:
            found_project = get_project(conn, project_id)
            if found_project is None:
                raise NotFound("Project not found")
            project = found_project
            marked = _read_marker(root)
            if marked and marked != project.id:
                raise ProjectRootInvalid(
                    "This folder belongs to another project",
                    field_errors={"body.root_path": ["Folder belongs to another project"]},
                )
            if not _belongs(conn, project, root):
                raise ProjectRootInvalid(
                    "This project's files are not in that folder",
                    field_errors={"body.root_path": ["Project files not found"]},
                )
    if is_moving(project.id):
        raise ProjectBusy("This project is being moved. Wait until the move finishes")
    if Path(project.root_path) == root:
        write_marker(project, root)
        return project
    if root_available(project):
        raise DuplicateProjectRoot(
            f"This project is still open from {project.root_path}. Move it instead of opening a copy"
        )
    with db.transaction() as tx:
        current = get_project(tx.conn, project.id)
        if current is None:
            raise NotFound("Project not found")
        if current.root_path != project.root_path:
            raise DependenciesStale("The project folder changed while opening it")
        if tx.conn.execute(
            "SELECT 1 FROM jobs WHERE project_id=? AND state='running'", (project.id,)
        ).fetchone():
            raise ProjectBusy("A job of this project is still stopping. Try again in a moment")
        updated = _repoint(tx, current, root)
    write_marker(updated, root)
    # Files that did not come along are marked stale, so only their steps are redone.
    reconcile_project_artifacts(db, updated)
    return updated


def _tree_size(root: Path) -> int:
    total = 0
    for directory, _dirs, names in os.walk(root, followlinks=False):
        for name in names:
            try:
                total += (Path(directory) / name).lstat().st_size
            except OSError:
                continue
    return total


def _same_device(a: Path, b: Path) -> bool:
    return a.stat().st_dev == b.stat().st_dev


@dataclass(frozen=True)
class MoveResult:
    project: Project
    old_folder_left: Path | None


def move_project_folder(
    db: Database, *, project_id: str, destination: Path, app_data_dir: Path
) -> MoveResult:
    """Move the project folder into ``destination`` and record its new place."""
    dest = _validate_folder(destination, app_data_dir)
    with _moving_lock:
        if project_id in _moving:
            raise ProjectBusy("This project is already being moved")
        _moving.add(project_id)
    try:
        with db.read() as conn:
            project = get_project(conn, project_id)
            if project is None:
                raise NotFound("Project not found")
            if not root_available(project):
                raise ProjectFolderMissing(
                    "The project folder was not found. Open it from its new location first"
                )
            busy = conn.execute(
                "SELECT 1 FROM jobs WHERE project_id=? AND state IN ('queued','running') "
                "UNION ALL SELECT 1 FROM recap_jobs WHERE project_id=? "
                "AND status IN ('queued','running') "
                "UNION ALL SELECT 1 FROM ai_runs WHERE project_id=? AND state='running' LIMIT 1",
                (project_id, project_id, project_id),
            ).fetchone()
        if busy:
            raise ProjectBusy(
                "Wait for this project's queued and running work to finish, or stop it, before moving"
            )
        source = Path(project.root_path).resolve(strict=True)
        with db.read() as conn:
            others = [p for p in list_projects(conn) if p.id != project_id]
        if any(Path(p.root_path).resolve().is_relative_to(source) for p in others):
            raise ProjectRootInvalid(
                "Another project is inside this project folder. Move that project out first"
            )
        target = dest / source.name
        if dest == source or dest.is_relative_to(source):
            raise ProjectRootInvalid("Choose a folder outside the project folder")
        if target.exists() or target.is_symlink():
            raise ProjectRootInvalid(f"A folder named {source.name} already exists there")
        with db.read() as conn:
            if conn.execute("SELECT 1 FROM projects WHERE root_path=?", (str(target),)).fetchone():
                raise DuplicateProjectRoot("Project folder already registered")
        same_disk = _same_device(source, dest)
        with _folder_activity:
            if not _folder_activity.wait_for(lambda: project_id not in _repairing_thumbnails, timeout=5):
                raise ProjectBusy("Thumbnail repair is closing this project's files. Try the move again")
        if not same_disk:
            # Pending clean-ups identify files by device and inode, which a copy changes:
            # finish them first, or they could never complete in the new folder.
            from frameflow.services.deletion import retry_pending_deletions_under

            if not retry_pending_deletions_under(db, source):
                raise ProjectBusy(
                    "Some deleted files of this project could not be removed yet. "
                    "Close apps using them, then try the move again"
                )
        if same_disk:
            os.rename(source, target)
        else:
            needed = _tree_size(source)
            if shutil.disk_usage(dest).free < needed + 256 * 1024**2:
                raise ProjectRootInvalid("Not enough free space in the destination folder")
            staging = dest / f".{source.name}.frameflow-moving-{new_id()}"
            try:
                shutil.copytree(source, staging, symlinks=True)
                os.rename(staging, target)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
        try:
            with db.transaction() as tx:
                current = get_project(tx.conn, project_id)
                if current is None or current.root_path != project.root_path:
                    raise DependenciesStale("The project changed while it was being moved")
                updated = _repoint(tx, current, target)
        except BaseException:
            # Put the folder back so the recorded location stays true.
            if same_disk:
                os.rename(target, source)
            else:
                shutil.rmtree(target, ignore_errors=True)
            raise
        leftover: Path | None = None
        if not same_disk:
            shutil.rmtree(source, ignore_errors=True)
            if source.exists() or source.is_symlink():
                # The copy is complete and recorded; the old folder is now only a leftover.
                log.warning("The old project folder could not be fully removed after the move")
                leftover = source
        write_marker(updated, target)
        return MoveResult(updated, leftover)
    finally:
        with _moving_lock:
            _moving.discard(project_id)
