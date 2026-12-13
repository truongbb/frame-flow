from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction

T = TypeVar("T")
from frameflow.db.rows import get, insert, select
from frameflow.errors import NotFound


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


import sqlite3

from frameflow.domain.project import Project
from frameflow.errors import DuplicateProjectRoot


def insert_project(tx: Transaction, project: Project) -> Project:
    try:
        return insert(tx, "projects", project)
    except sqlite3.IntegrityError:
        if tx.conn.execute(
            "SELECT 1 FROM projects WHERE root_path=?", (project.root_path,)
        ).fetchone():
            raise DuplicateProjectRoot("Project folder already registered") from None
        raise


def get_project(conn: Connection, project_id: str) -> Project | None:
    return get(conn, "projects", Project, "id", project_id)


def list_projects(conn: Connection) -> list[Project]:
    return select(conn, "projects", Project)


def update_project_root(tx: Transaction, project_id: str, root_path: str) -> Project:
    try:
        row = tx.conn.execute(
            "UPDATE projects SET root_path=?, updated_at=? WHERE id=? RETURNING *",
            (root_path, tx.now_iso, project_id),
        ).fetchone()
    except sqlite3.IntegrityError as exc:
        if tx.conn.execute(
            "SELECT 1 FROM projects WHERE root_path=? AND id<>?", (root_path, project_id)
        ).fetchone():
            raise DuplicateProjectRoot("Project folder already registered") from exc
        raise
    return require(Project.model_validate(dict(row)) if row else None)
