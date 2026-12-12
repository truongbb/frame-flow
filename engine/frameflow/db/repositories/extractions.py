from sqlite3 import Connection
from typing import TypeVar

from frameflow.db.connection import Transaction
from frameflow.domain.enums import (
    ExtractionStatus,
)

T = TypeVar("T")
from frameflow.db.rows import decode, get, insert, select, update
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


def get_extraction_by_job(conn: Connection, job_id: str) -> Extraction | None:
    return decode(
        Extraction,
        conn.execute(
            "SELECT * FROM extractions WHERE job_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
            (job_id,),
        ).fetchone(),
    )


def list_extractions(conn: Connection, source_video_id: str) -> list[Extraction]:
    """Newest first."""
    return select(
        conn,
        "extractions",
        Extraction,
        "source_video_id=?",
        (source_video_id,),
        "created_at DESC, id DESC",
    )


def set_extraction_running(
    tx: Transaction, extraction_id: str, *, model_name: str | None, model_version: str | None
) -> Extraction:
    old = require(get_extraction(tx.conn, extraction_id))
    return update(
        tx,
        "extractions",
        old.model_copy(
            update={
                "status": ExtractionStatus.running,
                "model_name": model_name,
                "model_version": model_version,
                "error_code": None,
            }
        ),
    )


def fail_extraction(
    tx: Transaction, extraction_id: str, *, error_code: str, only_if_running: bool = False
) -> Extraction | None:
    old = require(get_extraction(tx.conn, extraction_id))
    if only_if_running and old.status != ExtractionStatus.running:
        return None
    return update(
        tx,
        "extractions",
        old.model_copy(update={"status": ExtractionStatus.failed, "error_code": error_code}),
    )


def mark_interrupted_extractions(tx: Transaction) -> list[str]:
    """running -> failed/SIDECAR_INTERRUPTED; returns the IDs that changed."""
    ids = [r[0] for r in tx.conn.execute("SELECT id FROM extractions WHERE status='running'")]
    if ids:
        tx.conn.execute(
            f"UPDATE extractions SET status='failed', error_code='SIDECAR_INTERRUPTED' "
            f"WHERE id IN ({','.join('?' for _ in ids)})",
            ids,
        )
    return ids


def get_pending_extraction(conn: Connection, source_video_id: str) -> Extraction | None:
    """The newest inactive extraction whose job waits for the user's activation review."""
    return decode(
        Extraction,
        conn.execute(
            "SELECT e.* FROM extractions e "
            "JOIN source_videos s ON s.id=e.source_video_id "
            "JOIN jobs j ON j.id=e.job_id "
            "WHERE e.source_video_id=? AND e.status IN ('complete','no_content') "
            "AND (s.active_extraction_id IS NULL OR e.id<>s.active_extraction_id) "
            "AND j.state='waiting_review' "
            "AND j.error_code IN ('EXTRACTION_REPLACEMENT_PENDING','EXTRACTION_NO_CONTENT') "
            "ORDER BY e.created_at DESC, e.id DESC LIMIT 1",
            (source_video_id,),
        ).fetchone(),
    )
