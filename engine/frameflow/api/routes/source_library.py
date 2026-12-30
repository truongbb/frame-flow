"""From the libraries and presets into a video's project (design 7.1, 7.6, 7.7).

Each route copies library files into the project (``producer_step="library_materialize"``) and
returns values for the client's draft; none of them writes the render spec. Phase 0: contract
stubs; unit B implements them.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import (
    AddLibraryWatermarkRequest,
    ApplyLibraryStyleRequest,
    ApplyLibraryStyleResponse,
    MaterializePresetRequest,
    MaterializePresetResponse,
)
from frameflow.domain.render import Watermark

router = APIRouter(tags=["library"])


def not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="Not implemented yet")


@router.post(
    "/sources/{source_id}/materialize-preset",
    response_model=MaterializePresetResponse,
    responses=ERROR_RESPONSES,
)
def materialize_preset(
    source_id: str, body: MaterializePresetRequest, project: ProjectDep, ctx: ContextDep
) -> MaterializePresetResponse:
    raise not_implemented()


@router.post(
    "/sources/{source_id}/library/watermarks",
    response_model=Watermark,
    responses=ERROR_RESPONSES,
)
def add_library_watermark(
    source_id: str, body: AddLibraryWatermarkRequest, project: ProjectDep, ctx: ContextDep
) -> Watermark:
    """A new ``Watermark`` (new id) for the draft, pointing at project copies of the files."""
    raise not_implemented()


@router.post(
    "/sources/{source_id}/library/subtitle-style",
    response_model=ApplyLibraryStyleResponse,
    responses=ERROR_RESPONSES,
)
def apply_library_style(
    source_id: str, body: ApplyLibraryStyleRequest, project: ProjectDep, ctx: ContextDep
) -> ApplyLibraryStyleResponse:
    raise not_implemented()
