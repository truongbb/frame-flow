"""Per-video setup routes: one save, per-source Start, batch Start-all-ready, reference voice."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.routes.render import enqueue_render
from frameflow.api.schemas.render import RenderEnqueueRequest
from frameflow.api.schemas.setup import (
    AppliedPresetPut,
    AppliedPresetResponse,
    SetupPut,
    SetupResponse,
    SourceStartRequest,
    SourceStartResponse,
    StartReadyResponse,
    VoiceReferenceResponse,
)
from frameflow.db.repositories.batches import get_batch_for_project
from frameflow.db.repositories.presets import get_preset
from frameflow.db.repositories.sources import (
    get_source_video_for_project,
    update_source_video,
)
from frameflow.db.repositories.workflow import effective_voice_engine
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, PathOutsideProject, ValidationFailed
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.media.voice_reference import store_reference_upload
from frameflow.security.paths import resolve_project_path
from frameflow.services.setup import save_setup, set_source_voice_reference
from frameflow.services.source_start import start_preview, start_ready_sources, start_source

router = APIRouter(tags=["setup"])


@router.put("/sources/{source_id}/setup", response_model=SetupResponse, responses=ERROR_RESPONSES)
def put_setup(
    source_id: str, body: SetupPut, project: ProjectDep, ctx: ContextDep
) -> SetupResponse:
    result = save_setup(ctx.db, project_id=project.id, source_id=source_id, request=body)
    return SetupResponse.model_validate(asdict(result))


@router.post(
    "/sources/{source_id}/start",
    response_model=SourceStartResponse,
    status_code=202,
    responses=ERROR_RESPONSES,
)
def post_source_start(
    source_id: str,
    body: SourceStartRequest,
    response: Response,
    project: ProjectDep,
    ctx: ContextDep,
) -> SourceStartResponse:
    """202 with the new chain, or 200 with the jobs of the chain that is already active."""
    if body.start_from == "preview":
        result = start_preview(
            ctx.db,
            project_id=project.id,
            source_id=source_id,
            enqueue=lambda: enqueue_render(
                source_id,
                RenderEnqueueRequest(expected_editor_revision=body.expected_editor_revision),
                project,
                ctx,
                "preview",
            ).job_id,
        )
    else:
        result = start_source(
            ctx.db,
            project_id=project.id,
            source_id=source_id,
            expected_editor_revision=body.expected_editor_revision,
            start_from=body.start_from,
            after_commit=ctx.worker.wake if ctx.worker else None,
        )
    if not result.started:
        response.status_code = 200
    return SourceStartResponse(
        started=result.started, job_ids=result.job_ids, ai_run_id=result.ai_run_id
    )


@router.post(
    "/batches/{batch_id}/start-ready",
    response_model=StartReadyResponse,
    responses=ERROR_RESPONSES,
)
def post_batch_start_ready(
    batch_id: str, project: ProjectDep, ctx: ContextDep
) -> StartReadyResponse:
    if get_batch_for_project(ctx.db.connection(), batch_id, project.id) is None:
        raise NotFound("Batch not found")
    results = start_ready_sources(
        ctx.db,
        project_id=project.id,
        batch_id=batch_id,
        after_commit=ctx.worker.wake if ctx.worker else None,
    )
    return StartReadyResponse.model_validate(
        {"batch_id": batch_id, "results": [asdict(r) for r in results]}
    )


@router.post(
    "/sources/{source_id}/voice-reference",
    response_model=VoiceReferenceResponse,
    responses=ERROR_RESPONSES,
)
def post_voice_reference(
    source_id: str,
    expected_editor_revision: Annotated[int, Form()],
    transcript: Annotated[str, Form(max_length=2000)],
    file: Annotated[UploadFile, File()],
    project: ProjectDep,
    ctx: ContextDep,
) -> VoiceReferenceResponse:
    """Normalize a 3-15 s reference clip into the project and freeze it on this source only."""
    if get_source_video_for_project(ctx.db.connection(), source_id, project.id) is None:
        raise NotFound("Source not found")
    artifact_id = new_id()
    root = Path(project.root_path)
    assets_dir = resolve_project_path(root, "assets")
    assets_dir.mkdir(parents=True, exist_ok=True)
    # Re-check after creating it: "assets" must not be a symlink leaving the project.
    assets_dir = resolve_project_path(root, "assets")
    if not assets_dir.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
        raise PathOutsideProject("The project assets folder is outside the project")
    stored = store_reference_upload(
        file.file, transcript, assets_dir, artifact_id, resolve_ffmpeg_tools(ctx.settings)
    )
    try:
        revision, settings = set_source_voice_reference(
            ctx.db,
            project_id=project.id,
            source_id=source_id,
            expected_editor_revision=expected_editor_revision,
            reference=(
                artifact_id,
                f"assets/{stored.path.name}",
                stored.sha256,
                stored.transcript,
                stored.size_bytes,
            ),
            provider=effective_voice_engine(ctx.db.connection(), source_id).value,
        )
    except BaseException:
        stored.path.unlink(missing_ok=True)
        raise
    return VoiceReferenceResponse(editor_revision=revision, localization_settings=settings)


@router.delete(
    "/sources/{source_id}/voice-reference",
    response_model=VoiceReferenceResponse,
    responses=ERROR_RESPONSES,
)
def delete_voice_reference(
    source_id: str, expected_editor_revision: int, project: ProjectDep, ctx: ContextDep
) -> VoiceReferenceResponse:
    """Clear the source's reference voice; the artifact stays for snapshots that pinned it."""
    revision, settings = set_source_voice_reference(
        ctx.db,
        project_id=project.id,
        source_id=source_id,
        expected_editor_revision=expected_editor_revision,
        reference=None,
        provider=effective_voice_engine(ctx.db.connection(), source_id).value,
    )
    return VoiceReferenceResponse(editor_revision=revision, localization_settings=settings)


@router.put(
    "/sources/{source_id}/applied-preset",
    response_model=AppliedPresetResponse,
    responses=ERROR_RESPONSES,
)
def put_applied_preset(
    source_id: str, body: AppliedPresetPut, project: ProjectDep, ctx: ContextDep
) -> AppliedPresetResponse:
    """Record which preset (and revision) the user applied; never bumps ``editor_revision``."""
    with ctx.db.transaction() as tx:
        if get_source_video_for_project(tx.conn, source_id, project.id) is None:
            raise NotFound("Source not found")
        preset = get_preset(tx.conn, body.preset_id)
        if preset is None:
            raise NotFound("Preset not found")
        if body.preset_revision > preset.revision:
            raise ValidationFailed(
                "The preset has no such revision",
                field_errors={"preset_revision": [f"At most {preset.revision}"]},
            )
        source = update_source_video(
            tx, source_id, preset_id=body.preset_id, preset_revision=body.preset_revision
        )
    assert source.preset_id is not None and source.preset_revision is not None
    return AppliedPresetResponse(preset_id=source.preset_id, preset_revision=source.preset_revision)
