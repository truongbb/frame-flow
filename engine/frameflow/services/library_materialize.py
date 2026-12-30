"""Copy library items and preset assets into a project (design 7.1, 7.6, 7.7).

Shared by batch freeze (``services.presets``, ``producer_step="preset_freeze"``) and the video-level
actions of ``api/routes/source_library.py`` (``producer_step="library_materialize"``): apply a
preset, add a library watermark, apply a library style. None of the video-level actions writes the
render spec: they copy files, record the artifacts and return values for the client's draft.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from sqlite3 import Connection
from types import TracebackType
from typing import Literal, Self

from PIL import Image

from frameflow.api.schemas.library import ApplyLibraryStyleResponse, MaterializePresetResponse
from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.presets import get_preset, get_preset_asset
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.subtitle_style_library import get_style_item
from frameflow.db.repositories.watermark_library import get_watermark_item
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.library import (
    LIBRARY_STYLE_FIELDS,
    FreePlacement,
    SubtitleStyleLibraryItem,
    WatermarkLibraryItem,
    effective_watermark_slots,
    merge_library_style,
)
from frameflow.domain.preset import Preset, PresetAsset, PresetValue
from frameflow.domain.project import Project
from frameflow.domain.render import SubtitleStyle, Watermark
from frameflow.domain.source import SourceVideo
from frameflow.domain.time import format_utc
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import (
    FrameFlowError,
    NotFound,
    PresetAssetCorrupt,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.media.render.fonts import DEFAULT_FONT_FAMILY, bundled_font_path
from frameflow.media.render.watermark_measure import measure_drawtext
from frameflow.media.render.watermark_placement import (
    ImageSize,
    TextMeasure,
    TextMetrics,
    resolve_watermark_rect,
)
from frameflow.services.library_files import LibraryRoot, safe_library_file

# The frame a library watermark's placeholder ``rect`` is resolved at; render re-resolves it.
PLACEHOLDER_FRAME = (1080, 1920)
PLACEHOLDER_RECT = NormalizedRect(x=0, y=0, width=1, height=1)
LibraryKind = Literal["watermark", "subtitle_style"]


@dataclass(frozen=True)
class LibraryRead:
    """A library row as read when a copy was prepared: commit re-reads it."""

    kind: LibraryKind
    id: str
    revision: int


def library_revision(conn: Connection, kind: LibraryKind, item_id: str) -> int | None:
    row = (
        get_watermark_item(conn, item_id) if kind == "watermark" else get_style_item(conn, item_id)
    )
    return None if row is None else row.revision


def verify_library_reads(
    conn: Connection, reads: list[LibraryRead], *, conflict_revision: int | None = None
) -> None:
    """``RevisionConflict`` when a library row was deleted or edited since it was read."""
    for read in reads:
        current = library_revision(conn, read.kind, read.id)
        if current is None or current != read.revision:
            raise RevisionConflict(current_revision=conflict_revision or current or read.revision)


class LibraryCopier:
    """Copies files into one project and collects the artifacts and files it made.

    A file taken from a library row is copied once per (row, role). Until ``mark_committed`` runs
    (after the transaction that inserts ``artifacts`` commits), ``cleanup`` removes every copy.
    """

    def __init__(
        self,
        db: Database,
        app_data_dir: Path,
        project: Project,
        *,
        producer_step: str,
        config: dict[str, object],
        source_video_id: str | None = None,
        conflict_revision: int | None = None,
    ) -> None:
        self.db = db
        self.app_data_dir = app_data_dir
        self.project = project
        self.producer_step = producer_step
        self.config = config
        self.source_video_id = source_video_id
        self.conflict_revision = conflict_revision
        self.artifacts: list[Artifact] = []
        self.files: list[Path] = []
        self.reads: list[LibraryRead] = []
        self.committed = False
        self._copied: dict[tuple[str, str], str] = {}
        self._dest: dict[str, Path] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.cleanup()

    def mark_committed(self) -> None:
        self.committed = True

    def cleanup(self) -> None:
        if not self.committed:
            for file in self.files:
                file.unlink(missing_ok=True)

    def path_of(self, artifact_id: str) -> Path:
        return self._dest[artifact_id]

    def note_read(self, read: LibraryRead) -> None:
        """Remember a library row this copy depends on, so commit can re-check its revision."""
        if read not in self.reads:
            self.reads.append(read)

    def _record(
        self,
        aid: str,
        rel: str,
        dest: Path,
        *,
        kind: ArtifactKind,
        sha256: str,
        size_bytes: int,
        config: dict[str, object],
    ) -> None:
        self.files.append(dest)
        self._dest[aid] = dest
        self.artifacts.append(
            Artifact(
                id=aid,
                project_id=self.project.id,
                source_video_id=self.source_video_id,
                kind=kind,
                path=rel,
                sha256=sha256,
                size_bytes=size_bytes,
                producer_step=self.producer_step,
                producer_config_hash=sha256_json(config),
                created_at=format_utc(self.db.clock.now()),
            )
        )

    def copy_preset_asset(self, asset: PresetAsset) -> str:
        """Copy a legacy preset asset (once per asset); returns the project artifact id."""
        from frameflow.services.presets import copy_preset_asset

        key = ("preset_asset", asset.id)
        if key not in self._copied:
            aid, rel, dest = copy_preset_asset(self.app_data_dir, self.project, asset)
            self._record(
                aid,
                rel,
                dest,
                kind=ArtifactKind(asset.kind.value),
                sha256=asset.sha256,
                size_bytes=asset.size_bytes,
                config={**self.config, "preset_asset_id": asset.id},
            )
            self._copied[key] = aid
        return self._copied[key]

    def copy_library_file(
        self,
        read: LibraryRead,
        *,
        role: Literal["image", "font"],
        root: LibraryRoot,
        rel_path: str,
        size_bytes: int,
        sha256: str,
    ) -> str:
        """Copy a library row's file (once per row and role); returns the project artifact id.

        A file error is a ``RevisionConflict`` when the row was deleted or edited meanwhile (its
        file was replaced or removed under us); with the same revision the original error stays.
        """
        from frameflow.services.presets import copy_library_file

        key = (read.id, role)
        if key in self._copied:
            return self._copied[key]
        self.note_read(read)
        try:
            if safe_library_file(self.app_data_dir, rel_path, root) is None:
                raise PresetAssetCorrupt("Library file is outside the library")
            aid, rel, dest = copy_library_file(
                self.app_data_dir,
                self.project,
                rel_path=rel_path,
                size_bytes=size_bytes,
                sha256=sha256,
            )
        except (FrameFlowError, OSError):
            current = library_revision(self.db.connection(), read.kind, read.id)
            if current is None or current != read.revision:
                raise RevisionConflict(
                    current_revision=self.conflict_revision or current or read.revision
                ) from None
            raise
        self._record(
            aid,
            rel,
            dest,
            kind=ArtifactKind.watermark if role == "image" else ArtifactKind.font,
            sha256=sha256,
            size_bytes=size_bytes,
            config={
                **self.config,
                "library_kind": read.kind,
                "library_id": read.id,
                "library_revision": read.revision,
                "role": role,
            },
        )
        self._copied[key] = aid
        return aid


# --- building values ---------------------------------------------------------------------------


def _text_measure(font_path: Path | None) -> TextMeasure:
    """The drawtext metric with the watermark's font (the bundled one without a font file).

    Only the placeholder ``rect`` uses it, render re-measures; an unreadable font falls back to a
    ``font_size_px``-based estimate.
    """

    def measure(w: Watermark) -> TextMetrics:
        size = w.font_size_px or 0
        try:
            return measure_drawtext(
                font_path or bundled_font_path(DEFAULT_FONT_FAMILY), w.text or "", size
            )
        except (OSError, ValueError, KeyError):
            return TextMetrics(
                advance=0.6 * size * len(w.text or ""), top=-0.8 * size, bottom=0.2 * size
            )

    return measure


def _image_size(path: Path) -> ImageSize:
    try:
        with Image.open(path) as image:
            width, height = image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        raise PresetAssetCorrupt("Library watermark image cannot be read") from None
    return ImageSize(width, height)


def library_watermark(
    copier: LibraryCopier, item: WatermarkLibraryItem, *, enabled: bool = True
) -> Watermark:
    """A ``Watermark`` (new id) for a library item, pointing at project copies of its files.

    An anchor placement is kept and ``rect`` is its value at 1080x1920 (the item's own rect for a
    free placement): render and the editor re-resolve it for the real output size.
    """
    read = LibraryRead("watermark", item.id, item.revision)
    copier.note_read(read)
    image_id = font_id = None
    if item.image_rel_path is not None:
        assert item.image_sha256 is not None and item.image_size_bytes is not None
        image_id = copier.copy_library_file(
            read,
            role="image",
            root="watermarks",
            rel_path=item.image_rel_path,
            size_bytes=item.image_size_bytes,
            sha256=item.image_sha256,
        )
    if item.font_rel_path is not None:
        assert item.font_sha256 is not None and item.font_size_bytes is not None
        font_id = copier.copy_library_file(
            read,
            role="font",
            root="watermarks",
            rel_path=item.font_rel_path,
            size_bytes=item.font_size_bytes,
            sha256=item.font_sha256,
        )
    placement = item.placement
    free = isinstance(placement, FreePlacement)
    watermark = Watermark(
        id=new_id(),
        kind=item.kind,
        text=item.text,
        image_artifact_id=image_id,
        rect=placement.rect if isinstance(placement, FreePlacement) else PLACEHOLDER_RECT,
        opacity=item.opacity,
        font_artifact_id=font_id,
        font_size_px=item.font_size_px,
        font_color=item.font_color,
        outline_color=item.outline_color,
        outline_px=item.outline_px,
        enabled=enabled,
        placement=None if isinstance(placement, FreePlacement) else placement,
    )
    if free:
        return watermark
    image_size = _image_size(copier.path_of(image_id)) if image_id is not None else None
    out_w, out_h = PLACEHOLDER_FRAME
    font_path = copier.path_of(font_id) if font_id is not None else None
    rect = resolve_watermark_rect(
        watermark, out_w, out_h, image_size=image_size, measure=_text_measure(font_path)
    )
    return watermark.model_copy(update={"rect": rect})


def library_style(
    copier: LibraryCopier, base: SubtitleStyle, item: SubtitleStyleLibraryItem
) -> SubtitleStyle:
    """``base`` with the library style's presentation fields; position fields stay ``base``'s.

    The library font replaces the font when the item has one; otherwise ``base``'s font stays.
    """
    read = LibraryRead("subtitle_style", item.id, item.revision)
    copier.note_read(read)
    font_id = base.font_artifact_id
    if item.font_rel_path is not None:
        assert item.font_sha256 is not None and item.font_size_bytes is not None
        font_id = copier.copy_library_file(
            read,
            role="font",
            root="styles",
            rel_path=item.font_rel_path,
            size_bytes=item.font_size_bytes,
            sha256=item.font_sha256,
        )
    return merge_library_style(base, item.style, font_id)


@dataclass(frozen=True)
class PresetSources:
    """Every row a preset's expansion reads: its preset assets and the library items it names."""

    preset_assets: dict[str, PresetAsset] = field(default_factory=dict)
    watermark_items: dict[str, WatermarkLibraryItem] = field(default_factory=dict)
    style_item: SubtitleStyleLibraryItem | None = None


def load_preset_sources(conn: Connection, value: PresetValue) -> PresetSources:
    """Read what ``expand_preset`` needs; ``ValidationFailed`` for an unknown row or wrong kind."""
    marks = [s.inline for s in effective_watermark_slots(value) if s.inline is not None]
    refs: list[tuple[str, str]] = []
    if value.render_spec_defaults.subtitle_style.font_artifact_id:
        refs.append((value.render_spec_defaults.subtitle_style.font_artifact_id, "font"))
    refs.extend((w.image_artifact_id, "watermark") for w in marks if w.image_artifact_id)
    refs.extend((w.font_artifact_id, "font") for w in marks if w.font_artifact_id)
    assets: dict[str, PresetAsset] = {}
    for aid, kind in refs:
        asset = get_preset_asset(conn, aid)
        if asset is None or asset.kind != kind:
            raise ValidationFailed(
                "Unknown or incorrect preset asset",
                field_errors={"render_spec_defaults": ["unknown preset asset or wrong kind"]},
            )
        assets[aid] = asset
    items: dict[str, WatermarkLibraryItem] = {}
    for slot in effective_watermark_slots(value):
        if slot.library_id is None or slot.library_id in items:
            continue
        item = get_watermark_item(conn, slot.library_id)
        if item is None:
            raise ValidationFailed(
                "Unknown library watermark",
                field_errors={"watermark_slots": ["unknown watermark in the library"]},
            )
        items[slot.library_id] = item
    style_item = None
    if value.subtitle_style_id is not None:
        style_item = get_style_item(conn, value.subtitle_style_id)
        if style_item is None:
            raise ValidationFailed(
                "Unknown library subtitle style",
                field_errors={"subtitle_style_id": ["unknown subtitle style in the library"]},
            )
    return PresetSources(assets, items, style_item)


def expand_preset(
    value: PresetValue, copier: LibraryCopier, sources: PresetSources
) -> tuple[list[Watermark], SubtitleStyle]:
    """The preset's watermarks (slot order, disabled ones kept) and its style, as project values.

    Every slot receives a new watermark id and points at project copies of its assets.
    A library slot takes its values from the library row. ``enabled`` is
    ``slot.enabled and inline.enabled`` for an inline slot and ``slot.enabled`` for a library slot.
    """
    watermarks: list[Watermark] = []
    for slot in effective_watermark_slots(value):
        if slot.inline is not None:
            mark = slot.inline
            watermarks.append(
                mark.model_copy(
                    update={
                        "id": new_id(),
                        "image_artifact_id": copier.copy_preset_asset(
                            sources.preset_assets[mark.image_artifact_id]
                        )
                        if mark.image_artifact_id
                        else None,
                        "font_artifact_id": copier.copy_preset_asset(
                            sources.preset_assets[mark.font_artifact_id]
                        )
                        if mark.font_artifact_id
                        else None,
                        "enabled": slot.enabled and mark.enabled,
                    }
                )
            )
        else:
            assert slot.library_id is not None
            watermarks.append(
                library_watermark(
                    copier, sources.watermark_items[slot.library_id], enabled=slot.enabled
                )
            )
    style = value.render_spec_defaults.subtitle_style
    if style.font_artifact_id is not None:
        font = copier.copy_preset_asset(sources.preset_assets[style.font_artifact_id])
        style = style.model_copy(update={"font_artifact_id": font})
    if sources.style_item is not None:
        style = library_style(copier, style, sources.style_item)
    return watermarks, style


# --- video-level actions (no render spec is written) -------------------------------------------


def _copier(
    db: Database,
    app_data_dir: Path,
    project: Project,
    source: SourceVideo,
    config: dict[str, object],
) -> LibraryCopier:
    return LibraryCopier(
        db,
        app_data_dir,
        project,
        producer_step="library_materialize",
        config=config,
        source_video_id=source.id,
    )


def _commit(db: Database, copier: LibraryCopier, *, preset: Preset | None = None) -> None:
    """Record the copies only while their preset and library revisions are still current."""
    with db.transaction() as tx:
        tx.after_commit(copier.mark_committed)
        if preset is not None:
            current = get_preset(tx.conn, preset.id)
            if current is None or current.revision != preset.revision:
                raise RevisionConflict(
                    current_revision=current.revision if current else preset.revision
                )
        verify_library_reads(tx.conn, copier.reads)
        for artifact in copier.artifacts:
            insert_artifact(tx, artifact)


def materialize_preset(
    db: Database,
    app_data_dir: Path,
    project: Project,
    source: SourceVideo,
    preset_id: str,
    *,
    expected_revision: int | None = None,
) -> MaterializePresetResponse:
    """Copy a preset's legacy assets and library items into the project, in one transaction."""
    with db.read() as conn:
        preset = get_preset(conn, preset_id)
        if preset is None:
            raise NotFound("Preset not found")
        if expected_revision is not None and preset.revision != expected_revision:
            raise RevisionConflict(current_revision=preset.revision)
        sources = load_preset_sources(conn, preset)
    with _copier(
        db, app_data_dir, project, source, {"preset_id": preset_id, "source_id": source.id}
    ) as copier:
        watermarks, style = expand_preset(preset, copier, sources)
        _commit(db, copier, preset=preset)
    return MaterializePresetResponse(
        watermarks=watermarks,
        subtitle_style=style,
        subtitle_style_font_library_id=(
            sources.style_item.id
            if sources.style_item is not None and sources.style_item.font_rel_path is not None
            else None
        ),
    )


def add_library_watermark(
    db: Database, app_data_dir: Path, project: Project, source: SourceVideo, library_id: str
) -> Watermark:
    """A new ``Watermark`` (new id each call) for the draft, with project copies of its files."""
    with db.read() as conn:
        item = get_watermark_item(conn, library_id)
    if item is None:
        raise NotFound("Library watermark not found")
    with _copier(db, app_data_dir, project, source, {"source_id": source.id}) as copier:
        watermark = library_watermark(copier, item)
        _commit(db, copier)
    return watermark


def apply_library_style(
    db: Database, app_data_dir: Path, project: Project, source: SourceVideo, library_id: str
) -> ApplyLibraryStyleResponse:
    """The video's saved style with the library style merged in, and the fields the style sets.

    Pure with respect to the render spec: the font is copied into the project, nothing is saved.
    ``overwrite_all`` does not change the result; the client decides which fields to keep.
    """
    with db.read() as conn:
        item = get_style_item(conn, library_id)
        spec = get_render_spec(conn, source.id)
    if item is None:
        raise NotFound("Library subtitle style not found")
    base = spec.value.subtitle_style if spec is not None else SubtitleStyle()
    with _copier(db, app_data_dir, project, source, {"source_id": source.id}) as copier:
        style = library_style(copier, base, item)
        _commit(db, copier)
    applied = list(LIBRARY_STYLE_FIELDS)
    if item.font_rel_path is not None:
        applied.append("font_artifact_id")
    return ApplyLibraryStyleResponse(style=style, applied_fields=applied)
