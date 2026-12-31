"""Videos that wait for a human, across every project (what the desktop app notifies about)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.projects import list_projects
from frameflow.db.repositories.workflow import get_source_workflow_state
from frameflow.db.rows import select
from frameflow.domain.enums import JobState
from frameflow.domain.source import SourceVideo
from frameflow.services.source_view import (
    compute_source_phase,
    compute_source_review,
    compute_workflow_status,
    is_running_phase,
    latest_ai_run,
)

AttentionKind = Literal["approve", "needs_review", "failed", "ai_failed", "ai_config"]

# A cheap superset of the videos _classify can report; the exact derivation stays in _classify.
# A video can only wait for someone when it failed, its hand-off is blocked, a job failed / waits /
# was cancelled, or its latest AI run failed, waits for the user, or finished without a final
# render of the current editor revision. A finished, rendered video is left out.
_LATEST_RUN_STATE = (
    "(SELECT r.state FROM ai_runs r WHERE r.source_id=source_videos.id "
    "ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1)"
)
_CANDIDATES = (
    "source_status='failed' OR workflow_blocked IS NOT NULL "
    f"OR {_LATEST_RUN_STATE} IN ('failed','waiting_review','waiting_auth','waiting_quota') "
    f"OR ({_LATEST_RUN_STATE}='completed' AND NOT EXISTS ("
    "SELECT 1 FROM jobs j JOIN render_snapshots s ON s.id=json_extract(j.input_json,'$.snapshot_id') "
    "WHERE j.source_video_id=source_videos.id AND j.kind='render' AND j.state='completed' "
    "AND json_extract(s.body_json,'$.editor_revision')=source_videos.editor_revision)) "
    "OR EXISTS (SELECT 1 FROM jobs j WHERE j.source_video_id=source_videos.id "
    "AND j.state IN ('failed','waiting_review','cancelled'))"
)
_AI_NEEDS_YOU = ("waiting_review", "waiting_auth", "waiting_quota")


@dataclass(frozen=True)
class AttentionItem:
    project_id: str
    project_name: str
    source_id: str
    title: str | None
    kind: AttentionKind
    key: str


def _classify(
    conn: sqlite3.Connection, source: SourceVideo
) -> tuple[AttentionKind, str] | None:
    """What the video needs and a key that changes with each new occurrence; None for nothing."""
    jobs = list_jobs(conn, source_video_id=source.id)
    run = latest_ai_run(conn, source.id, jobs)
    _, blocked = get_source_workflow_state(conn, source.id)
    review = compute_source_review(conn, source)
    status = compute_workflow_status(conn, source, jobs, run, blocked)
    phase = compute_source_phase(source, jobs, review, run, status)
    if is_running_phase(phase):
        return None
    frontier = f"{review.job_id}:{review.job_revision}"
    if phase == "awaiting_approval":
        return "approve", f"approve:{run.id if run else source.id}:{frontier}"
    if phase == "needs_review":
        if run is not None and run.state in _AI_NEEDS_YOU:
            return "needs_review", f"needs_review:{run.id}:{run.state}"
        if review.job_state == JobState.cancelled:
            return None  # the user cancelled it themselves: nothing to tell them about
        # A job waiting for the user: the video needs a manual look or retry.
        return "failed", f"failed:{source.id}:{frontier}"
    if phase == "failed":
        return "failed", f"failed:{source.id}:{frontier}:{source.error_code}"
    if run is not None and run.state == "failed":
        return "ai_failed", f"ai_failed:{run.id}"
    if status == "ai_config_missing":
        return "ai_config", f"ai_config:{source.id}"
    return None


def list_attention(conn: sqlite3.Connection) -> list[AttentionItem]:
    items: list[AttentionItem] = []
    for project in list_projects(conn):
        sources = select(
            conn,
            "source_videos",
            SourceVideo,
            f"project_id=? AND ({_CANDIDATES})",
            (project.id,),
            order="created_at, rowid",
        )
        for source in sources:
            found = _classify(conn, source)
            if found is not None:
                items.append(
                    AttentionItem(
                        project.id, project.name, source.id, source.title, found[0], found[1]
                    )
                )
    return items
