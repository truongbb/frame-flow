"""The app-wide watermark library: create, edit, delete and serve library watermarks (design 7.1)."""

from __future__ import annotations

from pathlib import Path
from sqlite3 import Connection
from typing import BinaryIO, Literal

from pydantic import ValidationError

from frameflow.api.schemas.library import (
    WatermarkLibraryCreate,
    WatermarkLibraryUpdate,
    WatermarkLibraryView,
)
from frameflow.db.connection import Database
from frameflow.db.repositories.presets import list_presets
from frameflow.db.repositories.watermark_library import (
    delete_watermark_item,
    get_watermark_item,
    insert_watermark_item,
    list_watermark_items,
    presets_using_watermark,
    update_watermark_item,
    watermark_name_taken,
)
from frameflow.domain.library import WatermarkLibraryItem, effective_watermark_slots
from frameflow.domain.types import new_id
from frameflow.errors import (
    LibraryItemInUse,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.services.library_files import (
    StoredLibraryFile,
    clean_library_name,
    library_file_to_serve,
    remove_library_file,
    store_library_upload,
    validation_errors,
)

Part = Literal["image", "font"]


def _view(item: WatermarkLibraryItem, used_by: list[str]) -> WatermarkLibraryView:
    return WatermarkLibraryView(
        id=item.id,
        name=item.name,
        kind=item.kind,
        text=item.text,
        image_sha256=item.image_sha256,
        font_sha256=item.font_sha256,
        font_size_px=item.font_size_px,
        font_color=item.font_color,
        outline_color=item.outline_color,
        outline_px=item.outline_px,
        opacity=item.opacity,
        placement=item.placement,
        used_by=used_by,
        created_by_preset_id=item.created_by_preset_id,
        revision=item.revision,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def watermark_view(conn: Connection, item: WatermarkLibraryItem) -> WatermarkLibraryView:
    return _view(item, [p.name for p in presets_using_watermark(conn, item.id)])


def watermark_views(conn: Connection) -> list[WatermarkLibraryView]:
    """Every library watermark with the names of the presets that use it (one pass over presets)."""
    names: dict[str, list[str]] = {}
    for preset in list_presets(conn):
        for slot in effective_watermark_slots(preset):
            if slot.library_id is not None:
                names.setdefault(slot.library_id, []).append(preset.name)
    return [_view(item, names.get(item.id, [])) for item in list_watermark_items(conn)]


def get_watermark_view(conn: Connection, item_id: str) -> WatermarkLibraryView:
    return watermark_view(conn, _require_item(conn, item_id))


def _require_item(conn: Connection, item_id: str) -> WatermarkLibraryItem:
    item = get_watermark_item(conn, item_id)
    if item is None:
        raise NotFound("Library watermark not found")
    return item


def build_watermark_item(values: dict[str, object]) -> WatermarkLibraryItem:
    """Validate a library row, turning a domain error into ``ValidationFailed``."""
    try:
        return WatermarkLibraryItem.model_validate(values)
    except ValidationError as exc:
        raise ValidationFailed(
            "Invalid library watermark", field_errors=validation_errors(exc)
        ) from exc


def _refuse(field: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, field_errors={field: [message]})


def _check_upload_kinds(kind: str, image: object, font: object) -> None:
    if kind == "text" and image is not None:
        raise _refuse("image", "A text watermark takes no image")
    if kind == "image" and font is not None:
        raise _refuse("font", "An image watermark takes no font")


def _free_name(conn: Connection, name: str, exclude_id: str | None = None) -> str:
    if watermark_name_taken(conn, name, exclude_id=exclude_id):
        raise _refuse("name", "A library watermark with this name already exists")
    return name


def create_watermark_library_item(
    db: Database,
    app_data_dir: Path,
    data: WatermarkLibraryCreate,
    image: BinaryIO | None,
    font: BinaryIO | None,
) -> WatermarkLibraryView:
    name = clean_library_name(data.name)
    _check_upload_kinds(data.kind, image, font)
    if data.kind == "image" and image is None:
        raise _refuse("image", "An image watermark needs its image file")
    item_id = new_id()
    stored: list[StoredLibraryFile] = []
    try:
        image_file = font_file = None
        if image is not None:
            image_file = store_library_upload(
                app_data_dir, image, "watermark", "watermarks", item_id
            )
            stored.append(image_file)
        if font is not None:
            font_file = store_library_upload(app_data_dir, font, "font", "watermarks", item_id)
            stored.append(font_file)
        with db.transaction() as tx:
            item = build_watermark_item(
                {
                    **data.model_dump(),
                    "id": item_id,
                    "name": _free_name(tx.conn, name),
                    "image_rel_path": image_file and image_file.rel_path,
                    "image_sha256": image_file and image_file.sha256,
                    "image_size_bytes": image_file and image_file.size_bytes,
                    "font_rel_path": font_file and font_file.rel_path,
                    "font_sha256": font_file and font_file.sha256,
                    "font_size_bytes": font_file and font_file.size_bytes,
                    "created_at": tx.now_iso,
                    "updated_at": tx.now_iso,
                }
            )
            return _view(insert_watermark_item(tx, item), [])
    except BaseException:
        for file in stored:
            file.unlink()
        raise


def update_watermark_library_item(
    db: Database,
    app_data_dir: Path,
    item_id: str,
    data: WatermarkLibraryUpdate,
    image: BinaryIO | None,
    font: BinaryIO | None,
) -> WatermarkLibraryView:
    """Edit an item. A file sent is stored under a new name; the replaced file goes after commit."""
    name = clean_library_name(data.name)
    _check_upload_kinds(data.kind, image, font)
    stored: list[StoredLibraryFile] = []
    try:
        image_file = font_file = None
        if image is not None:
            image_file = store_library_upload(
                app_data_dir, image, "watermark", "watermarks", item_id
            )
            stored.append(image_file)
        if font is not None:
            font_file = store_library_upload(app_data_dir, font, "font", "watermarks", item_id)
            stored.append(font_file)
        with db.transaction() as tx:
            old = _require_item(tx.conn, item_id)
            if old.revision != data.expected_revision:
                raise RevisionConflict(current_revision=old.revision)
            fields = data.model_dump(exclude={"expected_revision", "clear_font"})
            fields["name"] = _free_name(tx.conn, name, exclude_id=item_id)
            files = _file_fields(old, data, image_file, font_file)
            item = build_watermark_item({**old.model_dump(), **fields, **files})
            result = update_watermark_item(tx, item, expected_revision=data.expected_revision)
            dropped = [
                (old.image_rel_path, old.image_rel_path != result.image_rel_path),
                (old.font_rel_path, old.font_rel_path != result.font_rel_path),
            ]
            gone = [rel for rel, changed in dropped if changed]

            def unlink_replaced() -> None:
                for rel in gone:
                    remove_library_file(app_data_dir, rel, "watermarks")

            tx.after_commit(unlink_replaced)
            return watermark_view(tx.conn, result)
    except BaseException:
        for file in stored:
            file.unlink()
        raise


FileColumns = tuple[str | None, str | None, int | None]
NO_FILE: FileColumns = (None, None, None)


def _columns(file: StoredLibraryFile) -> FileColumns:
    return file.rel_path, file.sha256, file.size_bytes


def _file_fields(
    old: WatermarkLibraryItem,
    data: WatermarkLibraryUpdate,
    image_file: StoredLibraryFile | None,
    font_file: StoredLibraryFile | None,
) -> dict[str, object]:
    """The image and font columns after the edit: a new file, the kept one, or none."""
    font: FileColumns
    if data.kind == "image":
        if image_file is not None:
            image = _columns(image_file)
        elif old.image_rel_path is not None:
            image = (old.image_rel_path, old.image_sha256, old.image_size_bytes)
        else:
            raise _refuse("image", "An image watermark needs its image file")
        font = NO_FILE
    else:
        image = NO_FILE
        if font_file is not None:
            font = _columns(font_file)
        elif data.clear_font:
            font = NO_FILE
        else:
            font = (old.font_rel_path, old.font_sha256, old.font_size_bytes)
    return {
        "image_rel_path": image[0],
        "image_sha256": image[1],
        "image_size_bytes": image[2],
        "font_rel_path": font[0],
        "font_sha256": font[1],
        "font_size_bytes": font[2],
    }


def delete_watermark_library_item(db: Database, app_data_dir: Path, item_id: str) -> None:
    """Delete an item no preset uses; the in-use check runs in the delete's own transaction."""
    with db.transaction() as tx:
        _require_item(tx.conn, item_id)
        using = presets_using_watermark(tx.conn, item_id)
        if using:
            raise LibraryItemInUse(presets=[p.name for p in using])
        item = delete_watermark_item(tx, item_id)

        def unlink_files() -> None:
            remove_library_file(app_data_dir, item.image_rel_path, "watermarks")
            remove_library_file(app_data_dir, item.font_rel_path, "watermarks")

        tx.after_commit(unlink_files)


def watermark_file_to_serve(
    conn: Connection, app_data_dir: Path, item_id: str, part: Part
) -> tuple[Path, str, str]:
    """The item's image or font as ``(path, media type, sha256)``; 404 when it has none."""
    item = _require_item(conn, item_id)
    if part == "image":
        rel, sha, size = item.image_rel_path, item.image_sha256, item.image_size_bytes
    else:
        rel, sha, size = item.font_rel_path, item.font_sha256, item.font_size_bytes
    if rel is None or sha is None or size is None:
        raise NotFound(f"The library watermark has no {part} file")
    path, media_type = library_file_to_serve(
        app_data_dir, rel, "watermarks", size_bytes=size, what=part
    )
    return path, media_type, sha
