"""Project asset import and artifact download (M2)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.db.repositories.artifacts import get_artifact_for_project, insert_artifact
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus
from frameflow.domain.hashing import sha256_json
from frameflow.domain.types import new_id
from frameflow.errors import ArtifactMissing, NotFound, PathOutsideProject
from frameflow.media.assets import store_validated_upload
from frameflow.media.music import store_music_upload
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path

router = APIRouter(tags=["assets"])

MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".json": "application/json",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ttc": "font/collection",
}


@router.post(
    "/projects/{project_id}/assets",
    status_code=201,
    response_model=Artifact,
    responses=ERROR_RESPONSES,
)
def import_asset(
    project_id: str,
    kind: Annotated[Literal["watermark", "font", "music"], Form()],
    file: Annotated[UploadFile, File()],
    project: ProjectDep,
    ctx: ContextDep,
) -> Artifact:
    if project_id != project.id:
        raise NotFound("Project not found")
    artifact_id = new_id()
    root = Path(project.root_path)
    assets_dir = resolve_project_path(root, "assets")
    assets_dir.mkdir(parents=True, exist_ok=True)
    # Re-check after creating it: "assets" must not be a symlink leaving the project.
    assets_dir = resolve_project_path(root, "assets")
    if not assets_dir.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
        raise PathOutsideProject("The project assets folder is outside the project")
    if kind == "music":
        music = store_music_upload(
            file.file, assets_dir, artifact_id, resolve_ffmpeg_tools(ctx.settings)
        )
        dest, digest, size = music.path, music.sha256, music.size_bytes
    else:
        dest, validated = store_validated_upload(file.file, kind, assets_dir, artifact_id)
        digest, size = validated.sha256, validated.size_bytes
    try:
        with ctx.db.transaction() as tx:
            return insert_artifact(
                tx,
                Artifact(
                    id=artifact_id,
                    project_id=project.id,
                    source_video_id=None,
                    kind=ArtifactKind(kind),
                    path=f"assets/{dest.name}",
                    sha256=digest,
                    size_bytes=size,
                    producer_step="asset_import",
                    producer_config_hash=sha256_json({"kind": kind, "validator_version": 1}),
                    status=ArtifactStatus.ready,
                    created_at=tx.now_iso,
                ),
            )
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


@router.get(
    "/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def download_artifact(artifact_id: str, project: ProjectDep, ctx: ContextDep) -> FileResponse:
    artifact = get_artifact_for_project(ctx.db.connection(), artifact_id, project.id)
    if artifact is None:
        raise NotFound("Artifact not found")
    if artifact.status != ArtifactStatus.ready:
        raise ArtifactMissing("Artifact is not current")
    path = resolve_existing_project_file(Path(project.root_path), artifact.path)
    if path.stat().st_size != artifact.size_bytes:
        raise ArtifactMissing("Artifact size changed")
    suffix = path.suffix.lower()
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(suffix, "application/octet-stream"),
        headers={
            "Content-Disposition": f'attachment; filename="{artifact.kind}-{artifact.id}{suffix}"',
            "ETag": f'"{artifact.sha256}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
