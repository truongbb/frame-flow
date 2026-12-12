from pathlib import Path
from typing import Literal

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.domain.types import Sha256Hex, UtcTimestamp, UUIDStr
from frameflow.errors import ArtifactMissing, NotFound
from frameflow.security.paths import resolve_existing_project_file

router = APIRouter(tags=["media"])


class MediaAccessRequest(ApiModel):
    artifact_id: UUIDStr


class MediaAccessResponse(ApiModel):
    artifact_id: UUIDStr
    transport: Literal["asset", "stream"] = "asset"
    file_path: str | None
    project_root: str | None
    url: str | None = None
    sha256: Sha256Hex
    expires_at: UtcTimestamp | None = None


@router.post("/media-access", response_model=MediaAccessResponse, responses=ERROR_RESPONSES)
def access(body: MediaAccessRequest, project: ProjectDep, ctx: ContextDep) -> MediaAccessResponse:
    row = get_artifact_for_project(ctx.db.connection(), body.artifact_id, project.id)
    if row is None:
        raise NotFound("Artifact not found")
    if row.status != "ready":
        raise ArtifactMissing("Artifact is not current")
    path = resolve_existing_project_file(Path(project.root_path), row.path)
    if path.stat().st_size != row.size_bytes:
        raise ArtifactMissing("Artifact size changed")
    return MediaAccessResponse(
        artifact_id=row.id,
        file_path=str(path),
        project_root=str(Path(project.root_path).resolve()),
        sha256=row.sha256,
    )
