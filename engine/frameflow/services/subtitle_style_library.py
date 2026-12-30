"""The app-wide subtitle style library: create, edit, delete and serve library styles (design 7.1)."""

from __future__ import annotations

from pathlib import Path
from sqlite3 import Connection
from typing import BinaryIO

from pydantic import ValidationError

from frameflow.api.schemas.library import (
    SubtitleStyleLibraryCreate,
    SubtitleStyleLibraryUpdate,
    SubtitleStyleLibraryView,
)
from frameflow.db.connection import Database
from frameflow.db.repositories.presets import list_presets
from frameflow.db.repositories.subtitle_style_library import (
    delete_style_item,
    get_style_item,
    insert_style_item,
    list_style_items,
    presets_using_style,
    style_name_taken,
    update_style_item,
)
from frameflow.domain.library import SubtitleStyleLibraryItem
from frameflow.domain.types import new_id
from frameflow.errors import LibraryItemInUse, NotFound, RevisionConflict, ValidationFailed
from frameflow.services.library_files import (
    StoredLibraryFile,
    clean_library_name,
    library_file_to_serve,
    remove_library_file,
    store_library_upload,
    validation_errors,
)


def _view(item: SubtitleStyleLibraryItem, used_by: list[str]) -> SubtitleStyleLibraryView:
    return SubtitleStyleLibraryView(
        id=item.id,
        name=item.name,
        style=item.style,
        font_sha256=item.font_sha256,
        used_by=used_by,
        created_by_preset_id=item.created_by_preset_id,
        revision=item.revision,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def style_view(conn: Connection, item: SubtitleStyleLibraryItem) -> SubtitleStyleLibraryView:
    return _view(item, [p.name for p in presets_using_style(conn, item.id)])


def style_views(conn: Connection) -> list[SubtitleStyleLibraryView]:
    """Every library style with the names of the presets that use it (one pass over presets)."""
    names: dict[str, list[str]] = {}
    for preset in list_presets(conn):
        if preset.subtitle_style_id is not None:
            names.setdefault(preset.subtitle_style_id, []).append(preset.name)
    return [_view(item, names.get(item.id, [])) for item in list_style_items(conn)]


def _require_item(conn: Connection, item_id: str) -> SubtitleStyleLibraryItem:
    item = get_style_item(conn, item_id)
    if item is None:
        raise NotFound("Library subtitle style not found")
    return item


def get_style_view(conn: Connection, item_id: str) -> SubtitleStyleLibraryView:
    return style_view(conn, _require_item(conn, item_id))


def build_style_item(values: dict[str, object]) -> SubtitleStyleLibraryItem:
    """Validate a library row, turning a domain error into ``ValidationFailed``."""
    try:
        return SubtitleStyleLibraryItem.model_validate(values)
    except ValidationError as exc:
        raise ValidationFailed(
            "Invalid library subtitle style", field_errors=validation_errors(exc)
        ) from exc


def _free_name(conn: Connection, name: str, exclude_id: str | None = None) -> str:
    if style_name_taken(conn, name, exclude_id=exclude_id):
        message = "A library subtitle style with this name already exists"
        raise ValidationFailed(message, field_errors={"name": [message]})
    return name


def create_style_library_item(
    db: Database, app_data_dir: Path, data: SubtitleStyleLibraryCreate, font: BinaryIO | None
) -> SubtitleStyleLibraryView:
    name = clean_library_name(data.name)
    item_id = new_id()
    stored: StoredLibraryFile | None = None
    try:
        if font is not None:
            stored = store_library_upload(app_data_dir, font, "font", "styles", item_id)
        with db.transaction() as tx:
            item = build_style_item(
                {
                    "id": item_id,
                    "name": _free_name(tx.conn, name),
                    "style": data.style.model_dump(),
                    "font_rel_path": stored and stored.rel_path,
                    "font_sha256": stored and stored.sha256,
                    "font_size_bytes": stored and stored.size_bytes,
                    "created_at": tx.now_iso,
                    "updated_at": tx.now_iso,
                }
            )
            return _view(insert_style_item(tx, item), [])
    except BaseException:
        if stored is not None:
            stored.unlink()
        raise


def update_style_library_item(
    db: Database,
    app_data_dir: Path,
    item_id: str,
    data: SubtitleStyleLibraryUpdate,
    font: BinaryIO | None,
) -> SubtitleStyleLibraryView:
    """Edit a style. A font sent is stored under a new name; the replaced font goes after commit."""
    name = clean_library_name(data.name)
    stored: StoredLibraryFile | None = None
    try:
        if font is not None:
            stored = store_library_upload(app_data_dir, font, "font", "styles", item_id)
        with db.transaction() as tx:
            old = _require_item(tx.conn, item_id)
            if old.revision != data.expected_revision:
                raise RevisionConflict(current_revision=old.revision)
            if stored is not None:
                font_cols: tuple[str | None, str | None, int | None] = (
                    stored.rel_path,
                    stored.sha256,
                    stored.size_bytes,
                )
            elif data.clear_font:
                font_cols = (None, None, None)
            else:
                font_cols = (old.font_rel_path, old.font_sha256, old.font_size_bytes)
            item = build_style_item(
                {
                    **old.model_dump(),
                    "name": _free_name(tx.conn, name, exclude_id=item_id),
                    "style": data.style.model_dump(),
                    "font_rel_path": font_cols[0],
                    "font_sha256": font_cols[1],
                    "font_size_bytes": font_cols[2],
                }
            )
            result = update_style_item(tx, item, expected_revision=data.expected_revision)
            if old.font_rel_path != result.font_rel_path:
                old_font = old.font_rel_path
                tx.after_commit(lambda: remove_library_file(app_data_dir, old_font, "styles"))
            return style_view(tx.conn, result)
    except BaseException:
        if stored is not None:
            stored.unlink()
        raise


def delete_style_library_item(db: Database, app_data_dir: Path, item_id: str) -> None:
    """Delete a style no preset uses; the in-use check runs in the delete's own transaction."""
    with db.transaction() as tx:
        _require_item(tx.conn, item_id)
        using = presets_using_style(tx.conn, item_id)
        if using:
            raise LibraryItemInUse(presets=[p.name for p in using])
        item = delete_style_item(tx, item_id)
        tx.after_commit(lambda: remove_library_file(app_data_dir, item.font_rel_path, "styles"))


def style_font_to_serve(
    conn: Connection, app_data_dir: Path, item_id: str
) -> tuple[Path, str, str]:
    """The style's own font as ``(path, media type, sha256)``; 404 when it uses a bundled font."""
    item = _require_item(conn, item_id)
    rel, sha, size = item.font_rel_path, item.font_sha256, item.font_size_bytes
    if rel is None or sha is None or size is None:
        raise NotFound("The library subtitle style uses a bundled font")
    path, media_type = library_file_to_serve(
        app_data_dir, rel, "styles", size_bytes=size, what="font"
    )
    return path, media_type, sha
