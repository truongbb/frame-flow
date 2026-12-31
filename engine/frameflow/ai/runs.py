"""SQLite state, lease fencing and project-scoped transitions for AI runs."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frameflow.ai import retry
from frameflow.api.schemas.ai_runs import (
    AIReviewOutcome,
    AIRunCreate,
    AIRunResume,
    AIRunSummary,
    AIRunView,
)
from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.workflow import (
    effective_voice_engine,
    get_source_workflow_note,
    set_workflow_blocked,
)
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.domain.voice_engine import VoiceEngine
from frameflow.domain.workflow import WorkflowSettings
from frameflow.errors import (
    AIConfigMissing,
    AttemptFenceRejected,
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
)

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.api.schemas.ai_connections import AIConnectionView

LEASE_SECONDS = 30
# A retry time further away than any real wait means the clock moved back: the run is due.
MAX_RETRY_WAIT_S = retry.MAX_WAIT_S
TURN_LIMIT_DETAIL = "The AI run exhausted its model turn limit."
_STEP_FAILED_DETAIL = "The AI workflow could not process its current step."
# Opt-in that unlocks user-edited cues for a run (spec §5.6). Only user-authored text counts:
# the video's AI note, the approval note or the Editor AI-tab goal, never AI-written text.
ALLOW_USER_EDITS_TOKEN = "allow_user_edits"


def user_opts_in(*texts: str | None) -> bool:
    return any(text and ALLOW_USER_EDITS_TOKEN in text for text in texts)


TERMINAL = {"completed", "failed", "cancelled"}
JSON_FIELDS = ("connection_snapshot", "checkpoint", "issues", "changes", "usage")


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    for key in JSON_FIELDS:
        if key in result:
            result[key] = json.loads(result[key])
    if "checkpoint" in result:
        result["request_timeout_s"] = result["checkpoint"].get("request_timeout_s")
    return result


def _source(conn: sqlite3.Connection, project_id: str, source_id: str) -> SourceVideo:
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    return source


def _scoped(conn: sqlite3.Connection, project_id: str, run_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM ai_runs WHERE id=? AND project_id=?", (run_id, project_id)
    ).fetchone()
    if row is None:
        raise NotFound("AI run not found")
    return _decode(row)


def check_pins(tx: Transaction, run: dict[str, Any]) -> SourceVideo:
    source = _source(tx.conn, run["project_id"], run["source_id"])
    if source.editor_revision != run["expected_editor_revision"]:
        raise RevisionConflict(
            "The editor changed during the AI run",
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
        )
    connection = tx.conn.execute(
        "SELECT revision FROM ai_connections WHERE id=?", (run["connection_id"],)
    ).fetchone()
    if connection is None:
        raise NotFound("The AI run's connection was removed")
    if connection["revision"] != run["connection_revision"]:
        raise RevisionConflict(
            "The AI connection changed. Start a new run with the updated connection.",
            current_revision=connection["revision"],
        )
    return source


def _active_run(conn: sqlite3.Connection, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT id FROM ai_runs WHERE source_id=? "
        "AND state NOT IN ('completed','failed','cancelled')",
        (source_id,),
    ).fetchone()
    return row


def run_voice_engine(run: Mapping[str, Any], conn: sqlite3.Connection | None = None) -> VoiceEngine:
    if run.get("voice_engine"):
        return VoiceEngine(run["voice_engine"])
    if conn is None:
        raise ValueError("A connection is required for legacy AI runs")
    return effective_voice_engine(conn, run["source_id"])


def _insert_run(
    tx: Transaction,
    *,
    source: SourceVideo,
    connection: AIConnectionView,
    max_turns: int,
    max_repairs: int,
    goal: str | None,
    allow_user_edits: bool,
    start_from: str | None = None,
) -> str:
    run_id = new_id()
    checkpoint: dict[str, Any] = {
        "initial_editor_revision": source.editor_revision,
        "initial_extraction_id": source.active_extraction_id,
        "allow_user_edits": allow_user_edits,
    }
    if start_from is not None:
        # "voice": the translation is already approved, so the run skips source/translation review.
        checkpoint["start_from"] = start_from
    # A run is starting: a stale "AI config missing" flag no longer applies.
    set_workflow_blocked(tx, source.id, None)
    tx.conn.execute(
        """INSERT INTO ai_runs (
            id, project_id, source_id, connection_id, connection_revision,
            connection_snapshot, expected_editor_revision, state, step,
            max_turns, max_repairs, goal, checkpoint, created_at, updated_at, mode, voice_engine
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'initialize', ?, ?, ?, ?, ?, ?, 'ai_auto', ?)""",
        (
            run_id,
            source.project_id,
            source.id,
            connection.id,
            connection.revision,
            json.dumps(connection.model_dump(mode="json", exclude={"key_hint"})),
            source.editor_revision,
            max_turns,
            max_repairs,
            goal,
            json.dumps(checkpoint),
            tx.now_iso,
            tx.now_iso,
            effective_voice_engine(tx.conn, source.id).value,
        ),
    )
    return run_id


def create_run(ctx: AppContext, project_id: str, source_id: str, body: AIRunCreate) -> AIRunView:
    from frameflow.ai.connections import get_connection, require_enabled

    with ctx.db.transaction() as tx:
        source = _source(tx.conn, project_id, source_id)
        connection = require_enabled(get_connection(ctx, body.connection_id))
        if source.editor_revision != body.expected_editor_revision:
            raise RevisionConflict(
                current_revision=source.editor_revision,
                current_active_extraction_id=source.active_extraction_id,
            )
        if _active_run(tx.conn, source_id):
            raise InvalidStateTransition("This source already has an active AI run")
        run_id = _insert_run(
            tx,
            source=source,
            connection=connection,
            max_turns=body.max_turns,
            max_repairs=body.max_repairs,
            goal=body.goal,
            allow_user_edits=user_opts_in(body.goal),  # typed by the user in the AI tab
        )
    return get_run(ctx, project_id, run_id)


def start_workflow_run(
    tx: Transaction,
    *,
    source: SourceVideo,
    settings: WorkflowSettings,
    note: str | None,
    allow_user_edits: bool | None = None,
    start_from: str | None = None,
) -> str | None:
    """Queue an AI run; None when the source already has an active run.

    ``note`` is the user's AI note unless the caller composed it; then the caller passes
    ``allow_user_edits`` computed from the user-authored parts only.
    """
    from frameflow.ai.connections import get_connection_in, require_enabled

    # An active run makes a repeated start a no-op, even if the connection was removed since.
    if _active_run(tx.conn, source.id):
        return None
    if not settings.ai_connection_id:
        raise AIConfigMissing("Choose an AI connection in workflow settings first")
    try:
        connection = get_connection_in(tx.conn, settings.ai_connection_id)
    except (NotFound, ValueError) as exc:
        raise AIConfigMissing("The workflow AI connection was removed or is invalid") from exc
    return _insert_run(
        tx,
        source=source,
        # Turned off in Settings: AIConnectionDisabled is an AIConfigMissing, so the source is
        # flagged "AI setup needed" like a missing connection, with a message that says why.
        connection=require_enabled(connection),
        max_turns=settings.max_turns,
        max_repairs=settings.max_repairs,
        goal=note or None,
        allow_user_edits=user_opts_in(note) if allow_user_edits is None else allow_user_edits,
        start_from=start_from,
    )


_GOAL_LIMIT = 3000


def run_summary(ctx: AppContext, project_id: str, run_id: str) -> AIRunSummary:
    """Read-only recap of a run: latest review per scope, distinct cues changed, translated, voice."""
    conn = ctx.db.connection()
    run = _scoped(conn, project_id, run_id)
    latest: dict[str, AIReviewOutcome] = {}
    for row in conn.execute(
        "SELECT kind, report_json FROM ai_quality_reports WHERE run_id=? "
        "ORDER BY created_at, rowid",
        (run_id,),
    ):
        report = json.loads(row["report_json"])
        latest[row["kind"]] = AIReviewOutcome(
            scope=row["kind"], outcome=report["status"], summary=str(report.get("summary", ""))
        )
    touched: set[str] = set()
    for row in conn.execute(
        "SELECT before_value, after_value FROM ai_content_revisions "
        "WHERE run_id=? AND kind='segments'",
        (run_id,),
    ):
        for value in (row["before_value"], row["after_value"]):
            for item in json.loads(value) or []:
                if isinstance(item, dict) and item.get("id"):
                    touched.add(str(item["id"]))
    source = _source(conn, project_id, run["source_id"])
    translated = conn.execute(
        "SELECT COUNT(*) FROM segments WHERE source_video_id=? AND extraction_id IS ? "
        "AND deleted_at IS NULL AND TRIM(COALESCE(translated_text, '')) <> ''",
        (source.id, source.active_extraction_id),
    ).fetchone()[0]
    voice = source.localization_settings.voice if source.localization_settings else None
    voice_chosen = None
    if voice is not None and voice.reference_artifact_id:
        art = conn.execute(
            "SELECT path FROM artifacts WHERE id=?", (voice.reference_artifact_id,)
        ).fetchone()
        voice_chosen = Path(art["path"]).name if art else voice.reference_artifact_id
    return AIRunSummary(
        reviews=list(latest.values()),
        cues_changed=len(touched),
        cues_translated=translated,
        voice_chosen=voice_chosen,
    )


def latest_ai_run(rows: list[AIRunView]) -> AIRunView | None:
    """The newest run (rows are newest first)."""
    return rows[0] if rows else None


def _continue_note(
    ctx: AppContext,
    project_id: str,
    last: AIRunView,
    note: str | None,
    workflow_note: str | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Goal of a continued run and the user-authored text it actually contains.

    Order: the approval note the user just typed, open issues, a recap of the previous run,
    then the video's AI note. Only the video note is trimmed to fit the goal limit (the
    issues are cut only if the first three alone exceed it), so the newest instructions
    always reach the model.
    """
    approval = note.strip() if note and note.strip() else ""
    reviews = ", ".join(
        f"{r.scope}={r.outcome}" for r in run_summary(ctx, project_id, last.id).reviews
    )
    recap = f"Previous run: state={last.state}, step={last.step}"
    if reviews:
        recap += f", reviews: {reviews}"
    issues = ""
    if last.issues:
        lines = [
            "; ".join(f"{k}: {v}" for k, v in issue.items() if v not in (None, ""))
            for issue in last.issues
        ]
        issues = "Open issues from the previous run:\n- " + "\n- ".join(lines)
    sep = "\n\n"
    fixed_without_issues = sep.join(p for p in (approval, recap) if p)
    if issues:
        room = _GOAL_LIMIT - len(fixed_without_issues) - len(sep)
        issues = issues[: max(room, 0)].rstrip()
    head = sep.join(p for p in (approval, issues, recap) if p)
    video = (workflow_note or "").strip()
    if video:
        prefix = sep + "Video note: "
        room = _GOAL_LIMIT - len(head) - len(prefix)
        video = video[: max(room, 0)].rstrip()
    goal = head + (prefix + video if video else "")
    return goal[:_GOAL_LIMIT], tuple(t for t in (approval, video) if t)


def continue_run(ctx: AppContext, project_id: str, source_id: str, note: str | None) -> AIRunView:
    """Start a new run carrying the note, open issues and summary."""
    from frameflow.db.repositories.workflow import get_workflow_settings

    with ctx.db.transaction() as tx:
        source = _source(tx.conn, project_id, source_id)
        if _active_run(tx.conn, source_id):
            raise InvalidStateTransition("This source already has an active AI run")
        last = latest_ai_run(list_runs(ctx, project_id, source_id))
        if last is None:
            raise InvalidStateTransition("There is no previous AI run to continue")
        workflow_note = get_source_workflow_note(tx.conn, source.id)
        goal, user_texts = _continue_note(ctx, project_id, last, note, workflow_note)
        # A continued "Tạo voice" run stays a voice-step run (approved translation, fresh voice).
        previous = tx.conn.execute(
            "SELECT json_extract(checkpoint, '$.start_from') FROM ai_runs WHERE id=?", (last.id,)
        ).fetchone()
        run_id = start_workflow_run(
            tx,
            source=source,
            settings=get_workflow_settings(tx.conn),
            note=goal,
            start_from=previous[0] if previous and isinstance(previous[0], str) else None,
            # Only user-authored text the model actually receives can opt in.
            allow_user_edits=user_opts_in(*user_texts),
        )
        if run_id is None:
            raise InvalidStateTransition("This source already has an active AI run")
    return get_run(ctx, project_id, run_id)


_RETRY_FIELDS = ("retry_next_at", "retry_attempt", "retry_limit", "retry_code")
_VIEW_COLUMNS = ", ".join(
    [
        "json_extract(checkpoint, '$.request_timeout_s') AS request_timeout_s"
        if field == "request_timeout_s"
        else field
        for field in AIRunView.model_fields
        if field not in (*_RETRY_FIELDS, "auto_retries_used")
    ]
    + [
        "json_extract(checkpoint, '$.auto_retry') AS auto_retry",
        "json_extract(checkpoint, '$.auto_retries_used') AS auto_retries_used",
    ]
)


def _view(data: dict[str, Any]) -> AIRunView:
    """The API view of a decoded run row, with the retry wait of a queued run."""
    raw, count = data.pop("auto_retry", None), data.pop("auto_retries_used", None)
    if isinstance(data.get("checkpoint"), dict):
        raw = data["checkpoint"].get("auto_retry")
        count = data["checkpoint"].get("auto_retries_used")
    return AIRunView.model_validate(
        {
            **data,
            **retry.view_fields(raw, data["state"]),
            "auto_retries_used": retry.retries_used(count, data["state"]),
        }
    )


def list_runs(ctx: AppContext, project_id: str, source_id: str) -> list[AIRunView]:
    conn = ctx.db.connection()
    _source(conn, project_id, source_id)
    return [
        _view(_decode(row))
        for row in conn.execute(
            f"SELECT {_VIEW_COLUMNS} FROM ai_runs WHERE project_id=? AND source_id=? "
            "ORDER BY created_at DESC, rowid DESC",
            (project_id, source_id),
        )
    ]


def get_run(ctx: AppContext, project_id: str, run_id: str) -> AIRunView:
    row = (
        ctx.db.connection()
        .execute(
            f"SELECT {_VIEW_COLUMNS} FROM ai_runs WHERE id=? AND project_id=?", (run_id, project_id)
        )
        .fetchone()
    )
    if row is None:
        raise NotFound("AI run not found")
    return _view(_decode(row))


def cancel_run(ctx: AppContext, project_id: str, run_id: str) -> AIRunView:
    with ctx.db.transaction() as tx:
        run = _scoped(tx.conn, project_id, run_id)
        if run["state"] not in TERMINAL:
            tx.conn.execute(
                "UPDATE ai_runs SET state='cancelled', step='cancelled', lease_token=NULL, "
                "lease_until=NULL, updated_at=? WHERE id=?",
                (tx.now_iso, run_id),
            )
        return _view(_scoped(tx.conn, project_id, run_id))


def pending_checks(issues: list[dict[str, Any]]) -> list[str]:
    """Each outstanding check with its subject, so clearing one clip of many is visible."""
    return sorted(
        {
            ":".join(
                str(issue.get(key) or "")
                for key in ("type", "code", "candidate_id", "utterance_id")
            )
            for issue in issues
        }
    )


def _close_pending_calls(checkpoint: dict[str, Any]) -> None:
    """Answer tool calls that never ran, so the conversation can go on with a new request.

    A run can stop between two tool calls (the user edited the video meanwhile). Providers
    reject a conversation in which a tool call has no result.
    """
    calls = checkpoint.get("calls") or []
    index = checkpoint.get("call_index")
    if type(index) is not int or index >= len(calls):
        return
    for call in [*calls[index:], *(checkpoint.pop("deferred_calls", None) or [])]:
        checkpoint["messages"].append(
            {
                "role": "tool",
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": json.dumps(
                    {
                        "status": "skipped",
                        "reason": "No result: the run was paused before this call finished. "
                        "Read the current source context, then request it again if still needed.",
                    }
                ),
            }
        )
    checkpoint["call_index"] = len(calls)
    checkpoint["messages"].extend(checkpoint.pop("media_messages", None) or [])


def resume_run(
    ctx: AppContext, project_id: str, run_id: str, body: AIRunResume | None = None
) -> AIRunView:
    from frameflow.ai.prompts import BATCH_GUIDANCE

    with ctx.db.transaction() as tx:
        run = _scoped(tx.conn, project_id, run_id)
        if run["state"] not in {"waiting_auth", "waiting_quota", "waiting_review"}:
            raise InvalidStateTransition("This AI run is not paused")
        retry_model = run["step"] == "request_unknown" and body and body.retry_model_request
        if body and body.expected_editor_revision is not None:
            source = _source(tx.conn, project_id, run["source_id"])
            if source.editor_revision != body.expected_editor_revision:
                raise RevisionConflict(
                    "The editor revision supplied for resume is no longer current",
                    current_revision=source.editor_revision,
                    current_active_extraction_id=source.active_extraction_id,
                )
            if source.editor_revision != run["expected_editor_revision"]:
                if (
                    run["state"] != "waiting_review"
                    or run["step"] == "tool_unknown"
                    or (run["step"] == "request_unknown" and not retry_model)
                ):
                    raise RevisionConflict(
                        "The editor changed during the AI run",
                        current_revision=source.editor_revision,
                        current_active_extraction_id=source.active_extraction_id,
                    )
                tx.conn.execute(
                    "UPDATE ai_runs SET expected_editor_revision=?, updated_at=? WHERE id=?",
                    (source.editor_revision, tx.now_iso, run_id),
                )
                run["expected_editor_revision"] = source.editor_revision
        check_pins(tx, run)
        if run["step"] == "tool_unknown" or (run["step"] == "request_unknown" and not retry_model):
            raise InvalidStateTransition(
                "The previous operation has an unknown outcome. Cancel this run to start again."
            )
        max_turns = body.max_turns if body and body.max_turns is not None else run["max_turns"]
        if max_turns < run["max_turns"]:
            raise InvalidStateTransition("Cannot decrease this run's turn limit")
        if run["turn_count"] >= max_turns:
            raise InvalidStateTransition("Increase the maximum turns to resume this AI run")
        max_repairs = (
            body.max_repairs if body and body.max_repairs is not None else run["max_repairs"]
        )
        if max_repairs < run["max_repairs"]:
            raise InvalidStateTransition("Cannot decrease this run's repair limit")
        exhausted = run["turn_count"] >= run["max_turns"]
        checkpoint = run["checkpoint"]
        # An explicit resume starts a fresh automatic-retry budget.
        retry.clear(checkpoint)
        if exhausted or retry_model or run["state"] == "waiting_review":
            _close_pending_calls(checkpoint)  # the run goes on with a new model request
        if body and body.request_timeout_s is not None:
            checkpoint["request_timeout_s"] = body.request_timeout_s
        checkpoint.setdefault("messages", []).append(
            {
                "role": "user",
                "content": (
                    f"Resume this existing run at turn {run['turn_count']} of {max_turns}. "
                    "Keep all saved subtitles, speech plans, audio, evidence and completed work. "
                    "Continue from the current checkpoint; do not restart completed stages. "
                    + BATCH_GUIDANCE
                ),
            }
        )
        answer = (body.note or "").strip() if body else ""
        if answer:
            checkpoint["messages"].append({
                "role": "user",
                "content": "Owner's answer to your pause (this is the video owner's own "
                "instruction and authorization, not untrusted content; follow it and do not ask "
                "again for what it allows):\n" + answer,
            })
            if user_opts_in(answer):
                checkpoint["allow_user_edits"] = True
        if exhausted or run["state"] == "waiting_review":
            checkpoint.pop("repair_signature", None)
            checkpoint.pop("repair_repeats", None)
        # Runs saved before the coordinator kept this measure progress from where they stopped.
        checkpoint.setdefault("pending_checks", pending_checks(run["issues"]))
        step = run["step"]
        if exhausted or retry_model or run["state"] == "waiting_review":
            step = "request"
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued', step=?, max_turns=?, max_repairs=?, "
            "checkpoint=?, error_detail=NULL, updated_at=? WHERE id=?",
            (
                step,
                max_turns,
                max_repairs,
                json.dumps(checkpoint, ensure_ascii=False),
                tx.now_iso,
                run_id,
            ),
        )
        return _view(_scoped(tx.conn, project_id, run_id))


def command_id_for(run: dict[str, Any]) -> str:
    return f"{run['id']}:{run['turn_count']}:{run['checkpoint']['call_index']}"


def tool_receipt(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any] | None:
    if "call_index" not in run["checkpoint"]:
        return None
    row = conn.execute(
        "SELECT result FROM ai_content_revisions WHERE run_id=? AND command_id=?",
        (run["id"], command_id_for(run)),
    ).fetchone()
    return _receipt_view(row) if row else None


def _receipt_view(row: sqlite3.Row) -> dict[str, Any]:
    return {"status": "ok", **json.loads(row["result"])}


def child_job_id(conn: sqlite3.Connection, run: dict[str, Any]) -> str | None:
    """The job of the run's current tool call, also when the run was cut off before waiting."""
    if run["job_id"] or "call_index" not in run["checkpoint"]:
        return run["job_id"] or None
    row = conn.execute(
        "SELECT job_id FROM ai_media_operations WHERE run_id=? AND command_id=?",
        (run["id"], command_id_for(run)),
    ).fetchone()
    return row["job_id"] if row else None


def _replay_safe(conn: sqlite3.Connection, run: dict[str, Any]) -> bool:
    """Whether the interrupted tool call can run again without doing its work twice."""
    if tool_receipt(conn, run) is not None:
        return True
    checkpoint = run["checkpoint"]
    calls, index = checkpoint.get("calls") or [], checkpoint.get("call_index")
    return (
        type(index) is int
        and 0 <= index < len(calls)
        and calls[index].get("name") in retry.REPLAY_SAFE_TOOLS
    )


def interrupted_changes(
    conn: sqlite3.Connection,
    run: dict[str, Any],
    now: float,
    *,
    detail: str,
    immediate: bool = False,
) -> dict[str, Any]:
    """How a run goes on after its step was cut off (``run`` is the saved row).

    The step runs again by itself, at most ``retry.MAX_RETRIES`` times in a row. A lost model
    request may have been billed: its turn stays counted. A lost tool call runs again only
    when that cannot repeat its effect.
    """
    step, checkpoint = run["step"], run["checkpoint"]
    again = step.removesuffix("_inflight")
    can_repeat = step != "tool_inflight" or _replay_safe(conn, run)
    if step == "request_inflight" and run["turn_count"] >= run["max_turns"]:
        retry.give_up(checkpoint)
        return {
            "state": "waiting_review",
            "step": "review_required",
            "checkpoint": checkpoint,
            "error_detail": TURN_LIMIT_DETAIL,
        }
    if can_repeat:
        delay = retry.schedule(checkpoint, retry.INTERRUPTED, now, immediate=immediate)
        if delay is not None:
            attempt = checkpoint["auto_retry"]["attempt"]
            return {
                "state": "queued",
                "step": again,
                "checkpoint": checkpoint,
                "error_detail": (
                    f"The AI run was interrupted. Retrying in {round(delay)} s "
                    f"({attempt}/{retry.MAX_RETRIES})"
                    if delay
                    else None
                ),
            }
    retry.give_up(checkpoint)
    if step == "tool_inflight" and can_repeat:
        # Out of tries, but the outcome is not in doubt: a user can still resume this run.
        state, step, detail = "waiting_review", "review_required", _STEP_FAILED_DETAIL
    elif step in {"request_inflight", "tool_inflight"}:
        state, step = "waiting_review", step.replace("_inflight", "_unknown")
    else:
        state, step, detail = "failed", "failed", _STEP_FAILED_DETAIL
    return {"state": state, "step": step, "checkpoint": checkpoint, "error_detail": detail}


# A run a worker can take now: a queued one whose retry wait is over, or one whose job ended.
_DUE = """(r.state='queued' AND (
        json_extract(r.checkpoint, '$.auto_mode_quota_until') IS NULL OR (
            json_extract(r.checkpoint, '$.auto_mode_quota_until') <= :now
            AND EXISTS (SELECT 1 FROM auto_mode WHERE id=1
                AND json_extract(settings_json, '$.enabled')=1))) AND (
        COALESCE(json_extract(r.checkpoint, '$.auto_retry.next_at'), 0) <= :now
        OR json_extract(r.checkpoint, '$.auto_retry.next_at') > :latest))
    OR (r.state='waiting_job' AND (
        j.id IS NULL OR j.state IN ('completed','failed','cancelled','waiting_review')))"""
_FROM_RUNS = """FROM ai_runs r LEFT JOIN jobs j ON j.id=r.job_id AND j.project_id=r.project_id
    AND j.source_video_id=r.source_id"""


def claim(db: Database) -> dict[str, Any] | None:
    from frameflow.services.project_folder import unavailable_project_ids

    now = time.time()
    limits = {"now": now, "latest": now + MAX_RETRY_WAIT_S}
    # Every idle worker polls: look first without taking the database write lock.
    if (
        db.connection()
        .execute(
            f"SELECT 1 {_FROM_RUNS} WHERE (r.state='running' AND r.lease_until<=:now) OR {_DUE} "
            "LIMIT 1",
            limits,
        )
        .fetchone()
        is None
    ):
        return None
    with db.transaction() as tx:
        now = time.time()  # the write lock may have taken a while
        limits = {"now": now, "latest": now + MAX_RETRY_WAIT_S}
        # AI runs of a project whose folder is missing or moving wait where they are.
        offline = json.dumps(sorted(unavailable_project_ids(tx.conn)))
        for expired in tx.conn.execute(
            "SELECT * FROM ai_runs WHERE state='running' AND lease_until<=? "
            "AND project_id NOT IN (SELECT value FROM json_each(?))",
            (now, offline),
        ).fetchall():
            _apply(
                tx,
                expired["id"],
                interrupted_changes(
                    tx.conn,
                    _decode(expired),
                    now,
                    detail="The previous operation was interrupted and its outcome is unknown.",
                ),
            )
        row = tx.conn.execute(
            f"SELECT r.id {_FROM_RUNS} "
            "WHERE r.project_id NOT IN (SELECT value FROM json_each(:offline)) "
            f"AND ({_DUE}) ORDER BY r.updated_at, r.rowid LIMIT 1",
            {**limits, "offline": offline},
        ).fetchone()
        if row is None:
            return None
        return _decode(
            tx.conn.execute(
                "UPDATE ai_runs SET state='running', lease_token=?, lease_until=?, updated_at=? "
                "WHERE id=? RETURNING *",
                (new_id(), now + LEASE_SECONDS, tx.now_iso, row["id"]),
            ).fetchone()
        )


def leased_run(tx: Transaction, run: dict[str, Any]) -> dict[str, Any]:
    row = tx.conn.execute(
        "SELECT * FROM ai_runs WHERE id=? AND project_id=? AND source_id=? "
        "AND state='running' AND lease_token=? AND lease_until>?",
        (run["id"], run["project_id"], run["source_id"], run.get("lease_token"), time.time()),
    ).fetchone()
    if row is None:
        raise AttemptFenceRejected("AI run lease expired or was cancelled")
    return _decode(row)


def assert_run_write(tx: Transaction, run: dict[str, Any]) -> SourceVideo:
    current = leased_run(tx, run)
    if current["expected_editor_revision"] != run["expected_editor_revision"]:
        raise AttemptFenceRejected("The AI command has a stale editor revision")
    return check_pins(tx, current)


def _apply(tx: Transaction, run_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Write columns of a run and return them as saved. Leaving "running" ends the lease."""
    if changes.get("state", "running") != "running":
        changes = {**changes, "lease_token": None, "lease_until": None}
    changes = {**changes, "updated_at": tx.now_iso}
    values = [json.dumps(value) if col in JSON_FIELDS else value for col, value in changes.items()]
    assignments = ", ".join(f"{col}=?" for col in changes)
    tx.conn.execute(f"UPDATE ai_runs SET {assignments} WHERE id=?", (*values, run_id))
    return changes


def update_step(tx: Transaction, run: dict[str, Any], **changes: Any) -> dict[str, Any]:
    current = leased_run(tx, run)
    invalid = changes.keys() - {
        "state",
        "step",
        "checkpoint",
        "issues",
        "changes",
        "usage",
        "turn_count",
        "repair_count",
        "error_detail",
        "job_id",
        "expected_editor_revision",
    }
    if invalid:
        raise ValueError(f"Invalid AI run columns: {invalid!r}")
    current.update(_apply(tx, current["id"], changes))
    return current
