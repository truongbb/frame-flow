"""The app-wide watermark library (design 7.1). Phase 0: contract stubs, unit A implements them."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse

from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.library import WatermarkLibraryView

router = APIRouter(tags=["watermark-library"])


def not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="Not implemented yet")


@router.get(
    "/watermark-library", response_model=list[WatermarkLibraryView], responses=ERROR_RESPONSES
)
def watermark_library(ctx: ContextDep) -> list[WatermarkLibraryView]:
    raise not_implemented()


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
    raise not_implemented()


@router.get(
    "/watermark-library/{item_id}", response_model=WatermarkLibraryView, responses=ERROR_RESPONSES
)
def watermark_item(item_id: str, ctx: ContextDep) -> WatermarkLibraryView:
    raise not_implemented()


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
    raise not_implemented()


@router.delete("/watermark-library/{item_id}", status_code=204, responses=ERROR_RESPONSES)
def remove_watermark_item(item_id: str, ctx: ContextDep) -> Response:
    """409 ``LIBRARY_ITEM_IN_USE`` (``details.presets``) while a preset uses the item."""
    raise not_implemented()


@router.get(
    "/watermark-library/{item_id}/content",
    response_class=FileResponse,
    responses=ERROR_RESPONSES,
)
def watermark_item_content(
    item_id: str, ctx: ContextDep, part: Annotated[Literal["image", "font"], Query()] = "image"
) -> FileResponse:
    raise not_implemented()
