"""Stage waiting and allow-listed job evidence; never exports provider payloads."""

import json
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path

from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.rows import decode
from frameflow.domain.enums import JobKind
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.services.source_view import compute_source_review

from .metrics import open_read_only

JOB_DUMP_SCHEMA_VERSION = 1


def wait_for_stage(app_data_dir: Path, *, kind: JobKind, source_id: str | None = None, settle_s: float = 10.0, timeout_s: float = 1800.0, poll_s: float = 1.0) -> Job:
    if settle_s < 0 or timeout_s < 0 or poll_s <= 0:
        raise ValueError("Stage timing values must be non-negative; poll must be positive")
    deadline = time.monotonic() + timeout_s
    observed: dict[tuple[str, str | None], float] = {}
    conn = open_read_only(app_data_dir)
    try:
        while True:
            now = time.monotonic()
            jobs = [job for job in list_jobs(conn, source_video_id=source_id) if job.kind == kind and job.state == "running"]
            live = {(job.id, job.active_attempt_id) for job in jobs}
            observed = {key: since for key, since in observed.items() if key in live}
            for job in jobs:
                key = (job.id, job.active_attempt_id)
                since = observed.setdefault(key, now)
                if now - since >= settle_s:
                    return job
            if now >= deadline:
                raise TimeoutError(f"Timed out waiting for running {kind}")
            time.sleep(min(poll_s, deadline - now))
    finally:
        conn.close()


def latest_batch_id(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT id FROM batches ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
    return str(row[0]) if row else None


def job_dump(conn: sqlite3.Connection, source_id: str) -> dict[str, object]:
    source = decode(SourceVideo, conn.execute("SELECT * FROM source_videos WHERE id=?", (source_id,)).fetchone())
    if source is None:
        raise ValueError("Source not found")
    def rows(query: str) -> list[dict[str, object]]:
        return [dict(row) for row in conn.execute(query, (source_id,))]
    snapshots: list[dict[str, object]] = []
    for row in conn.execute("SELECT id, body_json, canonical_sha256 FROM render_snapshots WHERE source_video_id=? ORDER BY rowid", (source_id,)):
        body = json.loads(row["body_json"])
        snapshots.append({"id": row["id"], "body": {"editor_revision": body.get("editor_revision")}, "canonical_sha256": row["canonical_sha256"]})
    return {
        "schema_version": JOB_DUMP_SCHEMA_VERSION,
        "project_id": source.project_id,
        "source": {"id": source.id, "source_path": source.source_path, "source_hash": source.source_hash, "active_extraction_id": source.active_extraction_id, "editor_revision": source.editor_revision},
        "jobs": rows("SELECT id, kind, state, error_code, attempts, max_attempts, active_attempt_id, next_job_id, revision, output_artifact_id FROM jobs WHERE source_video_id=? ORDER BY rowid"),
        "attempts": rows("SELECT a.id, a.job_id, a.attempt_number, a.state, a.error_code, a.started_at, a.finished_at FROM job_attempts a JOIN jobs j ON j.id=a.job_id WHERE j.source_video_id=? ORDER BY a.rowid"),
        "provider_requests": rows("SELECT p.id, p.job_attempt_id, p.provider, p.operation, p.request_hash, p.status, p.acknowledged_at, p.reserved_cost, p.created_at, p.resolved_at FROM provider_requests p JOIN job_attempts a ON a.id=p.job_attempt_id JOIN jobs j ON j.id=a.job_id WHERE j.source_video_id=? ORDER BY p.rowid"),
        "artifacts": rows("SELECT id, kind, path, sha256, status, producer_step, producer_config_hash FROM artifacts WHERE source_video_id=? ORDER BY rowid"),
        "snapshots": snapshots,
        "review": asdict(compute_source_review(conn, source)),
    }
