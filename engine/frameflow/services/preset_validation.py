"""Checks a preset value must pass before it is created or updated.

Moved unchanged from ``api/routes/presets.py`` (``_validate_asset_refs``), plus the library
reference check, so every path that writes a preset (the preset routes, ``presets/from-source``)
shares one validation.
"""

from sqlite3 import Connection

from frameflow.db.repositories.library_refs import validate_library_refs
from frameflow.db.repositories.presets import get_preset_asset
from frameflow.db.repositories.voices import get_voice
from frameflow.domain.preset import Preset, PresetValue
from frameflow.errors import ValidationFailed


def validate_preset_value(
    conn: Connection, value: PresetValue, previous: Preset | None = None
) -> None:
    """Raise ``ValidationFailed`` for unknown preset assets, voices or library items.

    ``previous`` is the stored preset on an update: a dangling voice id it already held does not
    block edits of other fields.
    """
    _validate_asset_refs(conn, value, previous)
    validate_library_refs(conn, value)


def _validate_asset_refs(
    conn: Connection, value: PresetValue, previous: Preset | None = None
) -> None:
    errors: dict[str, list[str]] = {}
    spec = value.render_spec_defaults
    font = spec.subtitle_style.font_artifact_id
    if font is not None:
        asset = get_preset_asset(conn, font)
        if asset is None or asset.kind != "font":
            errors["body.render_spec_defaults.subtitle_style.font_artifact_id"] = [
                "Unknown font asset"
            ]
    # Inline watermarks: the legacy list, and the inline slots of a preset saved with slots.
    inline_marks = [
        (f"body.render_spec_defaults.watermarks.{i}", mark)
        for i, mark in enumerate(spec.watermarks)
    ] + [
        (f"body.watermark_slots.{i}.inline", slot.inline)
        for i, slot in enumerate(value.watermark_slots or [])
        if slot.inline is not None
    ]
    for prefix, mark in inline_marks:
        if mark.font_artifact_id is not None:
            asset = get_preset_asset(conn, mark.font_artifact_id)
            if asset is None or asset.kind != "font":
                errors[f"{prefix}.font_artifact_id"] = ["Unknown font asset"]
        if mark.image_artifact_id is None:
            continue
        asset = get_preset_asset(conn, mark.image_artifact_id)
        if asset is None or asset.kind != "watermark":
            errors[f"{prefix}.image_artifact_id"] = ["Unknown watermark image"]
    if spec.audio.music_artifact_id is not None:
        # Added music is a project file, and a trim belongs to one video.
        errors["body.render_spec_defaults.audio.music_artifact_id"] = [
            "Presets cannot hold added music"
        ]
    if spec.transform.trim_start_ms or spec.transform.trim_end_ms is not None:
        errors["body.render_spec_defaults.transform"] = ["Presets cannot hold a trim"]
    voice = value.voice
    # A dangling id left by an earlier delete must not block edits of other fields.
    unchanged = (
        previous is not None and previous.voice.reference_asset_id == voice.reference_asset_id
    )
    if (
        voice.reference_asset_id is not None
        and not unchanged
        and get_voice(conn, voice.reference_asset_id) is None
    ):
        errors["body.voice.reference_asset_id"] = ["Unknown reference voice"]
    for name in ("reference_artifact_id", "reference_sha256", "reference_text"):
        if getattr(voice, name) is not None:
            # Project copies are made at batch intake; a preset names only its library asset.
            errors[f"body.voice.{name}"] = ["Set by batch intake; use reference_asset_id"]
    if errors:
        raise ValidationFailed("Unknown preset asset", field_errors=errors)
