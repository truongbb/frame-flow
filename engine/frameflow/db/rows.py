"""Explicit JSON and boolean mapping shared by small SQL repositories."""

import json
import sqlite3
from collections.abc import Sequence
from typing import TYPE_CHECKING, TypeVar

from pydantic import BaseModel

if TYPE_CHECKING:
    from frameflow.db.connection import Transaction
M = TypeVar("M", bound=BaseModel)
JSON_FIELDS = {
    "extraction_defaults",
    "render_spec_defaults",
    "voice",
    "translation_profile",
    "fitting",
    "applied_preset",
    "localization_settings",
    "separation_artifact_ids",
    "region",
    "confidence_summary",
    "warnings",
    "value",
    "body",
    "fit",
    "watermark_slots",
    "placement",
}
# Field names that are JSON columns only on the named row models. ``style`` is a plain TEXT
# column elsewhere (``RecapScript.style``), and ``voice`` is JSON only on presets.
SCOPED_JSON_FIELDS = {"voice": {"Preset"}, "style": {"SubtitleStyleLibraryItem"}}
BOOL_FIELDS = {"voice_enabled", "is_active", "is_default"}


def is_json(name: str, model: type[BaseModel]) -> bool:
    scope = SCOPED_JSON_FIELDS.get(name)
    if scope is not None:
        return model.__name__ in scope
    return name in JSON_FIELDS


def column(name: str, model: type[BaseModel]) -> str:
    return name + "_json" if is_json(name, model) else name


def encode(model: BaseModel) -> dict[str, object]:
    values: dict[str, object] = {}
    for k, v in model.model_dump(mode="json").items():
        values[column(k, type(model))] = (
            json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if is_json(k, type(model)) and v is not None
            else int(v)
            if isinstance(v, bool)
            else v
        )
    return values


def decode[M: BaseModel](model: type[M], row: sqlite3.Row | None) -> M | None:
    if row is None:
        return None
    data: dict[str, object] = {}
    for name in model.model_fields:
        value = row[column(name, model)]
        if is_json(name, model) and value is not None:
            value = json.loads(value)
        if name in BOOL_FIELDS and value is not None:
            value = bool(value)
        data[name] = value
    return model.model_validate_json(json.dumps(data, allow_nan=False))


def insert[M: BaseModel](tx: "Transaction", table: str, model: M) -> M:
    data = encode(model)
    tx.conn.execute(
        f"INSERT INTO {table} ({','.join(data)}) VALUES ({','.join('?' for _ in data)})",
        tuple(data.values()),
    )
    return model


def update[M: BaseModel](tx: "Transaction", table: str, model: M, *, key: str = "id") -> M:
    data = encode(model)
    tx.conn.execute(
        f"UPDATE {table} SET {','.join(k + '=?' for k in data if k != key)} WHERE {key}=?",
        tuple(v for k, v in data.items() if k != key) + (data[key],),
    )
    return model


def get[M: BaseModel](
    conn: sqlite3.Connection, table: str, model: type[M], key: str, value: object
) -> M | None:
    return decode(model, conn.execute(f"SELECT * FROM {table} WHERE {key}=?", (value,)).fetchone())


def select[M: BaseModel](
    conn: sqlite3.Connection,
    table: str,
    model: type[M],
    where: str = "1",
    args: Sequence[object] = (),
    order: str = "rowid",
) -> list[M]:
    result = []
    for row in conn.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY {order}", args):
        item = decode(model, row)
        if item is not None:
            result.append(item)
    return result


JSON_FIELDS.update(
    {
        "settings",
        "scene_segments",
        "mix_config",
        "item_order",
        "transition_config",
        "result_state",
        "scene_map",
    }
)
