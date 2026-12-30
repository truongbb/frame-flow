"""From a video's draft into the libraries or a new preset (design 7.6, 7.7).

Every function takes the draft *values* (a ``Watermark``, a ``SubtitleStyle`` or a ``PresetValue``)
and checks each artifact they name against the project, then copies the files into the library
folders. Each runs in one write transaction; the files it copied are removed when it fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from sqlite3 import Connection

from pydantic import ValidationError

from frameflow.api.schemas.library import (
    CreatedLibraryItem,
    PresetFromSourceRequest,
    PresetFromSourceResponse,
    StyleFromSourceRequest,
    SubtitleStyleLibraryView,
    WatermarkFromSourceRequest,
    WatermarkLibraryView,
)
from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.presets import insert_preset
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.subtitle_style_library import (
    find_same_content as find_same_style,
)
from frameflow.db.repositories.subtitle_style_library import (
    insert_style_item,
    style_name_taken,
)
from frameflow.db.repositories.watermark_library import (
    find_same_content as find_same_watermark,
)
from frameflow.db.repositories.watermark_library import (
    insert_watermark_item,
    watermark_name_taken,
)
from frameflow.domain.artifact import Artifact
from frameflow.domain.library import (
    FreePlacement,
    LibraryStyleValue,
    SubtitleStyleLibraryItem,
    WatermarkLibraryItem,
    WatermarkSlot,
)
from frameflow.domain.preset import Preset, PresetValue
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpecValue, SubtitleStyle, Watermark
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, ValidationFailed
from frameflow.services.editor.save import validate_render_spec_assets
from frameflow.services.library_files import (
    LibraryRoot,
    StoredLibraryFile,
    clean_library_name,
    copy_into_library,
    unique_library_name,
    validation_errors,
    verify_project_file,
)
from frameflow.services.preset_validation import validate_preset_value
from frameflow.services.subtitle_style_library import build_style_item, style_view
from frameflow.services.watermark_library import build_watermark_item, watermark_view


@dataclass
class _Run:
    """What one from-source call needs: the transaction, the project and the files it copied."""

    tx: Transaction
    app_data_dir: Path
    project: Project
    copied: list[StoredLibraryFile] = field(default_factory=list)
    created: list[CreatedLibraryItem] = field(default_factory=list)

    @property
    def conn(self) -> Connection:
        return self.tx.conn

    def source_file(self, artifact_id: str) -> tuple[Artifact, Path]:
        """The ready project artifact and its file, checked against the recorded hash."""
        artifact = get_artifact_for_project(self.conn, artifact_id, self.project.id)
        if artifact is None:
            raise NotFound("Artifact not found")
        path = verify_project_file(
            Path(self.project.root_path),
            artifact.path,
            sha256=artifact.sha256,
            size_bytes=artifact.size_bytes,
        )
        return artifact, path

    def copy(self, src: Path, root: LibraryRoot, item_id: str, sha256: str) -> StoredLibraryFile:
        stored = copy_into_library(self.app_data_dir, src, root, item_id, sha256=sha256)
        self.copied.append(stored)
        return stored


def _require_source(conn: Connection, project: Project, source_id: str) -> None:
    if get_source_video_for_project(conn, source_id, project.id) is None:
        raise NotFound("Video not found")


def _pending_path(root: str, suffix: str) -> str:
    return f"library/{root}/pending{suffix}"


def _watermark_item(
    run: _Run, mark: Watermark, base_name: str, created_by_preset_id: str | None
) -> tuple[WatermarkLibraryItem, bool]:
    """The library item for a draft watermark: a same-content item, or a new one with its files."""
    item_id = new_id()
    image = font = None
    if mark.image_artifact_id is not None:
        image = run.source_file(mark.image_artifact_id)
    if mark.font_artifact_id is not None:
        font = run.source_file(mark.font_artifact_id)

    def values(
        image_file: tuple[str, str, int] | None, font_file: tuple[str, str, int] | None, name: str
    ) -> dict[str, object]:
        return {
            "id": item_id,
            "name": name,
            "kind": mark.kind,
            "text": mark.text,
            "image_rel_path": image_file and image_file[0],
            "image_sha256": image_file and image_file[1],
            "image_size_bytes": image_file and image_file[2],
            "font_rel_path": font_file and font_file[0],
            "font_sha256": font_file and font_file[1],
            "font_size_bytes": font_file and font_file[2],
            "font_size_px": mark.font_size_px,
            "font_color": mark.font_color,
            "outline_color": mark.outline_color,
            "outline_px": mark.outline_px,
            "opacity": mark.opacity,
            "placement": (mark.placement or FreePlacement(rect=mark.rect)).model_dump(),
            "created_by_preset_id": created_by_preset_id,
            "created_at": run.tx.now_iso,
            "updated_at": run.tx.now_iso,
        }

    def pending(file: tuple[Artifact, Path] | None) -> tuple[str, str, int] | None:
        if file is None:
            return None
        artifact, path = file
        return _pending_path("watermarks", path.suffix), artifact.sha256, artifact.size_bytes

    probe = build_watermark_item(values(pending(image), pending(font), "probe"))
    existing = find_same_watermark(run.conn, probe)
    if existing is not None:
        return existing, False

    def stored(file: tuple[Artifact, Path] | None) -> tuple[str, str, int] | None:
        if file is None:
            return None
        artifact, path = file
        copied = run.copy(path, "watermarks", item_id, artifact.sha256)
        return copied.rel_path, copied.sha256, copied.size_bytes

    name = unique_library_name(base_name, lambda n: watermark_name_taken(run.conn, n))
    item = build_watermark_item(values(stored(image), stored(font), name))
    insert_watermark_item(run.tx, item)
    run.created.append(CreatedLibraryItem(kind="watermark", id=item.id, name=item.name))
    return item, True


def _style_item(
    run: _Run, style: SubtitleStyle, base_name: str, created_by_preset_id: str | None
) -> tuple[SubtitleStyleLibraryItem, bool]:
    """The library item for a draft subtitle style (presentation fields and font only)."""
    item_id = new_id()
    font = run.source_file(style.font_artifact_id) if style.font_artifact_id else None

    def values(font_file: tuple[str, str, int] | None, name: str) -> dict[str, object]:
        return {
            "id": item_id,
            "name": name,
            "style": LibraryStyleValue.from_style(style).model_dump(),
            "font_rel_path": font_file and font_file[0],
            "font_sha256": font_file and font_file[1],
            "font_size_bytes": font_file and font_file[2],
            "created_by_preset_id": created_by_preset_id,
            "created_at": run.tx.now_iso,
            "updated_at": run.tx.now_iso,
        }

    pending = (
        None
        if font is None
        else (_pending_path("styles", font[1].suffix), font[0].sha256, font[0].size_bytes)
    )
    existing = find_same_style(run.conn, build_style_item(values(pending, "probe")))
    if existing is not None:
        return existing, False
    stored = None
    if font is not None:
        copied = run.copy(font[1], "styles", item_id, font[0].sha256)
        stored = (copied.rel_path, copied.sha256, copied.size_bytes)
    name = unique_library_name(base_name, lambda n: style_name_taken(run.conn, n))
    item = build_style_item(values(stored, name))
    insert_style_item(run.tx, item)
    run.created.append(CreatedLibraryItem(kind="subtitle_style", id=item.id, name=item.name))
    return item, True


def watermark_from_source(
    db: Database, app_data_dir: Path, project: Project, body: WatermarkFromSourceRequest
) -> WatermarkLibraryView:
    """Save a draft watermark into the library; a same-content item is returned instead."""
    name = clean_library_name(body.name)
    copied: list[StoredLibraryFile] = []
    try:
        with db.transaction() as tx:
            run = _Run(tx, app_data_dir, project, copied)
            _require_source(tx.conn, project, body.source_id)
            validate_render_spec_assets(
                tx.conn, project_id=project.id, spec=RenderSpecValue(watermarks=[body.watermark])
            )
            item, _ = _watermark_item(run, body.watermark, name, None)
            return watermark_view(tx.conn, item)
    except BaseException:
        _discard(copied)
        raise


def style_from_source(
    db: Database, app_data_dir: Path, project: Project, body: StyleFromSourceRequest
) -> SubtitleStyleLibraryView:
    """Save a draft subtitle style into the library; a same-content item is returned instead."""
    name = clean_library_name(body.name)
    copied: list[StoredLibraryFile] = []
    try:
        with db.transaction() as tx:
            run = _Run(tx, app_data_dir, project, copied)
            _require_source(tx.conn, project, body.source_id)
            validate_render_spec_assets(
                tx.conn, project_id=project.id, spec=RenderSpecValue(subtitle_style=body.style)
            )
            item, _ = _style_item(run, body.style, name, None)
            return style_view(tx.conn, item)
    except BaseException:
        _discard(copied)
        raise


def preset_from_source(
    db: Database, app_data_dir: Path, project: Project, body: PresetFromSourceRequest
) -> PresetFromSourceResponse:
    """Create a preset from a draft: draft files become library items, in one transaction.

    Every draft watermark becomes a slot, in draft order: an image or a watermark with its own
    font a library slot, a plain text watermark an inline slot. The inline list is then cleared
    (the slots are the only source). A custom subtitle font becomes a library style.
    """
    preset_name = clean_library_name(body.name)
    preset_id = new_id()
    copied: list[StoredLibraryFile] = []
    try:
        with db.transaction() as tx:
            run = _Run(tx, app_data_dir, project, copied)
            _require_source(tx.conn, project, body.source_id)
            draft = body.preset
            spec = draft.render_spec_defaults
            validate_render_spec_assets(tx.conn, project_id=project.id, spec=spec)

            slots = _watermark_slots(run, draft, preset_name, preset_id)
            style = spec.subtitle_style
            style_id = draft.subtitle_style_id
            if style.font_artifact_id is not None:
                item, _ = _style_item(run, style, f"{preset_name} – kiểu chữ", preset_id)
                style_id = item.id
                style = style.model_copy(update={"font_artifact_id": None})

            value = _preset_value(
                draft,
                name=preset_name,
                spec=spec.model_copy(update={"watermarks": [], "subtitle_style": style}),
                slots=slots,
                style_id=style_id,
            )
            validate_preset_value(tx.conn, value)
            preset = insert_preset(
                tx,
                Preset(
                    **value.model_dump(),
                    id=preset_id,
                    revision=1,
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )
            return PresetFromSourceResponse(preset=preset, created_library_items=run.created)
    except BaseException:
        _discard(copied)
        raise


def _watermark_slots(
    run: _Run, draft: PresetValue, preset_name: str, preset_id: str
) -> list[WatermarkSlot]:
    if draft.watermark_slots is not None:
        # Already in slot form: nothing in the draft's (empty) inline list to convert.
        return list(draft.watermark_slots)
    slots: list[WatermarkSlot] = []
    for number, mark in enumerate(draft.render_spec_defaults.watermarks, start=1):
        if mark.kind == "image" or mark.font_artifact_id is not None:
            item, _ = _watermark_item(run, mark, f"{preset_name} – watermark {number}", preset_id)
            slots.append(
                WatermarkSlot(
                    slot_id=new_id(), source="library", library_id=item.id, enabled=mark.enabled
                )
            )
        else:
            slots.append(
                WatermarkSlot(slot_id=new_id(), source="inline", inline=mark, enabled=mark.enabled)
            )
    return slots


def _preset_value(
    draft: PresetValue,
    *,
    name: str,
    spec: RenderSpecValue,
    slots: list[WatermarkSlot],
    style_id: str | None,
) -> PresetValue:
    data = draft.model_dump()
    data.update(
        name=name,
        render_spec_defaults=spec.model_dump(),
        watermark_slots=[slot.model_dump() for slot in slots],
        subtitle_style_id=style_id,
    )
    try:
        return PresetValue.model_validate(data)
    except ValidationError as exc:
        raise ValidationFailed(
            "Invalid preset", field_errors=validation_errors(exc, "body.preset")
        ) from exc


def _discard(files: list[StoredLibraryFile]) -> None:
    for file in files:
        file.unlink()
