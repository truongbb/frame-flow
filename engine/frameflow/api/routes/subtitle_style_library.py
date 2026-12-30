"""The app-wide subtitle style library (design 7.1, 7.6). Phase 0: stubs, unit A implements them."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import SubtitleStyleLibraryView

router = APIRouter(tags=["subtitle-style-library"])


def not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="Not implemented yet")


@router.get(
    "/subtitle-style-library",
    response_model=list[SubtitleStyleLibraryView],
    responses=ERROR_RESPONSES,
)
def subtitle_style_library(ctx: ContextDep) -> list[SubtitleStyleLibraryView]:
    raise not_implemented()


@router.post(
    "/subtitle-style-library",
    status_code=201,
    response_model=SubtitleStyleLibraryView,
    responses=ERROR_RESPONSES,
)
def create_style_item(
    data: Annotated[str, Form(description="SubtitleStyleLibraryCreate as JSON")],
    ctx: ContextDep,
    font: Annotated[UploadFile | None, File()] = None,
) -> SubtitleStyleLibraryView:
    raise not_implemented()


@router.get(
    "/subtitle-style-library/{item_id}",
    response_model=SubtitleStyleLibraryView,
    responses=ERROR_RESPONSES,
)
def style_item(item_id: str, ctx: ContextDep) -> SubtitleStyleLibraryView:
    raise not_implemented()


@router.put(
    "/subtitle-style-library/{item_id}",
    response_model=SubtitleStyleLibraryView,
    responses=ERROR_RESPONSES,
)
def put_style_item(
    item_id: str,
    data: Annotated[str, Form(description="SubtitleStyleLibraryUpdate as JSON")],
    ctx: ContextDep,
    font: Annotated[UploadFile | None, File()] = None,
) -> SubtitleStyleLibraryView:
    raise not_implemented()


@router.delete("/subtitle-style-library/{item_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_style_item(item_id: str, ctx: ContextDep) -> Response:
    """409 ``LIBRARY_ITEM_IN_USE`` (``details.presets``) while a preset uses the style."""
    raise not_implemented()


@router.get(
    "/subtitle-style-library/{item_id}/content",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def style_item_content(item_id: str, ctx: ContextDep) -> FileResponse:
    """The style's own font file; 404 when it uses a bundled font."""
    raise not_implemented()
