from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import StringConstraints

from frameflow.api.deletion import delete_from_context
from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.db.migrate import SCHEMA_VERSION
from frameflow.db.repositories.projects import get_project, insert_project, list_projects
from frameflow.db.repositories.sources import list_sources_by_batch
from frameflow.domain.project import Project
from frameflow.domain.time import format_utc
from frameflow.domain.types import UtcTimestamp, new_id
from frameflow.errors import AcknowledgementRequired, NotFound, ProjectRootInvalid
from frameflow.services.deletion import DeletionResult
from frameflow.services.source_view import is_running_phase, source_phase

router = APIRouter(tags=["projects"])


class ProjectCreate(ApiModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    root_path: str


def validate_root(value: str, app_data: Path) -> Path:
    path = Path(value)
    try:
        if not path.is_absolute():
            raise ValueError("absolute")
        root = path.resolve(strict=True)
        if not root.is_dir() or root.is_relative_to(app_data.resolve()):
            raise ValueError("directory")
        probe = root / (".frameflow-write-probe-" + new_id())
        try:
            with probe.open("xb") as stream:
                stream.write(b"")
        finally:
            probe.unlink(missing_ok=True)
        return root
    except (OSError, ValueError) as exc:
        raise ProjectRootInvalid(
            "Choose an existing writable folder outside app data",
            field_errors={"body.root_path": ["Invalid project folder"]},
        ) from exc


@router.post("/projects", status_code=201, response_model=Project, responses=ERROR_RESPONSES)
def create_project(body: ProjectCreate, ctx: ContextDep) -> Project:
    root = validate_root(body.root_path, ctx.settings.app_data_dir)
    now = format_utc(ctx.clock.now())
    model = Project(
        id=new_id(),
        name=body.name,
        root_path=str(root),
        created_at=now,
        updated_at=now,
        schema_version=SCHEMA_VERSION,
    )
    for name in ("sources", "work", "assets", "snapshots", "previews", "outputs"):
        (root / name).mkdir(exist_ok=True)
    with ctx.db.transaction() as tx:
        return insert_project(tx, model)


@router.get("/projects", response_model=list[Project], responses=ERROR_RESPONSES)
def projects(ctx: ContextDep, activity: Literal["downloading", "rendering"] | None = None) -> list[Project]:
    conn = ctx.db.connection()
    projects = list_projects(conn)
    if activity is None:
        return projects
    kinds = ("download",) if activity == "downloading" else ("render", "preview_render")
    ids = {row[0] for row in conn.execute(
        f"SELECT DISTINCT project_id FROM jobs WHERE state IN ('queued', 'running') AND kind IN ({','.join('?' for _ in kinds)})",
        kinds,
    )}
    return [p for p in projects if p.id in ids]


class ProjectSummary(ApiModel):
    """What a project card shows: its size, and where its videos stand."""

    batch_count: int
    video_count: int
    completed_count: int
    running_count: int
    attention_count: int
    failed_count: int
    last_activity_at: UtcTimestamp


@router.get(
    "/projects/{project_id}/summary", response_model=ProjectSummary, responses=ERROR_RESPONSES
)
def project_summary(project_id: str, ctx: ContextDep) -> ProjectSummary:
    conn = ctx.db.connection()
    value = get_project(conn, project_id)
    if value is None:
        raise NotFound("Project not found")
    batches = [
        str(row[0]) for row in conn.execute("SELECT id FROM batches WHERE project_id=?", (value.id,))
    ]
    phases = [source_phase(conn, s) for b in batches for s in list_sources_by_batch(conn, b)]
    activity = conn.execute(
        "SELECT MAX(at) FROM (SELECT updated_at AS at FROM jobs WHERE project_id=:id "
        "UNION ALL SELECT updated_at FROM source_videos WHERE project_id=:id "
        "UNION ALL SELECT created_at FROM batches WHERE project_id=:id)",
        {"id": value.id},
    ).fetchone()[0]
    return ProjectSummary(
        batch_count=len(batches),
        video_count=len(phases),
        completed_count=phases.count("completed"),
        running_count=sum(is_running_phase(p) for p in phases),
        attention_count=phases.count("needs_review") + phases.count("awaiting_approval"),
        failed_count=phases.count("failed"),
        last_activity_at=max(value.updated_at, activity or value.updated_at),
    )


@router.get("/projects/{project_id}", response_model=Project, responses=ERROR_RESPONSES)
def project(project_id: str, ctx: ContextDep) -> Project:
    value = get_project(ctx.db.connection(), project_id)
    if value is None:
        raise NotFound("Project not found")
    return value


@router.delete("/projects/{project_id}", response_model=DeletionResult, responses=ERROR_RESPONSES)
def delete_project(
    project_id: str, ctx: ContextDep,
    delete_files: Annotated[bool, Query()],
) -> DeletionResult:
    if not delete_files:
        raise AcknowledgementRequired("Confirm deletion of the project and its generated files")
    return delete_from_context(ctx, project_id)
