"""From a video's draft to the libraries or a new preset (design 7.6, 7.7).

Registered before the preset and library routers so these literal ``/from-source`` paths are
never taken by a ``/{id}`` route.
"""

from __future__ import annotations

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import (
    PresetFromSourceRequest,
    PresetFromSourceResponse,
    StyleFromSourceRequest,
    SubtitleStyleLibraryView,
    WatermarkFromSourceRequest,
    WatermarkLibraryView,
)
from frameflow.services.library_from_source import (
    preset_from_source as save_preset_from_source,
)
from frameflow.services.library_from_source import (
    style_from_source as save_style_from_source,
)
from frameflow.services.library_from_source import (
    watermark_from_source as save_watermark_from_source,
)

router = APIRouter(tags=["library"])


@router.post(
    "/watermark-library/from-source",
    status_code=201,
    response_model=WatermarkLibraryView,
    responses=ERROR_RESPONSES,
)
def watermark_from_source(
    body: WatermarkFromSourceRequest, project: ProjectDep, ctx: ContextDep
) -> WatermarkLibraryView:
    """An existing item with the same content is returned instead of a new one."""
    return save_watermark_from_source(ctx.db, ctx.settings.app_data_dir, project, body)


@router.post(
    "/subtitle-style-library/from-source",
    status_code=201,
    response_model=SubtitleStyleLibraryView,
    responses=ERROR_RESPONSES,
)
def style_from_source(
    body: StyleFromSourceRequest, project: ProjectDep, ctx: ContextDep
) -> SubtitleStyleLibraryView:
    """Keeps only the library style fields; an existing same-content item is returned."""
    return save_style_from_source(ctx.db, ctx.settings.app_data_dir, project, body)


@router.post(
    "/presets/from-source",
    status_code=201,
    response_model=PresetFromSourceResponse,
    responses=ERROR_RESPONSES,
)
def preset_from_source(
    body: PresetFromSourceRequest, project: ProjectDep, ctx: ContextDep
) -> PresetFromSourceResponse:
    """Every draft watermark becomes a slot (in order) and the preset is created, in one transaction."""
    return save_preset_from_source(ctx.db, ctx.settings.app_data_dir, project, body)
