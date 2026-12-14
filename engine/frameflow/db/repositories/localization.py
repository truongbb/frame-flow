"""M4 localization persistence: provider settings, translation cache, run checkpoints."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence

from frameflow.db.connection import Transaction
from frameflow.db.rows import decode
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import canonical_json, sha256_json
from frameflow.domain.job import Job
from frameflow.domain.localization import (
    LEGACY_PROVIDER_PLACEHOLDER,
    ProviderConfig,
    ProviderRole,
    default_provider_id,
)
from frameflow.domain.provider import ProviderRequest
from frameflow.errors import StaleResult

# --- provider settings -----------------------------------------------------------------


def _config(row: sqlite3.Row) -> ProviderConfig:
    return ProviderConfig(
        provider_id=row["provider_id"],
        role=row["role"],
        adapter=row["adapter"],
        model=row["model"],
        options=json.loads(row["options_json"]),
        updated_at=row["updated_at"],
    )


def list_provider_configs(conn: sqlite3.Connection) -> list[ProviderConfig]:
    return [
        _config(r) for r in conn.execute("SELECT * FROM provider_settings ORDER BY provider_id")
    ]


def get_provider_config(conn: sqlite3.Connection, provider_id: str) -> ProviderConfig | None:
    row = conn.execute(
        "SELECT * FROM provider_settings WHERE provider_id=?", (provider_id,)
    ).fetchone()
    return _config(row) if row else None


def effective_provider_id(conn: sqlite3.Connection, stored_id: str, role: ProviderRole) -> str:
    """The only mapping from a stored provider ID to a provider row ID (R3).

    A stored ``"local"`` that matches no provider row is the pre-local placeholder and resolves
    to the seeded default for the role; a real row named ``local`` is used as is; any other ID
    is returned unchanged.
    """
    if stored_id == LEGACY_PROVIDER_PLACEHOLDER and get_provider_config(conn, stored_id) is None:
        return default_provider_id(role)
    return stored_id


def get_effective_provider_config(
    conn: sqlite3.Connection, stored_id: str, role: ProviderRole
) -> ProviderConfig | None:
    return get_provider_config(conn, effective_provider_id(conn, stored_id, role))


def insert_provider_config_if_missing(tx: Transaction, config: ProviderConfig) -> bool:
    """Seed one row by ID; an existing row (any adapter) is never touched."""
    cursor = tx.conn.execute(
        "INSERT OR IGNORE INTO provider_settings(provider_id,role,adapter,model,options_json,"
        "updated_at) VALUES(?,?,?,?,?,?)",
        (
            config.provider_id,
            str(config.role),
            config.adapter,
            config.model,
            canonical_json(config.options).decode("utf-8"),
            config.updated_at,
        ),
    )
    return cursor.rowcount == 1


def replace_provider_configs(tx: Transaction, configs: Sequence[ProviderConfig]) -> list[str]:
    """Full replacement; returns the provider_ids that were removed."""
    keep = {c.provider_id for c in configs}
    existing = [r[0] for r in tx.conn.execute("SELECT provider_id FROM provider_settings")]
    removed = sorted(p for p in existing if p not in keep)
    tx.conn.executemany(
        "DELETE FROM provider_settings WHERE provider_id=?", [(p,) for p in removed]
    )
    for c in configs:
        tx.conn.execute(
            "INSERT INTO provider_settings(provider_id,role,adapter,model,options_json,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(provider_id) DO UPDATE SET role=excluded.role,"
            "adapter=excluded.adapter,model=excluded.model,options_json=excluded.options_json,"
            "updated_at=excluded.updated_at",
            (
                c.provider_id,
                str(c.role),
                c.adapter,
                c.model,
                canonical_json(c.options).decode("utf-8"),
                c.updated_at,
            ),
        )
    return removed


def delete_spend_limit(tx: Transaction, provider: str) -> None:
    tx.conn.execute("DELETE FROM spend_limits WHERE provider=?", (provider,))


# --- translation cache -----------------------------------------------------------------


def put_translation_cache(
    tx: Transaction,
    request_hash: str,
    results: Mapping[str, str],
    *,
    provider_request_id: str | None,
    artifact_id: str | None,
) -> None:
    tx.conn.executemany(
        "INSERT OR IGNORE INTO translation_cache(request_hash,segment_id,translated_text,"
        "provider_request_id,artifact_id,created_at) VALUES(?,?,?,?,?,?)",
        [
            (request_hash, sid, text, provider_request_id, artifact_id, tx.now_iso)
            for sid, text in results.items()
        ],
    )


def get_translation_cache(conn: sqlite3.Connection, request_hash: str) -> dict[str, str]:
    return {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT segment_id,translated_text FROM translation_cache WHERE request_hash=?",
            (request_hash,),
        )
    }


# --- artifact lookups ------------------------------------------------------------------


def find_ready_artifact(
    conn: sqlite3.Connection, project_id: str, *, producer_step: str, producer_config_hash: str
) -> Artifact | None:
    """Newest ready artifact produced by this step for this cache key."""
    return decode(
        Artifact,
        conn.execute(
            "SELECT * FROM artifacts WHERE project_id=? AND producer_step=? "
            "AND producer_config_hash=? AND status='ready' ORDER BY created_at DESC, id DESC "
            "LIMIT 1",
            (project_id, producer_step, producer_config_hash),
        ).fetchone(),
    )


def find_voice_artifact(
    conn: sqlite3.Connection, *, segment_id: str, input_hash: str, config_hash: str
) -> VoiceArtifact | None:
    """Newest voice artifact (any status) for this segment and raw/fit keys."""
    return decode(
        VoiceArtifact,
        conn.execute(
            "SELECT * FROM voice_artifacts WHERE segment_id=? AND input_hash=? AND config_hash=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (segment_id, input_hash, config_hash),
        ).fetchone(),
    )


# --- run checkpoints (R30) -------------------------------------------------------------


def get_localization_run(conn: sqlite3.Connection, job_id: str) -> dict[str, object] | None:
    row = conn.execute(
        "SELECT resolved_json FROM localization_runs WHERE job_id=?", (job_id,)
    ).fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    assert isinstance(value, dict)
    return value


def get_or_create_localization_run(
    tx: Transaction, *, job_id: str, resolved: dict[str, object]
) -> dict[str, object]:
    """Insert once; an existing record always wins and is never rewritten on retry."""
    existing = get_localization_run(tx.conn, job_id)
    if existing is not None:
        return existing
    tx.conn.execute(
        "INSERT INTO localization_runs(job_id,resolved_json,resolved_hash,created_at) "
        "VALUES(?,?,?,?)",
        (job_id, canonical_json(resolved).decode("utf-8"), sha256_json(resolved), tx.now_iso),
    )
    stored = get_localization_run(tx.conn, job_id)
    assert stored is not None
    return stored


def get_localization_promotion(
    conn: sqlite3.Connection, *, job_id: str, result_key: str
) -> dict[str, object] | None:
    row = conn.execute(
        "SELECT outcome_json FROM localization_promotions WHERE job_id=? AND result_key=?",
        (job_id, result_key),
    ).fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    assert isinstance(value, dict)
    return value


def put_localization_promotion(
    tx: Transaction, *, job_id: str, result_key: str, outcome: dict[str, object]
) -> None:
    """Insert once in the promoting transaction; only an identical retry is accepted."""
    data = canonical_json(outcome).decode("utf-8")
    existing = get_localization_promotion(tx.conn, job_id=job_id, result_key=result_key)
    if existing is not None:
        if canonical_json(existing).decode("utf-8") != data:
            raise StaleResult("A different result was already promoted for this job")
        return
    tx.conn.execute(
        "INSERT INTO localization_promotions(job_id,result_key,outcome_json,promoted_at) "
        "VALUES(?,?,?,?)",
        (job_id, result_key, data, tx.now_iso),
    )


# --- currency and unresolved paid requests ---------------------------------------------


def segment_is_current(
    conn: sqlite3.Connection, segment_id: str, expected_content_hash: str
) -> bool:
    row = conn.execute(
        "SELECT s.content_hash FROM segments s JOIN source_videos v ON v.id=s.source_video_id "
        "WHERE s.id=? AND s.deleted_at IS NULL AND v.active_extraction_id=s.extraction_id",
        (segment_id,),
    ).fetchone()
    return row is not None and row[0] == expected_content_hash


def list_unresolved_requests_for_source(
    conn: sqlite3.Connection, source_video_id: str, kind: JobKind
) -> list[ProviderRequest]:
    """Unacknowledged sent/outcome_unknown requests of any job of this source and kind."""
    rows = conn.execute(
        "SELECT p.* FROM provider_requests p JOIN job_attempts a ON a.id=p.job_attempt_id "
        "JOIN jobs j ON j.id=a.job_id WHERE j.source_video_id=? AND j.kind=? "
        "AND p.status IN ('sent','outcome_unknown') AND p.acknowledged_at IS NULL "
        "ORDER BY p.created_at, p.rowid",
        (source_video_id, JobKind(kind).value),
    ).fetchall()
    return [p for p in (decode(ProviderRequest, r) for r in rows) if p is not None]


def find_outcome_unknown_job(
    conn: sqlite3.Connection, source_video_id: str, kind: JobKind
) -> Job | None:
    """Newest job (any state) of this source/kind that owns an unresolved paid request."""
    return decode(
        Job,
        conn.execute(
            "SELECT j.* FROM jobs j JOIN job_attempts a ON a.job_id=j.id "
            "JOIN provider_requests p ON p.job_attempt_id=a.id "
            "WHERE j.source_video_id=? AND j.kind=? AND p.status IN ('sent','outcome_unknown') "
            "AND p.acknowledged_at IS NULL ORDER BY j.created_at DESC, j.id DESC LIMIT 1",
            (source_video_id, JobKind(kind).value),
        ).fetchone(),
    )
