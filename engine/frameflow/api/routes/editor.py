"""Editor state and draft routes."""

from fastapi import APIRouter

from frameflow.api.deps import ContextDep, ProjectDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.editor import (
    EditorSaveRequest,
    EditorSaveResponse,
    EditorState,
    PreviewAssRequest,
    PreviewAssResponse,
    PreviewManifest,
    SubtitleRegionResponse,
)
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.errors import DependenciesStale, NotFound
from frameflow.media.extraction.cover import main_region_keyframes, stored_keyframes
from frameflow.media.render import resolve_render_geometry
from frameflow.services.editor.preview import (
    build_preview_ass,
    build_preview_manifest,
    custom_font_path,
    to_preview_geometry,
)
from frameflow.services.editor.save import save_editor_draft
from frameflow.services.editor.state import load_editor_state

router = APIRouter(tags=["editor"])


@router.post(
    "/sources/{source_id}/subtitle-region/detect",
    response_model=SubtitleRegionResponse,
    responses=ERROR_RESPONSES,
)
def detect_subtitle_region(
    source_id: str, project: ProjectDep, ctx: ContextDep
) -> SubtitleRegionResponse:
    from frameflow.services.editor.caption_detection import detect_caption_region

    return detect_caption_region(ctx, project, source_id)


@router.get("/sources/{source_id}/editor", response_model=EditorState, responses=ERROR_RESPONSES)
def get_editor(source_id: str, project: ProjectDep, ctx: ContextDep) -> EditorState:
    return load_editor_state(ctx.db.connection(), project=project, source_id=source_id)


@router.put(
    "/sources/{source_id}/editor", response_model=EditorSaveResponse, responses=ERROR_RESPONSES
)
def put_editor(
    source_id: str, body: EditorSaveRequest, project: ProjectDep, ctx: ContextDep
) -> EditorSaveResponse:
    return save_editor_draft(ctx.db, project=project, source_id=source_id, request=body)


@router.get(
    "/sources/{source_id}/preview", response_model=PreviewManifest, responses=ERROR_RESPONSES
)
def get_preview(source_id: str, project: ProjectDep, ctx: ContextDep) -> PreviewManifest:
    return build_preview_manifest(ctx.db.connection(), project=project, source_id=source_id)


@router.post(
    "/sources/{source_id}/preview/ass", response_model=PreviewAssResponse, responses=ERROR_RESPONSES
)
def preview_ass(
    source_id: str, body: PreviewAssRequest, project: ProjectDep, ctx: ContextDep
) -> PreviewAssResponse:
    source = get_source_video_for_project(ctx.db.connection(), source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    if source.width is None or source.height is None:
        raise DependenciesStale(
            "Source dimensions are unavailable", details={"affected_ids": [source_id]}
        )
    g = resolve_render_geometry(source.width, source.height, body.transform)
    return PreviewAssResponse(
        ass=build_preview_ass(
            body.segments,
            body.subtitle_style,
            g,
            subtitle_box=body.subtitle_box,
            captions=body.captions,
            subtitle_regions=body.subtitle_regions,
            masks=body.masks,
            subtitle_box_mask_id=body.subtitle_box_mask_id,
            mirror=body.transform.mirror,
            font_path=custom_font_path(ctx.db.connection(), project, body.subtitle_style),
        ),
        geometry=to_preview_geometry(g),
    )


@router.get(
    "/sources/{source_id}/subtitle-region",
    response_model=SubtitleRegionResponse,
    responses=ERROR_RESPONSES,
)
def subtitle_region(source_id: str, project: ProjectDep, ctx: ContextDep) -> SubtitleRegionResponse:
    """Recompute where captions sit most of the time; the editor applies it to its draft."""
    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    extraction = (
        get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    )
    found = (
        main_region_keyframes(stored_keyframes(extraction.confidence_summary))
        if extraction
        else None
    )
    if found is None:
        raise NotFound(
            "No caption positions were detected for this video. Run on-screen text (OCR) "
            "extraction to find the subtitle region."
        )
    region, keyframes = found
    return SubtitleRegionResponse(subtitle_box=region, keyframes=keyframes)
