"""Derived per-source views: review state (the only derivation, R7) and summaries."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from frameflow.db.repositories.jobs import list_jobs
from frameflow.domain.enums import JobKind, JobState
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo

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
    head = max(heads or jobs, key=_key)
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
