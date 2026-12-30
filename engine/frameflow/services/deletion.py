"""Delete records atomically, then remove files through a durable cleanup journal."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.projects import get_project
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, PathOutsideProject, ProjectBusy, ProjectRootInvalid
from frameflow.security.paths import normalize_rel_path

log = logging.getLogger(__name__)
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
# AI extraction evidence uses a separate hidden tree; the rest of `.frameflow`
# remains outside the folders this cleanup owns.
OWNED_DIRS = {"sources", "work", "assets", "snapshots", "previews", "outputs", "ai", ".frameflow/ai"}
# Remaining rows in these tables can reference shared artifacts, including JSON
# references without SQL foreign keys. Never remove files still used by them.
REFERENCE_TABLES = (
    "source_videos",
    "batches",
    "jobs",
    "job_attempts",
    "provider_requests",
    "extractions",
    "voice_artifacts",
    "source_voice_tracks",
    "render_specs",
    "render_snapshots",
    "localization_runs",
    "localization_promotions",
    "translation_cache",
)


@dataclass(frozen=True)
class DeletionResult:
    deleted: bool
    deleted_files: int
    cleanup_pending: bool


def _ids(conn: sqlite3.Connection, table: str, column: str, values: list[str]) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            f"SELECT id FROM {table} WHERE {column} IN (SELECT value FROM json_each(?))",
            (json.dumps(values),),
        )
    ]


def _references(rows: list[sqlite3.Row]) -> set[str]:
    return {
        match
        for row in rows
        for value in row
        if isinstance(value, str)
        for match in UUID.findall(value)
    }


def _files(root: Path, rel: str, *, recap: bool = False) -> list[Path]:
    """Only inspect owned paths; never follow a symlinked parent/directory."""
    rel = normalize_rel_path(rel)
    owned = (
        rel.startswith("recap/")
        if recap
        else any(rel == directory or rel.startswith(directory + "/") for directory in OWNED_DIRS)
    )
    if not owned:
        raise PathOutsideProject("Refusing to remove a file outside FrameFlow's folders")
    path = root.joinpath(*rel.split("/"))
    if any(p.is_symlink() for p in path.parents if p != root and p.is_relative_to(root)):
        raise PathOutsideProject("Refusing to remove files through a symlink")
    if path.is_symlink() or path.is_file():
        return [path]
    found: list[Path] = []
    if path.is_dir():
        if recap:
            raise PathOutsideProject("A recap manifest entry must point to a file")
        for directory, dirs, names in os.walk(path, followlinks=False):
            links = [d for d in dirs if (Path(directory) / d).is_symlink()]
            dirs[:] = [d for d in dirs if d not in links]
            found.extend(Path(directory) / name for name in names)
            # Do not follow (or remove) unregistered directory links.
    return found


def _recap_files(
    conn: sqlite3.Connection, project_id: str, recap_id: str | None = None,
    item_id: str | None = None,
) -> set[str]:
    rows = conn.execute(
        """SELECT a.rel_path, a.recap_project_id, a.item_id FROM recap_artifacts a
        JOIN recap_projects p ON p.id=a.recap_project_id AND p.project_id=a.project_id
        WHERE a.project_id=? AND (? IS NULL OR a.recap_project_id=?)
        AND (? IS NULL OR a.item_id=?)""",
        (project_id, recap_id, recap_id, item_id, item_id),
    )
    paths = set()
    for row in rows:
        path = normalize_rel_path(row["rel_path"])
        namespace = f"recap/{row['recap_project_id']}/"
        if row["item_id"] is not None:
            namespace += f"items/{row['item_id']}/"
        if not path.startswith(namespace) or (
            row["item_id"] is None and path.startswith(namespace + "items/")
        ):
            raise PathOutsideProject("Refusing to remove an uncontained recap artifact")
        paths.add(path)
    project_rows = conn.execute(
        "SELECT id, settings_json FROM recap_projects WHERE project_id=? AND (? IS NULL OR id=?)",
        (project_id, recap_id, recap_id),
    )
    for row in project_rows:
        settings = json.loads(row["settings_json"])
        inputs = settings.get("import_inputs", {})
        selected = inputs.items() if item_id is None else ((item_id, inputs[item_id]),) if item_id in inputs else ()
        for imported_item_id, payload in selected:
            rel_value = payload.get("path") if isinstance(payload, dict) else None
            if not isinstance(rel_value, str):
                continue
            path = normalize_rel_path(rel_value)
            namespace = f"recap/{row['id']}/imports/"
            if not path.startswith(namespace) or path.count("/") != namespace.count("/"):
                raise PathOutsideProject("Refusing to remove an uncontained recap import")
            if not UUID.fullmatch(path.removeprefix(namespace).rsplit(".", 1)[0]):
                raise PathOutsideProject("Refusing to remove an uncontained recap import")
            paths.add(path)
    return paths


def _recap_delete_paths(
    conn: sqlite3.Connection, project_id: str, root: Path, paths: set[str]
) -> set[Path]:
    other_roots = [
        Path(row[0]).resolve()
        for row in conn.execute("SELECT root_path FROM projects WHERE id<>?", (project_id,))
    ]
    nested_roots = [other for other in other_roots if other.is_relative_to(root)]
    protected = {
        row[0] for row in conn.execute("SELECT path FROM artifacts WHERE project_id=?", (project_id,))
    }
    return {
        path
        for rel in paths - protected
        for path in _files(root, rel, recap=True)
        if not any(path.is_relative_to(other) for other in nested_roots)
    }


def _delete_recap_rows(conn: sqlite3.Connection, project_id: str, recap_id: str) -> None:
    """Delete a recap subtree after its manifest paths have been journaled."""
    owned = conn.execute(
        "SELECT 1 FROM recap_projects WHERE id=? AND project_id=?", (recap_id, project_id)
    ).fetchone()
    if owned is None:
        raise NotFound("Recap project not found")
    # Children are removed explicitly because the recap migration deliberately keeps
    # foreign keys strict and does not cascade into a shared project database.
    conn.execute("DELETE FROM recap_job_attempts WHERE job_id IN (SELECT id FROM recap_jobs WHERE recap_project_id=?)", (recap_id,))
    conn.execute("DELETE FROM recap_jobs WHERE recap_project_id=?", (recap_id,))
    conn.execute("DELETE FROM recap_renders WHERE recap_item_id IN (SELECT id FROM recap_items WHERE recap_project_id=?)", (recap_id,))
    conn.execute("DELETE FROM recap_narrations WHERE recap_item_id IN (SELECT id FROM recap_items WHERE recap_project_id=?)", (recap_id,))
    conn.execute("DELETE FROM recap_scripts WHERE recap_item_id IN (SELECT id FROM recap_items WHERE recap_project_id=?)", (recap_id,))
    conn.execute("DELETE FROM recap_understanding WHERE recap_item_id IN (SELECT id FROM recap_items WHERE recap_project_id=?)", (recap_id,))
    conn.execute("DELETE FROM recap_timelines WHERE recap_project_id=?", (recap_id,))
    conn.execute("DELETE FROM recap_items WHERE recap_project_id=?", (recap_id,))
    conn.execute("DELETE FROM recap_artifacts WHERE recap_project_id=?", (recap_id,))
    conn.execute("DELETE FROM recap_projects WHERE id=? AND project_id=?", (recap_id, project_id))


def delete_recap_project(
    db: Database,
    project_id: str,
    recap_id: str,
    *,
    current_job_id: Callable[[], str | None] = lambda: None,
) -> DeletionResult:
    """Delete a recap and journal only manifest-owned files under its project root."""
    cleanup_id = new_id()
    with db.transaction() as tx:
        conn = tx.conn
        project = get_project(conn, project_id)
        if project is None:
            raise NotFound("Project not found")
        if not Path(project.root_path).is_dir():
            raise ProjectRootInvalid("The project folder is unavailable. Reconnect it before deleting its files")
        if conn.execute("SELECT 1 FROM recap_projects WHERE id=? AND project_id=?", (recap_id, project_id)).fetchone() is None:
            raise NotFound("Recap project not found")
        active = [r[0] for r in conn.execute(
            "SELECT id FROM recap_jobs WHERE recap_project_id=? AND (status IN ('queued','running') OR EXISTS (SELECT 1 FROM recap_job_attempts a WHERE a.job_id=recap_jobs.id AND a.status='running'))", (recap_id,)
        )]
        if current_job_id() in active or active:
            raise ProjectBusy("Cancel running and queued recap jobs before deleting this recap project")
        paths = _recap_files(conn, project_id, recap_id)
        root = Path(project.root_path).resolve(strict=True)
        entries = []
        for path in sorted(_recap_delete_paths(conn, project_id, root, paths)):
            stat = path.lstat()
            entries.append({"path": path.relative_to(root).as_posix(), "identity": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]})
        if entries:
            conn.execute("INSERT INTO pending_file_deletions VALUES(?,?,?,?)", (cleanup_id, str(root), json.dumps(entries), tx.now_iso))
        _delete_recap_rows(conn, project_id, recap_id)
    removed, pending = _cleanup_pending(db, cleanup_id)
    return DeletionResult(True, removed, pending)


def delete_recap_item(
    db: Database,
    project_id: str,
    recap_id: str,
    item_id: str,
    *,
    current_job_id: Callable[[], str | None] = lambda: None,
) -> DeletionResult:
    """Delete one recap item and its manifest-owned files."""
    cleanup_id = new_id()
    with db.transaction() as tx:
        conn = tx.conn
        project = get_project(conn, project_id)
        if project is None:
            raise NotFound("Project not found")
        if not Path(project.root_path).is_dir():
            raise ProjectRootInvalid("The project folder is unavailable. Reconnect it before deleting its files")
        if conn.execute(
            "SELECT 1 FROM recap_items i JOIN recap_projects p ON p.id=i.recap_project_id "
            "WHERE i.id=? AND i.recap_project_id=? AND p.project_id=?", (item_id, recap_id, project_id)
        ).fetchone() is None:
            raise NotFound("Recap item not found")
        active = [r[0] for r in conn.execute(
            "SELECT id FROM recap_jobs WHERE recap_project_id=? AND (item_id=? OR item_id IS NULL) AND (status IN ('queued','running') OR EXISTS (SELECT 1 FROM recap_job_attempts a WHERE a.job_id=recap_jobs.id AND a.status='running'))",
            (recap_id, item_id),
        )]
        if active or current_job_id() in active:
            raise ProjectBusy("Cancel running and queued recap jobs before deleting this recap item")
        paths = _recap_files(conn, project_id, recap_id, item_id)
        root = Path(project.root_path).resolve(strict=True)
        entries = []
        for path in sorted(_recap_delete_paths(conn, project_id, root, paths)):
            stat = path.lstat()
            entries.append({"path": path.relative_to(root).as_posix(), "identity": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]})
        if entries:
            conn.execute("INSERT INTO pending_file_deletions VALUES(?,?,?,?)", (cleanup_id, str(root), json.dumps(entries), tx.now_iso))
        conn.execute("DELETE FROM recap_job_attempts WHERE job_id IN (SELECT id FROM recap_jobs WHERE recap_project_id=? AND item_id=?)", (recap_id, item_id))
        conn.execute("DELETE FROM recap_jobs WHERE recap_project_id=? AND item_id=?", (recap_id, item_id))
        for table in ("recap_renders", "recap_narrations", "recap_scripts", "recap_understanding"):
            conn.execute(f"DELETE FROM {table} WHERE recap_item_id=?", (item_id,))
        conn.execute("DELETE FROM recap_artifacts WHERE recap_project_id=? AND item_id=?", (recap_id, item_id))
        conn.execute("DELETE FROM recap_items WHERE id=? AND recap_project_id=?", (item_id, recap_id))
        conn.execute(
            "UPDATE recap_projects SET settings_json=json_remove(settings_json,?,?), "
            "revision=revision+1,updated_at=? WHERE id=?",
            (f"$.import_inputs.{item_id}", f"$.mix.{item_id}", tx.now_iso, recap_id),
        )
        conn.execute(
            "UPDATE recap_timelines SET status='stale' WHERE recap_project_id=? "
            "AND ? IN (SELECT value FROM json_each(item_order_json))",
            (recap_id, item_id),
        )
    removed, pending = _cleanup_pending(db, cleanup_id)
    return DeletionResult(True, removed, pending)


def delete_workspace(
    db: Database,
    project_id: str,
    *,
    batch_id: str | None = None,
    source_id: str | None = None,
    current_job_id: Callable[[], str | None] = lambda: None,
) -> DeletionResult:
    cleanup_id = new_id()
    root: Path | None = None
    scope = "video" if source_id else "batch" if batch_id else "project"
    started = time.monotonic()
    log.info("Delete %s: waiting for the database", scope)
    with db.transaction() as tx:
        log.info("Delete %s: started after %.1f s", scope, time.monotonic() - started)
        conn = tx.conn
        project = get_project(conn, project_id)
        if project is None:
            raise NotFound("Project not found")
        # A whole project whose folder is gone can still be removed: only its records go.
        offline = not Path(project.root_path).is_dir()
        if (batch_id or source_id) and offline:
            raise ProjectRootInvalid(
                "The project folder is unavailable. Reconnect it before deleting its files"
            )
        # Queued work of a missing project never starts (it waits for the folder), and its
        # cancel routes need the folder, so it goes with the project instead of blocking it.
        busy_states = "('running')" if offline else "('queued','running')"
        source_rows = list(
            conn.execute(
                "SELECT * FROM source_videos WHERE project_id=?"
                + (" AND batch_id=?" if batch_id else "")
                + (" AND id=?" if source_id else ""),
                tuple(x for x in (project_id, batch_id, source_id) if x is not None),
            )
        )
        if source_id and not source_rows:
            raise NotFound("Source not found")
        if (
            batch_id
            and not conn.execute(
                "SELECT 1 FROM batches WHERE id=? AND project_id=?", (batch_id, project_id)
            ).fetchone()
        ):
            raise NotFound("Batch not found")
        sources = [r["id"] for r in source_rows]
        jobs = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM jobs WHERE project_id=?"
                + (" AND source_video_id IN (SELECT value FROM json_each(?))" if batch_id or source_id else ""),
                (project_id, json.dumps(sources)) if batch_id or source_id else (project_id,),
            )
        ]
        # Recap jobs use a separate queue and therefore need an independent busy check.
        recap_ids = [r[0] for r in conn.execute(
            "SELECT id FROM recap_projects WHERE project_id=?", (project_id,)
        )] if not batch_id and not source_id else []
        recap_job_ids = [r[0] for r in conn.execute(
            "SELECT id FROM recap_jobs WHERE recap_project_id IN (SELECT value FROM json_each(?)) "
            "AND (status IN " + busy_states + " OR EXISTS (SELECT 1 FROM recap_job_attempts a "
            "WHERE a.job_id=recap_jobs.id AND a.status='running'))",
            (json.dumps(recap_ids),),
        )] if recap_ids else []
        if recap_job_ids or current_job_id() in recap_job_ids:
            raise ProjectBusy("Cancel running and queued recap jobs before deleting this project")
        # A running AI run is still writing through its coordinator; its rows must not vanish.
        if conn.execute(
            "SELECT 1 FROM ai_runs WHERE project_id=? AND state='running'"
            + (" AND source_id IN (SELECT value FROM json_each(?))" if batch_id or source_id else ""),
            (project_id, json.dumps(sources)) if batch_id or source_id else (project_id,),
        ).fetchone():
            raise ProjectBusy("Stop the running AI run before deleting this project, batch or video")
        recap_files = _recap_files(conn, project_id) if not batch_id and not source_id else set()
        job_json = json.dumps(jobs)
        if (
            current_job_id() in jobs
            or conn.execute(
                "SELECT 1 FROM jobs WHERE id IN (SELECT value FROM json_each(?)) "
                "AND state IN " + busy_states,
                (job_json,),
            ).fetchone()
        ):
            raise ProjectBusy(
                "Cancel running and queued jobs before deleting this batch or project"
            )
        attempts = _ids(conn, "job_attempts", "job_id", jobs)
        segments = _ids(conn, "segments", "source_video_id", sources)
        snapshots = _ids(conn, "render_snapshots", "source_video_id", sources)
        all_artifacts = list(
            conn.execute("SELECT * FROM artifacts WHERE project_id=?", (project_id,))
        )
        owned_refs = _references(source_rows)
        for table in ("render_specs", "render_snapshots", "source_voice_tracks", "extractions"):
            owned_refs |= _references(
                list(
                    conn.execute(
                        f"SELECT * FROM {table} WHERE source_video_id IN (SELECT value FROM json_each(?))",
                        (json.dumps(sources),),
                    )
                )
            )
        for table, column, values in (
            ("voice_artifacts", "segment_id", segments),
            ("jobs", "id", jobs),
            ("job_attempts", "id", attempts),
            ("provider_requests", "job_attempt_id", attempts),
        ):
            owned_refs |= _references(
                list(
                    conn.execute(
                        f"SELECT * FROM {table} WHERE {column} IN (SELECT value FROM json_each(?))",
                        (json.dumps(values),),
                    )
                )
            )
        if batch_id:
            owned_refs |= _references(
                list(conn.execute("SELECT * FROM batches WHERE id=?", (batch_id,)))
            )
        candidates = {
            a["id"]
            for a in all_artifacts
            if not batch_id or a["source_video_id"] in sources or a["id"] in owned_refs
        }

        def remove(table: str, column: str, values: list[str]) -> None:
            conn.execute(
                f"DELETE FROM {table} WHERE {column} IN (SELECT value FROM json_each(?))",
                (json.dumps(values),),
            )

        remove("translation_cache", "segment_id", segments)
        remove("provider_requests", "segment_id", segments)
        remove("provider_requests", "job_attempt_id", attempts)
        remove("voice_artifacts", "segment_id", segments)
        for table in (
            "segments",
            "extractions",
            "extraction_configs",
            "render_specs",
            "render_snapshots",
            "source_voice_tracks",
        ):
            remove(table, "source_video_id", sources)
        for table in ("localization_promotions", "localization_runs"):
            remove(table, "job_id", jobs)
        for column in ("failed_job_id", "replacement_job_id"):
            remove("job_resumptions", column, jobs)
        conn.execute(
            "UPDATE model_activations SET activated_by_attempt_id=NULL WHERE "
            "activated_by_attempt_id IN (SELECT value FROM json_each(?))",
            (json.dumps(attempts),),
        )
        remove("job_attempts", "job_id", jobs)
        remove("jobs", "id", jobs)
        conn.execute(
            "UPDATE source_videos SET duplicate_of_source_id=NULL WHERE "
            "duplicate_of_source_id IN (SELECT value FROM json_each(?))",
            (json.dumps(sources),),
        )
        conn.execute(
            "UPDATE artifacts SET source_video_id=NULL WHERE "
            "source_video_id IN (SELECT value FROM json_each(?))",
            (json.dumps(sources),),
        )
        remove("source_videos", "id", sources)
        if batch_id:
            remove("batches", "id", [batch_id])
        elif not source_id:
            remove("batches", "project_id", [project_id])
        scan_started = time.monotonic()
        referenced = set().union(
            *(
                _references(list(conn.execute(f"SELECT * FROM {table}")))
                for table in REFERENCE_TABLES
            )
        )
        log.info("Delete %s: reference scan took %.1f s", scope, time.monotonic() - scan_started)
        deleting = candidates - referenced
        protected = {a["path"] for a in all_artifacts if a["id"] not in deleting}
        for row in conn.execute(
            "SELECT source_path,proxy_path,thumbnail_path FROM source_videos WHERE project_id=?",
            (project_id,),
        ):
            protected.update(path for path in row if path)
        # Distinct artifact records may share a path.
        planned = {a["path"] for a in all_artifacts if a["id"] in deleting} - protected
        for row in source_rows:
            planned.update(
                row[k] for k in ("source_path", "proxy_path", "thumbnail_path") if row[k]
            )
            planned.add(f"sources/{row['id']}")
        planned.update(f"work/{jid}" for jid in jobs)
        planned.update(f"snapshots/{sid}.json" for sid in snapshots)
        root = Path(project.root_path)
        if root.exists():
            root = root.resolve(strict=True)
            nested_roots = [
                Path(r[0]).resolve()
                for r in conn.execute("SELECT root_path FROM projects WHERE id<>?", (project_id,))
            ]
            paths = {
                p
                for rel in planned
                for p in _files(root, rel)
                if p.relative_to(root).as_posix() not in protected
                and not any(p.is_relative_to(other) for other in nested_roots)
            }
            paths.update(
                p
                for rel in recap_files
                for p in _files(root, rel, recap=True)
                if not any(p.is_relative_to(other) for other in nested_roots)
            )
            log.info("Delete %s: %d files planned", scope, len(paths))
            if paths:
                entries = []
                for path in sorted(paths):
                    stat = path.lstat()
                    entries.append(
                        {
                            "path": path.relative_to(root).as_posix(),
                            "identity": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns],
                        }
                    )
                conn.execute(
                    "INSERT INTO pending_file_deletions VALUES(?,?,?,?)",
                    (cleanup_id, str(root), json.dumps(entries), tx.now_iso),
                )
        remove("artifacts", "id", list(deleting))
        if not batch_id and not source_id:
            for rid in recap_ids:
                _delete_recap_rows(conn, project_id, rid)
        if not batch_id and not source_id:
            # A cross-project reference cannot justify dangling project FKs.
            if referenced & candidates:
                raise ProjectBusy("Another project still references files in this project")
            remove("projects", "id", [project_id])
    log.info("Delete %s: records removed after %.1f s", scope, time.monotonic() - started)
    removed, pending = _cleanup_pending(db, cleanup_id)
    log.info(
        "Delete %s: finished in %.1f s, %d files removed%s",
        scope, time.monotonic() - started, removed, ", some left for later" if pending else "",
    )
    return DeletionResult(True, removed, pending)


def _cleanup_pending(db: Database, cleanup_id: str) -> tuple[int, bool]:
    removed = 0
    with db.transaction() as tx:
        row = tx.conn.execute(
            "SELECT * FROM pending_file_deletions WHERE id=?", (cleanup_id,)
        ).fetchone()
        if row is None:
            return 0, False
        root = Path(row["root_path"])
        remaining = []
        for entry in json.loads(row["files_json"]):
            try:
                if root.is_symlink() or root.resolve() != root:
                    raise PathOutsideProject("The project folder has changed")
                paths = _files(root, entry["path"], recap=entry["path"].startswith("recap/"))
                path = root / entry["path"]
                if path not in paths:
                    if path.exists():
                        raise PathOutsideProject("A planned file is now a directory")
                    continue
                stat = path.lstat()
                if [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns] != entry["identity"]:
                    raise PathOutsideProject("A planned file has changed; keeping its replacement")
                path.unlink()
                removed += 1
                for parent in path.parents:
                    if parent == root:
                        break
                    try:
                        parent.rmdir()
                    except OSError:
                        break
            except (OSError, PathOutsideProject):
                remaining.append(entry)
                log.warning("Could not remove a planned workspace file: %s", entry["path"])
        if remaining:
            tx.conn.execute(
                "UPDATE pending_file_deletions SET files_json=? WHERE id=?",
                (json.dumps(remaining), cleanup_id),
            )
        else:
            tx.conn.execute("DELETE FROM pending_file_deletions WHERE id=?", (cleanup_id,))
    return removed, bool(remaining)


def retry_pending_deletions_under(db: Database, root: Path) -> bool:
    """Retry committed clean-ups in ``root``; True when none is left."""
    rows = db.connection().execute("SELECT id, root_path FROM pending_file_deletions").fetchall()
    left = False
    for cleanup_id, row_root in rows:
        if not Path(row_root).resolve().is_relative_to(root):
            continue
        _, pending = _cleanup_pending(db, cleanup_id)
        left = left or pending
    return not left


def resume_file_deletions(db: Database) -> None:
    """Retry committed file cleanup after restart, before the worker starts."""
    ids = [r[0] for r in db.connection().execute("SELECT id FROM pending_file_deletions")]
    for cleanup_id in ids:
        _cleanup_pending(db, cleanup_id)
