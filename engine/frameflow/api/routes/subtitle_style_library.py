"""The app-wide subtitle style library (design 7.1, 7.6)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import (
    SubtitleStyleLibraryCreate,
    SubtitleStyleLibraryUpdate,
    SubtitleStyleLibraryView,
)
from frameflow.services.library_files import parse_form_json
from frameflow.services.subtitle_style_library import (
    create_style_library_item,
    delete_style_library_item,
    get_style_view,
    style_font_to_serve,
    style_views,
    update_style_library_item,
)

router = APIRouter(tags=["subtitle-style-library"])


@router.get(
    "/subtitle-style-library",
    response_model=list[SubtitleStyleLibraryView],
    responses=ERROR_RESPONSES,
)
def subtitle_style_library(ctx: ContextDep) -> list[SubtitleStyleLibraryView]:
    return style_views(ctx.db.connection())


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
    return create_style_library_item(
        ctx.db,
        ctx.settings.app_data_dir,
        parse_form_json(SubtitleStyleLibraryCreate, data),
        font.file if font else None,
    )


@router.get(
    "/subtitle-style-library/{item_id}",
    response_model=SubtitleStyleLibraryView,
    responses=ERROR_RESPONSES,
)
def style_item(item_id: str, ctx: ContextDep) -> SubtitleStyleLibraryView:
    return get_style_view(ctx.db.connection(), item_id)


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
    # A font sent replaces the stored one (under a new name); 409 on a stale revision.
    return update_style_library_item(
        ctx.db,
        ctx.settings.app_data_dir,
        item_id,
        parse_form_json(SubtitleStyleLibraryUpdate, data),
        font.file if font else None,
    )


@router.delete("/subtitle-style-library/{item_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_style_item(item_id: str, ctx: ContextDep) -> Response:
    """409 ``LIBRARY_ITEM_IN_USE`` (``details.presets``) while a preset uses the style."""
    delete_style_library_item(ctx.db, ctx.settings.app_data_dir, item_id)
    return Response(status_code=204)


@router.get(
    "/subtitle-style-library/{item_id}/content",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def style_item_content(item_id: str, ctx: ContextDep) -> FileResponse:
    """The style's own font file; 404 when it uses a bundled font."""
    path, media_type, sha256 = style_font_to_serve(
        ctx.db.connection(), ctx.settings.app_data_dir, item_id
    )
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "ETag": f'"{sha256}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
