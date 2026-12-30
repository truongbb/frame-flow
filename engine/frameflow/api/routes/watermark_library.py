"""The app-wide watermark library (design 7.1)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import (
    WatermarkLibraryCreate,
    WatermarkLibraryUpdate,
    WatermarkLibraryView,
)
from frameflow.services.library_files import parse_form_json
from frameflow.services.watermark_library import (
    create_watermark_library_item,
    delete_watermark_library_item,
    get_watermark_view,
    update_watermark_library_item,
    watermark_file_to_serve,
    watermark_views,
)

router = APIRouter(tags=["watermark-library"])


@router.get(
    "/watermark-library", response_model=list[WatermarkLibraryView], responses=ERROR_RESPONSES
)
def watermark_library(ctx: ContextDep) -> list[WatermarkLibraryView]:
    return watermark_views(ctx.db.connection())


@router.post(
    "/watermark-library",
    status_code=201,
    response_model=WatermarkLibraryView,
    responses=ERROR_RESPONSES,
)
def create_watermark_item(
    data: Annotated[str, Form(description="WatermarkLibraryCreate as JSON")],
    ctx: ContextDep,
    image: Annotated[UploadFile | None, File()] = None,
    font: Annotated[UploadFile | None, File()] = None,
) -> WatermarkLibraryView:
    # An image watermark needs ``image``; a text watermark may bring its own ``font``.
    return create_watermark_library_item(
        ctx.db,
        ctx.settings.app_data_dir,
        parse_form_json(WatermarkLibraryCreate, data),
        image.file if image else None,
        font.file if font else None,
    )


@router.get(
    "/watermark-library/{item_id}", response_model=WatermarkLibraryView, responses=ERROR_RESPONSES
)
def watermark_item(item_id: str, ctx: ContextDep) -> WatermarkLibraryView:
    return get_watermark_view(ctx.db.connection(), item_id)


@router.put(
    "/watermark-library/{item_id}", response_model=WatermarkLibraryView, responses=ERROR_RESPONSES
)
def put_watermark_item(
    item_id: str,
    data: Annotated[str, Form(description="WatermarkLibraryUpdate as JSON")],
    ctx: ContextDep,
    image: Annotated[UploadFile | None, File()] = None,
    font: Annotated[UploadFile | None, File()] = None,
) -> WatermarkLibraryView:
    # A file sent replaces the stored one (under a new name); 409 on a stale revision.
    return update_watermark_library_item(
        ctx.db,
        ctx.settings.app_data_dir,
        item_id,
        parse_form_json(WatermarkLibraryUpdate, data),
        image.file if image else None,
        font.file if font else None,
    )


@router.delete("/watermark-library/{item_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_watermark_item(item_id: str, ctx: ContextDep) -> Response:
    """409 ``LIBRARY_ITEM_IN_USE`` (``details.presets``) while a preset uses the item."""
    delete_watermark_library_item(ctx.db, ctx.settings.app_data_dir, item_id)
    return Response(status_code=204)


@router.get(
    "/watermark-library/{item_id}/content",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def watermark_item_content(
    item_id: str, ctx: ContextDep, part: Annotated[Literal["image", "font"], Query()] = "image"
) -> FileResponse:
    path, media_type, sha256 = watermark_file_to_serve(
        ctx.db.connection(), ctx.settings.app_data_dir, item_id, part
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
