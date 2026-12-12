from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    ExtractionStatus,
)

T = TypeVar("T")
from frameflow.db.rows import get, insert, update
from frameflow.errors import NotFound, RevisionConflict


def require[T](value: T | None) -> T:
    if value is None:
        raise NotFound("Row not found")
    return value


from frameflow.domain.extraction import Extraction, ExtractionConfig


def upsert_extraction_config(
    tx: Transaction, config: ExtractionConfig, *, expected_revision: int | None
) -> ExtractionConfig:
    old = get_extraction_config(tx.conn, config.source_video_id)
    if old is None:
        if expected_revision is not None:
            raise NotFound("Extraction config not found")
        if config.revision != 1:
            raise ValueError("Initial config revision must be 1")
        return insert(tx, "extraction_configs", config)
    if expected_revision != old.revision:
        raise RevisionConflict(current_revision=old.revision)
    if config.revision != old.revision + 1:
        raise ValueError("Config revision must advance once")
    return update(
        tx,
        "extraction_configs",
        config.model_copy(update={"updated_at": tx.now_iso}),
        key="source_video_id",
    )


def set_extraction_config_source_hash(
    tx: Transaction, source_video_id: str, source_hash: str
) -> ExtractionConfig | None:
    """Fill a NULL source hash once, without bumping the config revision."""
    old = get_extraction_config(tx.conn, source_video_id)
    if old is None:
        return None
    if old.source_hash == source_hash:
        return old
    if old.source_hash is not None:
        raise ValueError("Extraction config already pins a different source hash")
    tx.conn.execute(
        "UPDATE extraction_configs SET source_hash=? WHERE source_video_id=? AND source_hash IS NULL",
        (source_hash, source_video_id),
    )
    return require(get_extraction_config(tx.conn, source_video_id))


def get_extraction_config(conn: Connection, source_video_id: str) -> ExtractionConfig | None:
    return get(conn, "extraction_configs", ExtractionConfig, "source_video_id", source_video_id)


def insert_extraction(tx: Transaction, extraction: Extraction) -> Extraction:
    return insert(tx, "extractions", extraction)


def get_extraction(conn: Connection, extraction_id: str) -> Extraction | None:
    return get(conn, "extractions", Extraction, "id", extraction_id)


def update_extraction_result(
    tx: Transaction,
    extraction_id: str,
    *,
    status: ExtractionStatus,
    result_artifact_id: str | None,
    error_code: str | None,
    confidence_summary: dict[str, object],
    warnings: list[str],
    model_name: str | None,
    model_version: str | None,
) -> Extraction:
    old = require(get_extraction(tx.conn, extraction_id))
    data = {
        k: v
        for k, v in locals().items()
        if k
        in (
            "status",
            "result_artifact_id",
            "error_code",
            "confidence_summary",
            "warnings",
            "model_name",
            "model_version",
        )
    }
    return update(tx, "extractions", Extraction.model_validate({**old.model_dump(), **data}))
