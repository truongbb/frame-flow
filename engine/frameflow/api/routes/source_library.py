"""From the libraries and presets into a video's project (design 7.1, 7.6, 7.7).

Each route copies library files into the project (``producer_step="library_materialize"``) and
returns values for the client's draft; none of them writes the render spec.
"""

from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import (
    AddLibraryWatermarkRequest,
    ApplyLibraryStyleRequest,
    ApplyLibraryStyleResponse,
    MaterializePresetRequest,
    MaterializePresetResponse,
)
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.render import Watermark
from frameflow.domain.source import SourceVideo
from frameflow.errors import NotFound
from frameflow.services import library_materialize

router = APIRouter(tags=["library"])


def _source(ctx: ContextDep, project: ProjectDep, source_id: str) -> SourceVideo:
    source = get_source_video_for_project(ctx.db.connection(), source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    return source


@router.post(
    "/sources/{source_id}/materialize-preset",
    response_model=MaterializePresetResponse,
    responses=ERROR_RESPONSES,
)
def materialize_preset(
    source_id: str, body: MaterializePresetRequest, project: ProjectDep, ctx: ContextDep
) -> MaterializePresetResponse:
    """A preset's watermarks (slot order, new ids) and style as project values."""
    source = _source(ctx, project, source_id)
    return library_materialize.materialize_preset(
        ctx.db,
        ctx.settings.app_data_dir,
        project,
        source,
        body.preset_id,
        expected_revision=body.expected_revision,
    )


@router.post(
    "/sources/{source_id}/library/watermarks",
    response_model=Watermark,
    responses=ERROR_RESPONSES,
)
def add_library_watermark(
    source_id: str, body: AddLibraryWatermarkRequest, project: ProjectDep, ctx: ContextDep
) -> Watermark:
    """A new ``Watermark`` (new id) for the draft, pointing at project copies of the files."""
    source = _source(ctx, project, source_id)
    return library_materialize.add_library_watermark(
        ctx.db, ctx.settings.app_data_dir, project, source, body.library_id
    )


@router.post(
    "/sources/{source_id}/library/subtitle-style",
    response_model=ApplyLibraryStyleResponse,
    responses=ERROR_RESPONSES,
)
def apply_library_style(
    source_id: str, body: ApplyLibraryStyleRequest, project: ProjectDep, ctx: ContextDep
) -> ApplyLibraryStyleResponse:
    """The style to merge into the draft (the font is copied into the project) and its fields.

    ``overwrite_all`` is part of the contract only: the response is the same either way and the
    client decides which fields to keep. Nothing is saved.
    """
    source = _source(ctx, project, source_id)
    return library_materialize.apply_library_style(
        ctx.db, ctx.settings.app_data_dir, project, source, body.library_id
    )
