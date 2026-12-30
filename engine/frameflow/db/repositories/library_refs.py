"""Checks that a preset's library references point at existing library rows."""

from sqlite3 import Connection

from frameflow.db.repositories.subtitle_style_library import get_style_item
from frameflow.db.repositories.watermark_library import get_watermark_item
from frameflow.domain.preset import PresetValue
from frameflow.errors import ValidationFailed


def library_ref_errors(conn: Connection, value: PresetValue) -> dict[str, list[str]]:
    """Field errors (``body.``-prefixed paths) for each unknown library id in ``value``."""
    errors: dict[str, list[str]] = {}
    for i, slot in enumerate(value.watermark_slots or []):
        if slot.library_id is not None and get_watermark_item(conn, slot.library_id) is None:
            errors[f"body.watermark_slots.{i}.library_id"] = ["Unknown library watermark"]
    if (
        value.subtitle_style_id is not None
        and get_style_item(conn, value.subtitle_style_id) is None
    ):
        errors["body.subtitle_style_id"] = ["Unknown library subtitle style"]
    return errors


def validate_library_refs(conn: Connection, value: PresetValue) -> None:
    """Raise ``ValidationFailed`` unless every ``library_id`` and ``subtitle_style_id`` exists."""
    errors = library_ref_errors(conn, value)
    if errors:
        raise ValidationFailed("Unknown library item", field_errors=errors)
