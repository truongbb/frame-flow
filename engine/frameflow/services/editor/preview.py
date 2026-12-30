from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid5

from frameflow.api.schemas.editor import (
    FontRef,
    MediaRef,
    PreviewAssSegment,
    PreviewGeometry,
    PreviewManifest,
    SeparationMedia,
)
from frameflow.db.repositories.artifacts import get_artifact, get_artifact_by_path
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus
from frameflow.domain.project import Project
from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    RenderSpecValue,
    SubtitleStyle,
    Transform,
    default_render_spec_value,
    followed_captions,
    normalize_subtitle_box_masks,
)
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import NormalizedRect
from frameflow.errors import FrameFlowError, NotFound, ValidationFailed
from frameflow.media.extraction.cover import restore_caption_rects
from frameflow.media.render import (
    BUNDLED_FONTS,
    RenderGeometry,
    resolve_render_geometry,
)
from frameflow.media.render.subtitles import place_subtitles
from frameflow.security.paths import resolve_existing_project_file
from frameflow.services.editor.state import compute_dependencies

PREVIEW_ID_NAMESPACE = UUID("ad788777-134a-54ec-b7e4-cc0df74dc4f0")


@dataclass(frozen=True)
class PreviewCue:
    """Transient preview cue; deterministic UUID5 IDs are not persisted snapshot UUID4s."""

    id: str
    ordinal: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str | None
    voice_enabled: bool
    region_id: str | None
    content_hash: str


def to_preview_geometry(g: RenderGeometry) -> PreviewGeometry:
    return PreviewGeometry.model_validate(g.__dict__)


def custom_font_path(
    conn: sqlite3.Connection, project: Project, style: SubtitleStyle
) -> Path | None:
    """The file of the uploaded font a style uses (for measuring rounded boxes), if it is there."""
    if not style.font_artifact_id:
        return None
    a = get_artifact(conn, style.font_artifact_id)
    if not (
        a
        and a.project_id == project.id
        and a.kind == ArtifactKind.font
        and a.status == ArtifactStatus.ready
    ):
        return None
    try:
        return resolve_existing_project_file(Path(project.root_path), a.path)
    except FrameFlowError:
        return None


def build_preview_ass(
    segments: Sequence[PreviewAssSegment] | Sequence[Segment],
    style: SubtitleStyle,
    geometry: RenderGeometry,
    *,
    subtitle_box: NormalizedRect | None = None,
    captions: Sequence[MaskKeyframe] = (),
    mirror: bool = False,
    font_path: Path | None = None,
    subtitle_regions: Sequence[object] = (),
    masks: Sequence[Mask] = (),
    subtitle_box_mask_id: str | None = None,
) -> str:
    """``masks``: the covers of the original captions (the subtitle box's and the regions'), which
    a line's background box is grown to hold."""
    seen = set()
    rows = []
    items = cast(Sequence[Any], segments)
    for i, s in enumerate(sorted(items, key=lambda x: (x.start_ms, x.end_ms))):
        if s.id in seen:
            raise ValidationFailed(
                "Duplicate preview segment id", field_errors={f"segments[{i}].id": ["Duplicate id"]}
            )
        seen.add(s.id)
        sid = str(uuid5(PREVIEW_ID_NAMESPACE, "preview:" + s.id))
        rows.append(
            PreviewCue(
                id=sid,
                ordinal=i,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                source_text=s.source_text,
                translated_text=s.translated_text,
                voice_enabled=s.voice_enabled,
                region_id=getattr(s, "region_id", None),
                content_hash=segment_content_hash(
                    s.source_text, s.translated_text, s.start_ms, s.end_ms, s.voice_enabled
                ),
            )
        )
    linked = subtitle_box_mask_id if any(m.id == subtitle_box_mask_id for m in masks) else None
    spec = RenderSpecValue(
        subtitle_style=style, subtitle_box=subtitle_box, transform=Transform(mirror=mirror),
        subtitle_regions=list(cast(Any, subtitle_regions)),
        masks=list(masks), subtitle_box_mask_id=linked,
    )
    if captions and subtitle_box:
        spec = normalize_subtitle_box_masks(spec.model_copy(update={"subtitle_cover": "follow"}))
        spec = spec.model_copy(update={"masks": [
            m.model_copy(update={"captions": list(captions)}) if m.id == spec.subtitle_box_mask_id else m
            for m in spec.masks
        ]})
    return place_subtitles(rows, spec, geometry, font_path=font_path)


def build_preview_manifest(
    conn: sqlite3.Connection, *, project: Project, source_id: str
) -> PreviewManifest:
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    row = get_render_spec(conn, source.id)
    spec = row.value if row else default_render_spec_value()
    if source.active_extraction_id:
        extraction = get_extraction(conn, source.active_extraction_id)
        if extraction is not None:
            spec = restore_caption_rects(spec, extraction.confidence_summary)
    segs = (
        list_active_segments(conn, source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    deps = compute_dependencies(
        conn, project=project, source=source, segments=segs, render_spec=spec
    )

    def path_artifact(path: str | None, kind: ArtifactKind) -> Artifact | None:
        if not path:
            return None
        a = get_artifact_by_path(conn, project.id, path)
        return (
            a
            if a
            and a.kind == kind
            and a.source_video_id == source.id
            and a.status == ArtifactStatus.ready
            else None
        )

    src = path_artifact(source.source_path, ArtifactKind.source)
    proxy = path_artifact(source.proxy_path, ArtifactKind.proxy)
    geometry = None
    ass = None
    if source.width and source.height:
        g = resolve_render_geometry(source.width, source.height, spec.transform)
        geometry = to_preview_geometry(g)
        ass = build_preview_ass(
            segs,
            spec.subtitle_style,
            g,
            subtitle_box=spec.subtitle_box,
            subtitle_regions=spec.subtitle_regions,
            captions=followed_captions(spec),
            masks=spec.masks,
            subtitle_box_mask_id=spec.subtitle_box_mask_id,
            mirror=spec.transform.mirror,
            font_path=custom_font_path(conn, project, spec.subtitle_style),
        )

    def ref(a: Artifact | None, kind: Literal["source", "proxy"]) -> MediaRef | None:
        return MediaRef(artifact_id=a.id, kind=kind, sha256=a.sha256) if a else None

    fonts = [
        FontRef(family=f.ass_name, sha256=f.sha256, bundled_file=f.file_name)
        for f in BUNDLED_FONTS
    ]
    if spec.subtitle_style.font_artifact_id:
        a = get_artifact(conn, spec.subtitle_style.font_artifact_id)
        if (
            a
            and a.project_id == project.id
            and a.kind == ArtifactKind.font
            and a.status == ArtifactStatus.ready
        ):
            fonts.insert(
                0,
                FontRef(family=spec.subtitle_style.font_family, artifact_id=a.id, sha256=a.sha256),
            )
    track = deps.voice_track
    separation = None
    if source.separation_artifact_ids:
        x = source.separation_artifact_ids
        bg = get_artifact(conn, x.background_artifact_id)
        vc = get_artifact(conn, x.vocals_artifact_id) if x.vocals_artifact_id else None
        if (
            bg
            and bg.project_id == project.id
            and bg.status == ArtifactStatus.ready
            and (
                not x.vocals_artifact_id
                or vc
                and vc.project_id == project.id
                and vc.status == ArtifactStatus.ready
            )
        ):
            separation = SeparationMedia(
                vocals_artifact_id=x.vocals_artifact_id,
                background_artifact_id=x.background_artifact_id,
            )
    return PreviewManifest(
        source_id=source.id,
        editor_revision=source.editor_revision,
        active_extraction_id=source.active_extraction_id,
        playback=ref(proxy, "proxy") or ref(src, "source"),
        source_media=ref(src, "source"),
        proxy_media=ref(proxy, "proxy"),
        width=source.width,
        height=source.height,
        duration_ms=source.duration_ms,
        frame_rate=source.frame_rate,
        voice_track=track,
        separation=separation,
        render_spec=spec,
        render_spec_revision=row.revision if row else None,
        geometry=geometry,
        subtitle_ass=ass,
        fonts=fonts,
        dependencies=deps,
    )
