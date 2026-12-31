"""Read-only Auto mode decisions and idempotent calls into existing services."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from frameflow.api.context import AppContext
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.enums import JobState
from frameflow.services.source_start import start_source
from frameflow.services.source_view import build_source_summary, compute_source_review, live_jobs


@dataclass(frozen=True)
class AutoAction:
    # State kinds are consumed by services.auto_mode. Action kinds are the public adapter below.
    kind: str
    fingerprint: str = ""
    detail: str = ""
    resume_at: datetime | None = None
    target: str | None = None
    revision: int | None = None

    @property
    def actionable(self) -> bool:
        return self.kind in {
            "start_source",
            "retry_job",
            "retry_ai",
            "resume_review",
            "switch_connection",
            "resume_quota",
            "export",
        }


def _now(value: datetime | None) -> datetime:
    value = value or datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, int | float) and value >= 0:
        return datetime.fromtimestamp(value, UTC)
    if isinstance(value, str):
        try:
            result = datetime.fromisoformat(value)
            return result if result.tzinfo else result.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _fingerprint(source: Any, review: Any) -> str:
    return f"{source.id}:{source.editor_revision}:{review.job_id or ''}:{review.job_revision or 0}"


def _source(ctx: AppContext, source_id: str) -> tuple[Any, str] | None:
    row = (
        ctx.db.connection()
        .execute("SELECT project_id FROM source_videos WHERE id=?", (source_id,))
        .fetchone()
    )
    if row is None:
        return None
    source = get_source_video_for_project(ctx.db.connection(), source_id, row[0])
    return (source, row[0]) if source is not None else None


def _alternate(ctx: AppContext, exhausted: str, now: datetime) -> str | None:
    from frameflow.domain.time import format_utc

    rows = ctx.db.connection().execute(
        "SELECT c.id FROM ai_connections c LEFT JOIN auto_mode_connections a ON a.connection_id=c.id "
        "WHERE c.enabled=1 AND c.id<>? AND (a.blocked_until IS NULL OR a.blocked_until<=?) "
        "ORDER BY c.label,c.id",
        (exhausted, format_utc(now)),
    )
    return next((str(r[0]) for r in rows), None)


def next_action(
    ctx: AppContext,
    source_id: str,
    *,
    allow_connection_switch: bool = False,
    now: datetime | None = None,
    time_limit_hours: float = 3.0,
) -> AutoAction:
    """Inspect one source and return a durable, repeat-safe decision.

    Provider error text is deliberately omitted. The coordinator persists only ``detail`` from
    this value, so this function uses stable codes and never includes a provider response.
    """
    found = _source(ctx, source_id)
    if found is None:
        return AutoAction("done", detail="source_missing")
    source, _project_id = found
    conn = ctx.db.connection()
    jobs = list_jobs(conn, source_video_id=source.id)
    review = compute_source_review(conn, source)
    fp = _fingerprint(source, review)
    current = _now(now)
    active_jobs = [j for j in live_jobs(jobs) if j.state != JobState.waiting_review]
    if active_jobs:
        return AutoAction("running", fp, "already_running", revision=source.editor_revision)
    run = conn.execute(
        "SELECT * FROM ai_runs WHERE source_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (source.id,),
    ).fetchone()
    if run is not None:
        state = str(run["state"])
        fp += f":{run['id']}:{state}:{run['turn_count']}"
        checkpoint = json.loads(run["checkpoint"] or "{}")
        if state == "waiting_quota" or (
            state == "queued" and checkpoint.get("auto_mode_quota_until")
        ):
            if allow_connection_switch:
                alternate = _alternate(ctx, run["connection_id"], current)
                if alternate:
                    return AutoAction(
                        "switch_connection",
                        fp,
                        "quota_connection_switch",
                        target=alternate,
                        revision=source.editor_revision,
                    )
            checkpoint = json.loads(run["checkpoint"] or "{}")
            retry = checkpoint.get("auto_retry") or {}
            resume = _parse(retry.get("next_at"))
            marker = _parse(checkpoint.get("auto_mode_quota_until"))
            if marker is not None:
                resume = marker
            elif resume is not None:
                resume += timedelta(minutes=15)
            else:
                from frameflow.services.auto_mode_quota import quota_resume_at

                resume = quota_resume_at(run["connection_id"], current)
            if resume <= current:
                resume = current + timedelta(minutes=15)
            return AutoAction(
                "waiting_quota",
                fp,
                "quota_wait",
                resume_at=resume,
                target=run["id"],
                revision=source.editor_revision,
            )
        if state in {"queued", "running", "waiting_job"}:
            return AutoAction("running", fp, "ai_running", revision=source.editor_revision)
        if state == "waiting_review":
            from frameflow.ai.tools import _user_owned
            from frameflow.db.repositories.render_specs import get_render_spec
            from frameflow.db.repositories.segments import list_active_segments

            spec = get_render_spec(conn, source.id)
            segments = (
                list_active_segments(conn, source.active_extraction_id)
                if source.active_extraction_id
                else []
            )
            owned = _user_owned(
                ctx,
                {**dict(run), "checkpoint": checkpoint},
                source,
                segments,
                spec.value if spec else None,
            )
            ownership_conflict = any(v for k, v in owned.items() if k != "rules")
            issues = json.loads(run["issues"] or "[]")
            # Resume only ordinary quality/repair pauses whose affected content remains AI-owned.
            known_quality_issues = bool(issues) and all(
                isinstance(i, dict)
                and str(i.get("type", "")).endswith(
                    ("_review", "_review_required", "_required", "_failed")
                )
                for i in issues
            )
            if (
                not ownership_conflict
                and known_quality_issues
                and run["expected_editor_revision"] == source.editor_revision
                and run["step"] not in ("tool_unknown", "request_unknown")
                and run["turn_count"] < run["max_turns"]
            ):
                return AutoAction(
                    "resume_review",
                    fp,
                    "safe_review_resume",
                    target=run["id"],
                    revision=source.editor_revision,
                )
            return AutoAction(
                "needs_human",
                fp,
                "human_review_required",
                target=run["id"],
                revision=source.editor_revision,
            )
        if state == "failed":
            return AutoAction(
                "retry_ai",
                fp,
                "ai_retryable_failure",
                target=run["id"],
                revision=source.editor_revision,
            )
        if state == "cancelled":
            return AutoAction("cancelled", fp, "cancelled", revision=source.editor_revision)
        if state == "completed":
            from frameflow.services.source_view import _has_current_final_render

            if _has_current_final_render(conn, source, jobs):
                return AutoAction("done", fp, "export_completed", revision=source.editor_revision)
            summary = build_source_summary(conn, source)
            if review.job_state == JobState.failed:
                return AutoAction(
                    "retry_job",
                    fp,
                    "job_retryable_failure",
                    target=review.job_id,
                    revision=source.editor_revision,
                )
            if summary.workflow_status == "awaiting_approval" and summary.exportable:
                return AutoAction("export", fp, "current_preview", revision=source.editor_revision)
            return AutoAction(
                "needs_human", fp, "preview_review_required", revision=source.editor_revision
            )
    if review.job_state == JobState.cancelled:
        return AutoAction("cancelled", fp, "cancelled", revision=source.editor_revision)
    if review.job_state == JobState.failed:
        job = next((j for j in jobs if j.id == review.job_id), None)
        from frameflow.jobs.policy import classify_error

        if job is None or classify_error(job.error_code) != "retryable":
            return AutoAction(
                "needs_human",
                fp,
                "job_failure_needs_review",
                target=review.job_id,
                revision=source.editor_revision,
            )
        return AutoAction(
            "retry_job",
            fp,
            "job_retryable_failure",
            target=review.job_id,
            revision=source.editor_revision,
        )
    if source.source_status == "failed":
        return AutoAction(
            "needs_human", fp, "source_failure_needs_review", revision=source.editor_revision
        )
    if review.state == "needs_attention":
        return AutoAction("needs_human", fp, "human_required", revision=source.editor_revision)
    return AutoAction("start_source", fp, "queued_source", revision=source.editor_revision)


def apply_action(ctx: AppContext, source_id: str, action: AutoAction) -> bool:
    """Apply an action through the existing public service boundary.

    Unsupported actions return false so the coordinator persists a retry rather than inventing a
    state transition. Existing services remain responsible for transactional idempotence.
    """
    found = _source(ctx, source_id)
    if found is None or not action.actionable:
        return False
    source, project_id = found
    if action.revision is not None and source.editor_revision != action.revision:
        return False
    if action.kind == "start_source":
        result = start_source(
            ctx.db,
            project_id=project_id,
            source_id=source_id,
            expected_editor_revision=source.editor_revision,
            after_commit=ctx.worker.wake if ctx.worker is not None else None,
        )
        return bool(result.started or result.job_ids or result.ai_run_id)
    if action.kind == "retry_job" and action.target:
        from frameflow.jobs.service import retry_job

        with ctx.db.transaction() as tx:
            retry_job(tx, action.target, acknowledge_possible_charge=False, automatic=True)
        return True
    if action.kind == "retry_ai":
        from frameflow.ai.runs import continue_run

        continue_run(ctx, project_id, source_id, None)
        return True
    if action.kind == "resume_review" and action.target:
        from frameflow.ai.runs import resume_run
        from frameflow.api.schemas.ai_runs import AIRunResume

        fresh_action = next_action(ctx, source_id, now=ctx.clock.now())
        if fresh_action.kind != "resume_review" or fresh_action.fingerprint != action.fingerprint:
            return False
        resume_run(
            ctx,
            project_id,
            action.target,
            AIRunResume(
                expected_editor_revision=source.editor_revision,
                note="Auto mode is enabled. Continue fixing the current quality issues using existing "
                "tools, preserving all user-owned settings and completed work. Do not request "
                "permission again for ordinary edits to AI-owned content.",
            ),
        )
        return True
    if action.kind == "resume_quota":
        from frameflow.ai import retry
        from frameflow.ai.runs import resume_run

        if not action.target:
            return False
        with ctx.db.transaction() as tx:
            run = tx.conn.execute(
                "SELECT * FROM ai_runs WHERE id=? AND source_id=?", (action.target, source_id)
            ).fetchone()
            if run is None:
                return False
            if run["state"] == "queued":
                checkpoint = json.loads(run["checkpoint"] or "{}")
                if not checkpoint.get("auto_mode_quota_until"):
                    return False
                retry.clear(checkpoint)
                tx.conn.execute(
                    "UPDATE ai_runs SET checkpoint=?,updated_at=? WHERE id=?",
                    (json.dumps(checkpoint), tx.now_iso, run["id"]),
                )
                return True
            if run["state"] != "waiting_quota":
                return False
        resume_run(ctx, project_id, action.target)
        return True
    if action.kind == "switch_connection" and action.target:
        from frameflow.ai import connections, retry
        from frameflow.db.repositories.workflow import get_workflow_settings, put_workflow_settings
        from frameflow.domain.time import format_utc
        from frameflow.services.auto_mode_quota import quota_resume_at

        with ctx.db.transaction() as tx:
            run = tx.conn.execute(
                "SELECT * FROM ai_runs WHERE source_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            if run is None or run["state"] not in ("queued", "waiting_quota"):
                return False
            checkpoint = json.loads(run["checkpoint"] or "{}")
            if run["state"] == "queued" and not checkpoint.get("auto_mode_quota_until"):
                return False
            alternate = _alternate(ctx, run["connection_id"], ctx.clock.now())
            if alternate != action.target:
                return False
            connection = connections.require_enabled(
                connections.get_connection_in(tx.conn, alternate)
            )
            deadline = _parse(checkpoint.get("auto_mode_quota_until")) or quota_resume_at(
                run["connection_id"], ctx.clock.now()
            )
            tx.conn.execute(
                "INSERT INTO auto_mode_connections(connection_id,blocked_until) VALUES(?,?) "
                "ON CONFLICT(connection_id) DO UPDATE SET blocked_until=max(blocked_until,excluded.blocked_until)",
                (run["connection_id"], format_utc(deadline)),
            )
            settings = get_workflow_settings(tx.conn)
            put_workflow_settings(tx, settings.model_copy(update={"ai_connection_id": alternate}))
            retry.clear(checkpoint)
            tx.conn.execute(
                "UPDATE ai_runs SET connection_id=?,connection_revision=?,connection_snapshot=?,"
                "checkpoint=?,state='queued',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                (
                    connection.id,
                    connection.revision,
                    json.dumps(connection.model_dump(mode="json", exclude={"key_hint"})),
                    json.dumps(checkpoint),
                    tx.now_iso,
                    run["id"],
                ),
            )
        return True
    if action.kind == "export":
        from frameflow.api.routes.render import renderer
        from frameflow.db.repositories.artifacts import get_artifact
        from frameflow.db.repositories.projects import get_project
        from frameflow.domain.enums import JobKind
        from frameflow.jobs.batch_status import refresh_source_batch
        from frameflow.services.editor.state import _output
        from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs

        project = get_project(ctx.db.connection(), project_id)
        if project is None:
            return False
        prepared = prepare_render_inputs(ctx.db, project)
        metadata = renderer(ctx)
        with ctx.db.transaction() as tx:
            fresh = get_source_video_for_project(tx.conn, source_id, project_id)
            if fresh is None or fresh.editor_revision != action.revision:
                return False
            if any(
                j.kind == JobKind.render and j.state in (JobState.queued, JobState.running)
                for j in list_jobs(tx.conn, source_video_id=source_id)
            ):
                return False
            final = _output(tx.conn, fresh, JobKind.render)
            if final.state == "current":
                return False
            preview = _output(tx.conn, fresh, JobKind.preview_render)
            artifact = get_artifact(tx.conn, preview.artifact_id) if preview.artifact_id else None
            if preview.state != "current" or artifact is None or artifact.status != "ready":
                return False
            # Enabling Auto mode is the owner's approval policy; the exact current preview
            # is rechecked under the same lock that freezes the final render.
            create_render_snapshot_and_job(
                tx,
                project=project,
                source_id=source_id,
                expected_editor_revision=fresh.editor_revision,
                voice_artifact_ids=None,
                purpose="final",
                prepared=prepared,
                renderer=metadata,
            )
            refresh_source_batch(tx, source_id)
            if ctx.worker is not None:
                tx.after_commit(ctx.worker.wake)
        return True
    return False
