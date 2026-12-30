from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction

T = TypeVar("T")
from frameflow.db.rows import get, insert, select, update
from frameflow.errors import NotFound, RevisionConflict


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.library import effective_watermark_slots
from frameflow.domain.preset import Preset, PresetAsset, PresetValue


def insert_preset(tx: Transaction, preset: Preset) -> Preset:
    return insert(tx, "presets", preset)


def get_preset(conn: Connection, preset_id: str) -> Preset | None:
    return get(conn, "presets", Preset, "id", preset_id)


def list_presets(conn: Connection) -> list[Preset]:
    return select(conn, "presets", Preset)


def update_preset(
    tx: Transaction, preset_id: str, *, expected_revision: int, value: PresetValue
) -> Preset:
    old = require(get_preset(tx.conn, preset_id))
    if old.revision != expected_revision:
        raise RevisionConflict(current_revision=old.revision)
    result = Preset(
        **value.model_dump(),
        id=preset_id,
        revision=old.revision + 1,
        created_at=old.created_at,
        updated_at=tx.now_iso,
    )
    return update(tx, "presets", result)


def preset_asset_refs(preset: Preset) -> set[str]:
    """Preset asset ids the preset points at: its subtitle font and every inline watermark.

    Inline watermarks are the legacy list or, for a preset saved with slots, the inline slots
    (``effective_watermark_slots``); library slots point at library rows, not preset assets.
    """
    marks = [s.inline for s in effective_watermark_slots(preset) if s.inline is not None]
    return {
        x
        for x in [preset.render_spec_defaults.subtitle_style.font_artifact_id]
        + [w.image_artifact_id for w in marks]
        + [w.font_artifact_id for w in marks]
        if x
    }


def preset_asset_referenced(
    conn: Connection, asset_id: str, *, excluding_preset_id: str | None = None
) -> bool:
    return any(
        p.id != excluding_preset_id and asset_id in preset_asset_refs(p) for p in list_presets(conn)
    )


def delete_preset(tx: Transaction, preset_id: str) -> list[PresetAsset]:
    preset = require(get_preset(tx.conn, preset_id))
    assets = select(tx.conn, "preset_assets", PresetAsset)
    candidates = {
        a.id: a
        for a in assets
        if a.owner_preset_id == preset_id or a.id in preset_asset_refs(preset)
    }
    freed = [
        a
        for a in candidates.values()
        if not preset_asset_referenced(tx.conn, a.id, excluding_preset_id=preset_id)
    ]
    tx.conn.execute("DELETE FROM presets WHERE id=?", (preset_id,))
    for a in freed:
        tx.conn.execute("DELETE FROM preset_assets WHERE id=?", (a.id,))
    return freed


def insert_preset_asset(tx: Transaction, asset: PresetAsset) -> PresetAsset:
    return insert(tx, "preset_assets", asset)


def get_preset_asset(conn: Connection, asset_id: str) -> PresetAsset | None:
    return get(conn, "preset_assets", PresetAsset, "id", asset_id)


def list_preset_assets(conn: Connection, owner_preset_id: str) -> list[PresetAsset]:
    return select(conn, "preset_assets", PresetAsset, "owner_preset_id=?", (owner_preset_id,))
