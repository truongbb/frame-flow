"""Focused database-backed coverage of Auto mode's action seam."""

import json
from datetime import timedelta
from types import SimpleNamespace

pytest_plugins = ("tests.engine.ai.test_runs",)


def test_source_without_run_is_started(run_context, make_source_video):
    from frameflow.services.auto_mode_actions import next_action

    ctx, _create = run_context
    source = make_source_video(source_status="downloaded")
    action = next_action(ctx, source.id, now=ctx.clock.now())
    assert action.kind == "start_source"
    assert action.revision == source.editor_revision


def test_cancelled_run_is_never_restarted(run_context, make_source_video):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source = make_source_video(source_status="downloaded")
    run = create(source)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_runs SET state='cancelled',step='cancelled' WHERE id=?", (run.id,))
    action = next_action(ctx, source.id)
    assert action.kind == "cancelled"
    assert not action.actionable


def test_running_job_occupies_the_video_slot(app_context, make_source_video, make_job):
    from frameflow.services.auto_mode_actions import next_action

    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="extract", state="running")
    action = next_action(app_context, source.id)
    assert action.kind == "running"


def test_quota_marker_on_queued_run_is_waiting_quota(run_context, make_source_video):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source = make_source_video(source_status="downloaded")
    run = create(source)
    deadline = ctx.clock.now() + timedelta(minutes=40)
    checkpoint = {"auto_mode_quota_until": deadline.timestamp(), "auto_retry": {"next_at": deadline.timestamp()}}
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued',checkpoint=? WHERE id=?",
            (json.dumps(checkpoint), run.id),
        )
    action = next_action(ctx, source.id, now=ctx.clock.now())
    assert action.kind == "waiting_quota"
    assert action.resume_at == deadline


def test_waiting_review_stays_human_owned(run_context, make_source_video):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source = make_source_video(source_status="downloaded")
    run = create(source)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE ai_runs SET state='waiting_review' WHERE id=?", (run.id,))
    action = next_action(ctx, source.id)
    assert action.kind == "needs_human"
    assert action.target == run.id


def test_failed_job_is_retryable_only_for_transient_code(
    app_context, make_source_video, make_job
):
    from frameflow.services.auto_mode_actions import next_action

    source = make_source_video(source_status="downloaded")
    job = make_job(source_video_id=source.id, kind="extract", state="failed")
    with app_context.db.transaction() as tx:
        tx.conn.execute("UPDATE jobs SET error_code=? WHERE id=?", ("SOURCE_NETWORK_ERROR", job.id))
    action = next_action(app_context, source.id)
    assert action.kind == "retry_job"
    assert action.target == job.id


def test_failed_job_with_auth_error_needs_human(app_context, make_source_video, make_job):
    from frameflow.services.auto_mode_actions import next_action

    source = make_source_video(source_status="downloaded")
    job = make_job(source_video_id=source.id, kind="extract", state="failed")
    with app_context.db.transaction() as tx:
        tx.conn.execute("UPDATE jobs SET error_code=? WHERE id=?", ("SOURCE_AUTH_REQUIRED", job.id))
    assert next_action(app_context, source.id).kind == "needs_human"


def test_retry_ai_uses_continue_run(app_context, make_source_video, monkeypatch):
    from frameflow.ai import runs
    from frameflow.services.auto_mode_actions import apply_action, next_action

    source = make_source_video(source_status="downloaded")
    called = []
    monkeypatch.setattr(runs, "continue_run", lambda *args: called.append(args))
    action = SimpleNamespace(kind="retry_ai", actionable=True, revision=source.editor_revision, target="run")
    # The adapter requires a failed run to be present and will call the public continue service.
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,created_at,updated_at) "
            "VALUES('run-failed',?,?, 'missing',1,'{}',?,'failed','failed',20,3,'ai_auto',?,?)",
            (source.project_id, source.id, source.editor_revision, tx.now_iso, tx.now_iso),
        )
    action = next_action(app_context, source.id)
    assert action.kind == "retry_ai"
    assert apply_action(app_context, source.id, action) is True
    assert called and called[0][2] == source.id


def test_quota_switch_uses_enabled_alternate_and_is_idempotent(run_context, make_source_video):
    from frameflow.ai.connections import create_connection
    from frameflow.api.schemas.ai_connections import AIConnectionCreate
    from frameflow.services.auto_mode_actions import apply_action, next_action

    ctx, create = run_context
    alternate = create_connection(ctx, AIConnectionCreate(label="Alternate", model="other"))
    source = make_source_video(source_status="downloaded")
    run = create(source)
    deadline = ctx.clock.now() + timedelta(minutes=30)
    checkpoint = {"auto_mode_quota_until": deadline.timestamp(), "auto_retry": {"next_at": deadline.timestamp()}}
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued', checkpoint=? WHERE id=?",
            (json.dumps(checkpoint), run.id),
        )

    action = next_action(ctx, source.id, allow_connection_switch=True)
    assert action.kind == "switch_connection" and action.target == alternate.id
    assert apply_action(ctx, source.id, action) is True
    row = ctx.db.connection().execute("SELECT connection_id,checkpoint FROM ai_runs WHERE id=?", (run.id,)).fetchone()
    assert row["connection_id"] == alternate.id
    assert "auto_mode_quota_until" not in json.loads(row["checkpoint"])
    assert apply_action(ctx, source.id, action) is False


def test_quota_switch_disabled_keeps_waiting(run_context, make_source_video):
    from frameflow.ai.connections import create_connection
    from frameflow.api.schemas.ai_connections import AIConnectionCreate
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    create_connection(ctx, AIConnectionCreate(label="Alternate", model="other"))
    source = make_source_video(source_status="downloaded")
    run = create(source)
    deadline = ctx.clock.now() + timedelta(minutes=30)
    checkpoint = {"auto_mode_quota_until": deadline.timestamp()}
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued',checkpoint=? WHERE id=?",
            (json.dumps(checkpoint), run.id),
        )
    action = next_action(ctx, source.id, allow_connection_switch=False, now=ctx.clock.now())
    assert action.kind == "waiting_quota" and action.resume_at == deadline


def test_ai_claim_honors_quota_hold_even_when_auto_mode_is_off(run_context, make_source_video, monkeypatch):
    from frameflow.ai import runs
    from frameflow.domain.auto_mode import AutoModeSettings
    from frameflow.services.auto_mode import save_settings

    ctx, create = run_context
    save_settings(ctx, AutoModeSettings(enabled=True))
    source = make_source_video(source_status="downloaded")
    run = create(source)
    deadline = ctx.clock.now() + timedelta(minutes=30)
    checkpoint = {"auto_mode_quota_until": deadline.timestamp(), "auto_retry": {"next_at": deadline.timestamp()}}
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='queued',checkpoint=? WHERE id=?",
            (json.dumps(checkpoint), run.id),
        )
    monkeypatch.setattr(runs.time, "time", lambda: deadline.timestamp() - 1)
    assert runs.claim(ctx.db) is None
    save_settings(ctx, AutoModeSettings(enabled=False))
    assert runs.claim(ctx.db) is None
    monkeypatch.setattr(runs.time, "time", lambda: deadline.timestamp() + 1)
    assert runs.claim(ctx.db) is None
    save_settings(ctx, AutoModeSettings(enabled=True))
    claimed = runs.claim(ctx.db)
    assert claimed is not None and claimed["id"] == run.id


def test_current_preview_exports_once(
    run_context, project, bundled_test_font, make_artifact, monkeypatch
):
    from frameflow.api.routes import render as render_routes
    from frameflow.db.repositories.artifacts import mark_artifacts_stale
    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.jobs.service import start_attempt, transition_job
    from frameflow.services.auto_mode_actions import apply_action, next_action
    from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
    from render_fixtures import RENDERER, build_render_ready_source

    ctx, create = run_context
    source = build_render_ready_source(ctx.db, project, b"test source bytes").source
    run = create(source)
    preview = make_artifact(
        kind="render", rel_path="preview.mp4", content=b"preview", source_video_id=source.id
    )
    prepared = prepare_render_inputs(ctx.db, project)
    with ctx.db.transaction() as tx:
        _, job = create_render_snapshot_and_job(
            tx,
            project=project,
            source_id=source.id,
            expected_editor_revision=source.editor_revision,
            voice_artifact_ids=None,
            purpose="preview",
            prepared=prepared,
            renderer=RENDERER,
        )
        start_attempt(tx, job.id)
        transition_job(
            tx,
            job.id,
            JobState.completed,
            attempt_state=JobAttemptState.completed,
            output_artifact_id=preview.id,
        )
        tx.conn.execute("UPDATE ai_runs SET state='completed' WHERE id=?", (run.id,))
    monkeypatch.setattr(render_routes, "renderer", lambda _ctx: RENDERER)

    action = next_action(ctx, source.id)
    assert action.kind == "export"
    with ctx.db.transaction() as tx:
        mark_artifacts_stale(tx, [preview.id])
    assert apply_action(ctx, source.id, action) is False
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE artifacts SET status='ready' WHERE id=?", (preview.id,))
    assert apply_action(ctx, source.id, action) is True
    assert apply_action(ctx, source.id, action) is False
    queued = ctx.db.connection().execute(
        "SELECT COUNT(*) FROM jobs WHERE source_video_id=? AND kind='render' AND state='queued'",
        (source.id,),
    ).fetchone()[0]
    assert queued == 1


def test_quality_review_resumes_when_content_is_ai_owned(run_context, source_with_active_set):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source, _segment = source_with_active_set
    run = create(source)
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='waiting_review',step='review_required',issues=? WHERE id=?",
            (json.dumps([{"type": "audio_review_required"}]), run.id),
        )
    action = next_action(ctx, source.id)
    assert action.kind == "resume_review"
    assert action.target == run.id


def test_approved_segment_keeps_review_human_owned(run_context, source_with_active_set):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source, segment = source_with_active_set
    run = create(source)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE segments SET review_status='approved' WHERE id=?", (segment.id,))
        tx.conn.execute(
            "UPDATE ai_runs SET state='waiting_review',step='review_required',issues=? WHERE id=?",
            (json.dumps([{"type": "audio_review_required"}]), run.id),
        )
    action = next_action(ctx, source.id)
    assert action.kind == "needs_human"
    assert action.detail == "human_review_required"
