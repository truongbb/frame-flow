"""Derived per-source views: review state (the only derivation, R7) and summaries."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal, get_args

from frameflow.db.repositories.artifacts import get_artifact_by_path
from frameflow.db.repositories.extractions import (
    get_extraction,
    get_extraction_config,
    get_pending_extraction,
)
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.snapshots import get_render_snapshot
from frameflow.db.repositories.workflow import (
    get_source_voice_engine,
    get_source_workflow_state,
    get_workflow_settings,
)
from frameflow.domain.enums import ArtifactStatus, ExtractionStatus, JobKind, JobState
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.domain.voice_engine import VoiceEngine
from frameflow.domain.workflow import WorkflowMode
from frameflow.errors import ValidationFailed
from frameflow.services.ai_voice import final_voice_ready

ReviewState = Literal["pending", "processing", "ready", "needs_attention", "failed"]
WorkflowStatus = Literal[
    "none", "ai_running", "awaiting_approval", "ai_needs_you", "ai_config_missing"
]
SetupStatus = Literal[
    "downloading", "needs_setup", "ready_to_start", "processing", "review", "done", "failed"
]
# How far a video got, least to most advanced (the order the batch roll-up compares by).
# ``completed`` only ever means a finished final render.
SourcePhase = Literal[
    "waiting",
    "downloading",
    "downloaded",
    "extracting",
    "extracted",
    "translating",
    "translated",
    "voicing",
    "voiced",
    "previewing",
    "previewed",
    "ai_running",
    "awaiting_approval",
    "needs_review",
    "rendering",
    "completed",
    "failed",
]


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
    elif frontier.kind == JobKind.translate:
        state = "needs_attention"
        reasons = ["VIETSUB_REVIEW_REQUIRED"]
    elif frontier.kind in (JobKind.download, JobKind.proxy):
        # Only the media is in: there is nothing to render yet.
        state = "pending"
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
class AIRunSummary:
    id: str
    mode: str
    state: str
    step: str
    turn_count: int
    max_turns: int
    detail: str | None
    error: str | None = None  # why it failed or paused
    # What a paused run still has to check or fix, counted by issue type.
    pending: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceSummary:
    source: SourceVideo
    review: SourceReview
    # A final render can start now: the video is ready and its voice matches the subtitles.
    exportable: bool
    source_artifact_id: str | None
    proxy_artifact_id: str | None
    thumbnail_artifact_id: str | None
    active_extraction_status: ExtractionStatus | None
    pending_extraction_id: str | None
    current_job: Job | None
    latest_render: LatestRender | None
    setup_status: SetupStatus
    workflow_mode: WorkflowMode | None
    effective_workflow_mode: WorkflowMode
    workflow_note: str | None
    ai_run: AIRunSummary | None
    workflow_status: WorkflowStatus
    phase: SourcePhase
    voice_engine: VoiceEngine | None
    effective_voice_engine: VoiceEngine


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


def live_jobs(jobs: list[Job]) -> list[Job]:
    """Jobs that will still run or wait for the user.

    A chain is created last-to-first in state ``created`` and only its head is enqueued, so a
    ``created`` job is live only while its predecessor is live; the tail left behind a failed or
    cancelled step never runs and must not block a new start.
    """
    prev = {j.next_job_id: j for j in jobs if j.next_job_id}

    def live(job: Job) -> bool:
        seen: set[str] = set()
        while job.state == JobState.created:
            before = prev.get(job.id)
            if before is None or before.id in seen:
                return False
            seen.add(job.id)
            job = before
        return job.state in NON_TERMINAL

    return [j for j in jobs if live(j)]


_DOWNLOAD_KINDS = (JobKind.download, JobKind.proxy)


def compute_setup_status(
    conn: sqlite3.Connection,
    source: SourceVideo,
    jobs: list[Job],
    review: SourceReview,
    effective_mode: str | None = None,
) -> SetupStatus:
    """Where the per-video setup flow stands (plan B §4.4b)."""
    if source.source_status == "failed":
        return "failed"
    active = live_jobs(jobs)
    if source.source_status != "downloaded" or (
        active and all(j.kind in _DOWNLOAD_KINDS for j in active)
    ):
        return "downloading"
    if any(j.state in (JobState.queued, JobState.running) for j in active):
        return "processing"
    if any(j.state == JobState.waiting_review for j in active):
        return "review"
    if active:
        return "processing"
    if review.job_state == JobState.failed:
        return "failed"  # the latest chain (or standalone job) stopped on a failure
    if review.job_state == JobState.completed and review.job_kind not in (None, *_DOWNLOAD_KINDS):
        # The latest chain went past download/proxy: its results wait for review.
        return "done" if review.job_kind == JobKind.render else "review"
    config = get_extraction_config(conn, source.id)
    if (
        config is None
        or source.localization_settings is None
        or (config.mode in ("ocr", "hybrid") and config.region is None)
    ):
        # AI auto chooses every parameter itself, so it starts without setup.
        return "ready_to_start" if effective_mode == "ai_auto" else "needs_setup"
    return "ready_to_start"


_AI_RUNNING = ("queued", "running", "waiting_job")
_AI_NEEDS_YOU = ("waiting_review", "waiting_auth", "waiting_quota")
_AI_MODES = ("ai_review", "ai_auto")
_RUN_STEP_LABELS = {
    "request": "Asking the AI",
    "request_inflight": "Asking the AI",
    "tool": "Running a tool",
    "tool_inflight": "Running a tool",
    "repair": "Fixing issues",
    "gate": "Checking quality",
    "review_required": "Needs your review",
    "connection_failed": "Could not reach the AI",
}
_JOB_KIND_LABELS = {
    JobKind.tts: "Generating voice",
    JobKind.render: "Rendering video",
    JobKind.preview_render: "Rendering preview",
    JobKind.separate: "Separating audio",
    JobKind.extract: "Extracting subtitles",
    JobKind.translate: "Translating",
    JobKind.proxy: "Preparing preview",
    JobKind.download: "Downloading",
}
_GENERIC_JOB_STEPS = ("created", "queued", "running", "")


def _run_detail(run: sqlite3.Row, jobs: list[Job]) -> str | None:
    if run["state"] not in (*_AI_RUNNING, *_AI_NEEDS_YOU):
        return None
    child = next((j for j in jobs if j.id == run["job_id"]), None) if run["job_id"] else None
    if child is not None and child.state in NON_TERMINAL:
        if child.step not in _GENERIC_JOB_STEPS:
            return child.step
        label = _JOB_KIND_LABELS.get(JobKind(child.kind))
        if label:
            return label
    step = run["step"]
    return _RUN_STEP_LABELS.get(step) or step.replace("_", " ").capitalize()


def _pending_counts(issues: str) -> dict[str, int]:
    """Open issues by type; findings a model wrote without one count as "other"."""
    return dict(
        Counter(
            str((i.get("type") or i.get("code") or "other") if isinstance(i, dict) else "other")
            for i in json.loads(issues)
        )
    )


def latest_ai_run(conn: sqlite3.Connection, source_id: str, jobs: list[Job]) -> AIRunSummary | None:
    row = conn.execute(
        "SELECT id, mode, state, step, turn_count, max_turns, job_id, error_detail, issues FROM ai_runs "
        "WHERE source_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (source_id,),
    ).fetchone()
    if row is None:
        return None
    return AIRunSummary(
        row["id"],
        row["mode"],
        row["state"],
        row["step"],
        row["turn_count"],
        row["max_turns"],
        _run_detail(row, jobs),
        row["error_detail"] if row["state"] in ("failed", *_AI_NEEDS_YOU) else None,
        _pending_counts(row["issues"]) if row["state"] == "waiting_review" else {},
    )


def _has_current_final_render(
    conn: sqlite3.Connection, source: SourceVideo, jobs: list[Job]
) -> bool:
    """The latest completed final render was frozen at the source's current editor revision."""
    done = [j for j in jobs if j.kind == JobKind.render and j.state == JobState.completed]
    if not done:
        return False
    value = get_job_input(conn, max(done, key=_key).id)
    snapshot_id = value.get("snapshot_id") if isinstance(value, dict) else None
    if not isinstance(snapshot_id, str):
        return False
    snapshot = get_render_snapshot(conn, snapshot_id)
    return snapshot is not None and snapshot.body.editor_revision == source.editor_revision


def compute_workflow_status(
    conn: sqlite3.Connection,
    source: SourceVideo,
    jobs: list[Job],
    run: AIRunSummary | None,
    blocked: str | None,
    effective_mode: str | None = None,
) -> WorkflowStatus:
    # "Cần cấu hình AI" only describes an AI-mode video with no active run; a manual video
    # never shows it, and a running AI run is the truer status.
    if (
        blocked == "ai_config_missing"
        and effective_mode in _AI_MODES
        and (run is None or run.state not in _AI_RUNNING)
    ):
        return "ai_config_missing"
    if run is None:
        return "none"
    if run.state in _AI_RUNNING:
        return "ai_running"
    if run.state in _AI_NEEDS_YOU:
        return "ai_needs_you"
    if (
        run.state == "completed"
        and run.mode in _AI_MODES
        and not _has_current_final_render(conn, source, jobs)
    ):
        return "awaiting_approval"
    return "none"


_ACTIVE_PHASES: dict[JobKind, SourcePhase] = {
    JobKind.download: "downloading",
    JobKind.proxy: "downloading",
    JobKind.separate: "extracting",
    JobKind.extract: "extracting",
    JobKind.translate: "translating",
    JobKind.tts: "voicing",
    JobKind.preview_render: "previewing",
    JobKind.render: "rendering",
}
_DONE_PHASES: dict[JobKind, SourcePhase] = {
    JobKind.extract: "extracted",
    JobKind.translate: "translated",
    JobKind.tts: "voiced",
    JobKind.preview_render: "previewed",
    JobKind.render: "completed",
}
_PHASES: tuple[SourcePhase, ...] = get_args(SourcePhase)
_PHASE_ORDER: dict[SourcePhase, int] = {p: i for i, p in enumerate(_PHASES)}
_RUNNING_PHASES: frozenset[SourcePhase] = frozenset((*_ACTIVE_PHASES.values(), "ai_running"))


def is_running_phase(phase: SourcePhase) -> bool:
    return phase in _RUNNING_PHASES


def _active_phase(jobs: list[Job]) -> SourcePhase | None:
    """The step working now: a running job wins over a queued one, media prep comes last."""
    active = [
        j
        for j in live_jobs(jobs)
        if j.state in (JobState.queued, JobState.running) and JobKind(j.kind) in _ACTIVE_PHASES
    ]
    if not active:
        return None
    job = max(
        active,
        key=lambda j: (j.state == JobState.running, j.kind not in _DOWNLOAD_KINDS, _key(j)),
    )
    return _ACTIVE_PHASES[JobKind(job.kind)]


def compute_source_phase(
    source: SourceVideo,
    jobs: list[Job],
    review: SourceReview,
    run: AIRunSummary | None,
    workflow_status: WorkflowStatus,
) -> SourcePhase:
    # A created job behind a live predecessor needs no case of its own: that predecessor is
    # queued/running (it decides) or waits for the user (needs_review).
    active = _active_phase(jobs)
    if active is not None:
        return active
    if run is not None and run.state in _AI_RUNNING:
        return "ai_running"
    if (
        (run is not None and run.state in _AI_NEEDS_YOU)
        # Only the current chain: a rerun leaves the superseded waiting job behind.
        or review.job_state in (JobState.waiting_review, JobState.cancelled)
    ):
        return "needs_review"
    if workflow_status == "awaiting_approval":
        return "awaiting_approval"
    if source.source_status == "failed" or review.job_state == JobState.failed:
        return "failed"
    done = [j for j in jobs if j.state == JobState.completed and JobKind(j.kind) in _DONE_PHASES]
    if done:
        # Jobs of one chain share created_at, so the finishing time orders them.
        last = max(
            (j.finished_at or j.updated_at, _PHASE_ORDER[_DONE_PHASES[j.kind]]) for j in done
        )
        return _PHASES[last[1]]
    return "downloaded" if source.source_status == "downloaded" else "waiting"


def source_phase(conn: sqlite3.Connection, source: SourceVideo) -> SourcePhase:
    """The phase alone, for lists that do not need the whole summary."""
    jobs = list_jobs(conn, source_video_id=source.id)
    run = latest_ai_run(conn, source.id, jobs)
    mode, _, blocked = get_source_workflow_state(conn, source.id)
    effective = mode or get_workflow_settings(conn).default_mode
    return compute_source_phase(
        source,
        jobs,
        compute_source_review(conn, source),
        run,
        compute_workflow_status(conn, source, jobs, run, blocked, effective),
    )


@dataclass(frozen=True)
class BatchProgress:
    phase: SourcePhase
    rendered_count: int


def batch_progress(source_phases: Iterable[SourcePhase]) -> BatchProgress:
    """Roll the phases of a batch's videos up into one."""
    phases = list(source_phases)
    rendered = phases.count("completed")
    remaining = [p for p in phases if p != "failed"]

    def least_advanced(values: Iterable[SourcePhase]) -> SourcePhase:
        return min(values, key=_PHASE_ORDER.__getitem__)

    phase: SourcePhase
    if not phases:
        phase = "waiting"
    elif working := [p for p in phases if p in _RUNNING_PHASES]:
        phase = least_advanced(working)
    elif "needs_review" in phases:
        phase = "needs_review"
    elif "awaiting_approval" in phases:
        phase = "awaiting_approval"
    else:
        phase = least_advanced(remaining) if remaining else "failed"
    return BatchProgress(phase, rendered)


def build_source_summary(conn: sqlite3.Connection, source: SourceVideo) -> SourceSummary:
    jobs = list_jobs(conn, source_video_id=source.id)
    extraction = (
        get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    )
    pending_extraction = get_pending_extraction(conn, source.id)
    review = compute_source_review(conn, source)
    workflow_mode, workflow_note, blocked = get_source_workflow_state(conn, source.id)
    settings = get_workflow_settings(conn)
    effective = workflow_mode or settings.default_mode
    voice_engine = get_source_voice_engine(conn, source.id)
    ai_run = latest_ai_run(conn, source.id, jobs)
    workflow_status = compute_workflow_status(conn, source, jobs, ai_run, blocked, effective)
    return SourceSummary(
        source=source,
        review=review,
        exportable=review.state == "ready" and final_voice_ready(conn, source),
        source_artifact_id=_artifact_id(conn, source.project_id, source.source_path),
        proxy_artifact_id=_artifact_id(conn, source.project_id, source.proxy_path),
        thumbnail_artifact_id=_artifact_id(conn, source.project_id, source.thumbnail_path),
        active_extraction_status=ExtractionStatus(extraction.status) if extraction else None,
        pending_extraction_id=pending_extraction.id if pending_extraction else None,
        current_job=current_job(jobs),
        latest_render=latest_render(conn, jobs),
        setup_status=compute_setup_status(conn, source, jobs, review, effective),
        workflow_mode=workflow_mode,
        effective_workflow_mode=effective,
        workflow_note=workflow_note,
        ai_run=ai_run,
        workflow_status=workflow_status,
        phase=compute_source_phase(source, jobs, review, ai_run, workflow_status),
        voice_engine=voice_engine,
        effective_voice_engine=voice_engine or settings.voice_engine,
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
