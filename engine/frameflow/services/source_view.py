"""Derived per-source views: review state (the only derivation, R7) and summaries."""

from __future__ import annotations

import base64
import json
import sqlite3
from dataclasses import dataclass
from typing import Literal

from frameflow.db.repositories.artifacts import get_artifact_by_path
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.jobs import list_jobs
from frameflow.domain.enums import ArtifactStatus, ExtractionStatus, JobKind, JobState
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.errors import ValidationFailed

ReviewState = Literal["pending", "processing", "ready", "needs_attention", "failed"]


@dataclass(frozen=True)
class SourceReview:
    state: ReviewState
    reasons: list[str]
    job_id: str | None
    job_kind: JobKind | None
    job_state: JobState | None
    job_revision: int | None


def _key(job: Job) -> tuple[str, str]:
    return (job.created_at, job.id)


def _segments_need_review(conn: sqlite3.Connection, source: SourceVideo) -> bool:
    if source.active_extraction_id is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM segments WHERE extraction_id=? AND deleted_at IS NULL "
        "AND review_status='needs_review' LIMIT 1",
        (source.active_extraction_id,),
    ).fetchone()
    return row is not None


def compute_source_review(conn: sqlite3.Connection, source: SourceVideo) -> SourceReview:
    jobs = list_jobs(conn, source_video_id=source.id)
    if not jobs:
        if source.source_status == "failed":
            codes = [str(source.error_code)] if source.error_code else []
            return SourceReview("failed", codes, None, None, None, None)
        return SourceReview("pending", [], None, None, None, None)
    by_id = {j.id: j for j in jobs}
    targets = {j.next_job_id for j in jobs if j.next_job_id}
    heads = [j for j in jobs if j.id not in targets]
    # Jobs can share a millisecond timestamp (including all jobs created in one
    # transaction). UUID order is random; SQLite insertion order is durable.
    order = {
        r[0]: r[1]
        for r in conn.execute("SELECT id,rowid FROM jobs WHERE source_video_id=?", (source.id,))
    }
    head = max(heads or jobs, key=lambda j: (j.created_at, order[j.id]))
    chain = [head]
    seen = {head.id}
    while chain[-1].next_job_id and chain[-1].next_job_id in by_id:
        nxt = by_id[chain[-1].next_job_id]
        if nxt.id in seen:
            break
        chain.append(nxt)
        seen.add(nxt.id)
    started = [j for j in chain if j.state != JobState.created]
    frontier = started[-1] if started else chain[0]
    state: ReviewState
    reasons: list[str] = []
    if frontier.state in (JobState.created, JobState.queued, JobState.running):
        state = "processing"
    elif frontier.state == JobState.waiting_review:
        state = "needs_attention"
        reasons = [frontier.error_code or "waiting_review"]
    elif frontier.state == JobState.failed:
        state = "failed"
        reasons = [frontier.error_code] if frontier.error_code else []
    elif frontier.state == JobState.cancelled:
        state = "needs_attention"
        reasons = ["cancelled"]
    elif frontier.next_job_id:
        state = "processing"
    else:
        state = "ready"
    if state == "ready" and _segments_need_review(conn, source):
        state = "needs_attention"
        reasons = ["segments_need_review"]
    return SourceReview(
        state,
        reasons,
        frontier.id,
        JobKind(frontier.kind),
        JobState(frontier.state),
        frontier.revision,
    )


NON_TERMINAL = (JobState.created, JobState.queued, JobState.running, JobState.waiting_review)


@dataclass(frozen=True)
class LatestRender:
    job_id: str
    state: JobState
    revision: int
    snapshot_id: str | None


@dataclass(frozen=True)
class SourceSummary:
    source: SourceVideo
    review: SourceReview
    source_artifact_id: str | None
    proxy_artifact_id: str | None
    thumbnail_artifact_id: str | None
    active_extraction_status: ExtractionStatus | None
    current_job: Job | None
    latest_render: LatestRender | None
    setup_status: str


def _artifact_id(conn: sqlite3.Connection, project_id: str, path: str | None) -> str | None:
    if not path:
        return None
    artifact = get_artifact_by_path(conn, project_id, path)
    return artifact.id if artifact is not None and artifact.status == ArtifactStatus.ready else None


def current_job(jobs: list[Job]) -> Job | None:
    """Latest non-terminal job; a started job wins over a not-yet-started chain tail."""
    pending = [j for j in jobs if j.state in NON_TERMINAL]
    started = [j for j in pending if j.state != JobState.created]
    pool = started or pending
    return max(pool, key=_key) if pool else None


def _render_snapshot_id(conn: sqlite3.Connection, job_id: str) -> str | None:
    """Snapshot ID from the job's frozen input (jobs.input_json, R3) once M3 adds it."""
    import importlib

    try:
        module = importlib.import_module("frameflow.db.repositories.job_inputs")
    except ImportError:
        return None
    value = module.get_job_input(conn, job_id)
    snapshot = value.get("snapshot_id") if isinstance(value, dict) else None
    return snapshot if isinstance(snapshot, str) else None


def latest_render(conn: sqlite3.Connection, jobs: list[Job]) -> LatestRender | None:
    renders = [j for j in jobs if j.kind == JobKind.render]
    if not renders:
        return None
    job = max(renders, key=_key)
    return LatestRender(
        job.id, JobState(job.state), job.revision, _render_snapshot_id(conn, job.id)
    )


def build_source_summary(conn: sqlite3.Connection, source: SourceVideo) -> SourceSummary:
    jobs = list_jobs(conn, source_video_id=source.id)
    extraction = (
        get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    )
    config = get_extraction_config(conn, source.id)
    jobs = list_jobs(conn, source_video_id=source.id)
    active = [j for j in jobs if j.state in NON_TERMINAL]
    if source.source_status != "downloaded": status = "downloading"
    elif any(j.state == JobState.waiting_review for j in jobs): status = "review"
    elif active: status = "processing"
    elif any(j.kind == JobKind.render and j.state == JobState.completed for j in jobs): status = "done"
    elif config is None or (config.mode in ("ocr", "hybrid") and config.region is None): status = "needs_setup"
    else: status = "ready_to_start"
    return SourceSummary(
        source=source,
        review=compute_source_review(conn, source),
        source_artifact_id=_artifact_id(conn, source.project_id, source.source_path),
        proxy_artifact_id=_artifact_id(conn, source.project_id, source.proxy_path),
        thumbnail_artifact_id=_artifact_id(conn, source.project_id, source.thumbnail_path),
        active_extraction_status=ExtractionStatus(extraction.status) if extraction else None,
        current_job=current_job(jobs),
        latest_render=latest_render(conn, jobs),
        setup_status=status,
    )


def encode_cursor(created_at: str, source_id: str) -> str:
    raw = json.dumps([created_at, source_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if (
            not isinstance(value, list)
            or len(value) != 2
            or not all(isinstance(v, str) and v for v in value)
        ):
            raise ValueError
        return value[0], value[1]
    except (ValueError, UnicodeError, json.JSONDecodeError):
        raise ValidationFailed(
            "Invalid cursor", field_errors={"query.cursor": ["Invalid cursor"]}
        ) from None
