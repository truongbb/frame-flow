import json

import pytest
from frameflow.ai import runs
from frameflow.db.repositories.workflow import (
    effective_mode,
    get_workflow_settings,
    put_workflow_settings,
    set_source_workflow,
)
from frameflow.domain.workflow import WorkflowMode, WorkflowSettings
from frameflow.errors import ValidationFailed
from pydantic import ValidationError

pytest_plugins = ("tests.engine.ai.test_runs",)


def test_default_mode_and_override(app_db, make_source_video):
    s = make_source_video()
    assert get_workflow_settings(app_db.connection()) == WorkflowSettings()
    with app_db.transaction() as tx:
        put_workflow_settings(
            tx, WorkflowSettings(default_mode="ai_auto", ai_connection_id="c1", max_repairs=7)
        )
    saved = get_workflow_settings(app_db.connection())
    assert saved.default_mode == WorkflowMode.ai_auto
    assert (saved.ai_connection_id, saved.max_turns, saved.max_repairs) == ("c1", 40, 7)
    assert effective_mode(app_db.connection(), s.id) == "ai_auto"
    with app_db.transaction() as tx:
        set_source_workflow(tx, s.id, mode=WorkflowMode.manual, note="keep")
    assert effective_mode(app_db.connection(), s.id) == "manual"
    row = (
        app_db.connection()
        .execute("SELECT workflow_mode, workflow_note FROM source_videos WHERE id=?", (s.id,))
        .fetchone()
    )
    assert tuple(row) == ("manual", "keep")


def test_effective_mode_falls_back_to_default(app_db, make_source_video):
    s = make_source_video()
    assert effective_mode(app_db.connection(), s.id) == "manual"
    with app_db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(default_mode="ai_review"))
        set_source_workflow(tx, s.id, mode="ai_auto", note=None)
    assert effective_mode(app_db.connection(), s.id) == "ai_auto"
    with app_db.transaction() as tx:
        set_source_workflow(tx, s.id, mode=None, note=None)
    assert effective_mode(app_db.connection(), s.id) == "ai_review"


def test_note_length_limit(app_db, make_source_video):
    s = make_source_video()
    with app_db.transaction() as tx:
        set_source_workflow(tx, s.id, mode=None, note="x" * 3000)
    with pytest.raises(ValidationFailed), app_db.transaction() as tx:
        set_source_workflow(tx, s.id, mode=None, note="x" * 3001)
    with pytest.raises(ValidationError):
        WorkflowSettings(max_turns=201)
    with pytest.raises(ValidationError):
        WorkflowSettings(max_repairs=11)


def test_mode_change_does_not_alter_active_run_mode(
    app_db, run_context, source_with_active_set, project
):
    ctx, _ = run_context
    source, _ = source_with_active_set
    with app_db.transaction() as tx:
        run_id = runs.start_mode_run(
            tx,
            source=source,
            mode=WorkflowMode.ai_review,
            settings=WorkflowSettings(ai_connection_id="connection"),
            note=None,
        )
        set_source_workflow(tx, source.id, mode=WorkflowMode.manual, note=None)
    assert run_id
    assert runs.get_run(ctx, project.id, run_id).mode == "ai_review"


def test_workflow_api(api_client, project, project_headers, make_source_video):
    s = make_source_video()
    got = api_client.get("/settings/workflow", headers=project_headers)
    assert got.status_code == 200 and got.json()["default_mode"] == "manual"
    body = {
        "default_mode": "ai_review",
        "ai_connection_id": None,
        "max_turns": 30,
        "max_repairs": 2,
    }
    saved = api_client.put("/settings/workflow", json=body, headers=project_headers).json()
    assert saved == {**body, "voice_engine": "vizip"}
    put = api_client.put(
        f"/sources/{s.id}/workflow", json={"mode": "ai_auto", "note": "go"}, headers=project_headers
    )
    assert put.status_code == 200, put.text
    detail = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert (detail["workflow_mode"], detail["effective_workflow_mode"]) == ("ai_auto", "ai_auto")
    assert detail["workflow_note"] == "go"
    api_client.put(
        f"/sources/{s.id}/workflow", json={"mode": None, "note": None}, headers=project_headers
    )
    detail = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert (detail["workflow_mode"], detail["effective_workflow_mode"]) == (None, "ai_review")
    bad = api_client.put(
        f"/sources/{s.id}/workflow",
        json={"mode": None, "note": "x" * 3001},
        headers=project_headers,
    )
    assert bad.status_code == 422


def _summary(api_client, project_headers, source_id):
    got = api_client.get(f"/sources/{source_id}", headers=project_headers)
    assert got.status_code == 200, got.text
    return got.json()


def _set_run(app_db, run_id, **columns):
    sets = ", ".join(f"{name}=?" for name in columns)
    with app_db.transaction() as tx:
        tx.conn.execute(f"UPDATE ai_runs SET {sets} WHERE id=?", (*columns.values(), run_id))


def test_workflow_status_derivation(
    api_client,
    app_db,
    run_context,
    source_with_active_set,
    project_headers,
    make_job,
    monkeypatch,
):
    from types import SimpleNamespace

    from frameflow.db.repositories.job_inputs import set_job_input
    from frameflow.db.repositories.workflow import set_workflow_blocked
    from frameflow.services import source_view

    source, _ = source_with_active_set
    sid = source.id
    none = _summary(api_client, project_headers, sid)
    assert (none["workflow_status"], none["ai_run"]) == ("none", None)

    with app_db.transaction() as tx:
        run_id = runs.start_mode_run(
            tx,
            source=source,
            mode=WorkflowMode.ai_review,
            settings=WorkflowSettings(ai_connection_id="connection", max_turns=33),
            note=None,
        )
    assert run_id
    for state in ("queued", "running", "waiting_job"):
        _set_run(app_db, run_id, state=state, step="tool")
        got = _summary(api_client, project_headers, sid)
        assert got["workflow_status"] == "ai_running", state
    run = got["ai_run"]
    assert (run["id"], run["mode"], run["state"], run["step"]) == (
        run_id,
        "ai_review",
        "waiting_job",
        "tool",
    )
    assert (run["turn_count"], run["max_turns"]) == (0, 33)
    assert isinstance(run["detail"], str) and run["detail"]  # falls back to the run step

    child = make_job(kind="tts", source_video_id=sid, state="running")
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE jobs SET step=? WHERE id=?", ("AI voice 12 / 26", child.id))
    _set_run(app_db, run_id, job_id=child.id)
    assert _summary(api_client, project_headers, sid)["ai_run"]["detail"] == "AI voice 12 / 26"

    for state in ("waiting_review", "waiting_auth", "waiting_quota"):
        _set_run(app_db, run_id, state=state)
        got = _summary(api_client, project_headers, sid)
        assert got["workflow_status"] == "ai_needs_you", state
        assert got["ai_run"]["state"] == state

    # A paused run says what is left, by type; findings the model wrote without one still count.
    left = [{"type": "audio_review_required", "candidate_id": c} for c in "ab"] + [{"summary": "x"}]
    _set_run(app_db, run_id, state="waiting_review", issues=json.dumps(left))
    got = _summary(api_client, project_headers, sid)
    assert got["ai_run"]["pending"] == {"audio_review_required": 2, "other": 1}
    _set_run(app_db, run_id, state="running")
    assert _summary(api_client, project_headers, sid)["ai_run"]["pending"] == {}

    # A finished run awaits approval until a final render matches the current editor revision.
    _set_run(app_db, run_id, state="completed", step="completed")
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "awaiting_approval"
    assert _summary(api_client, project_headers, sid)["ai_run"]["detail"] is None

    render = make_job(kind="render", source_video_id=sid, state="completed")
    with app_db.transaction() as tx:
        set_job_input(tx, render.id, {"snapshot_id": "snap-1", "purpose": "final"})
    revision = {"value": source.editor_revision}
    monkeypatch.setattr(
        source_view,
        "get_render_snapshot",
        lambda conn, snapshot_id: SimpleNamespace(
            body=SimpleNamespace(editor_revision=revision["value"])
        ),
    )
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "none"
    revision["value"] = source.editor_revision - 1  # stale render
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "awaiting_approval"

    # A completed manual run never awaits approval.
    _set_run(app_db, run_id, mode="manual_tab")
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "none"
    _set_run(app_db, run_id, mode="ai_auto")

    # A blocked hand-off wins over a finished run, but only in an AI mode (I5): a video whose
    # effective mode is manual never shows "Cần cấu hình AI".
    with app_db.transaction() as tx:
        set_workflow_blocked(tx, sid, "ai_config_missing")
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "awaiting_approval"
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE source_videos SET workflow_mode='ai_auto' WHERE id=?", (sid,))
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "ai_config_missing"
    # An active run is the truer status.
    _set_run(app_db, run_id, state="running")
    assert _summary(api_client, project_headers, sid)["workflow_status"] == "ai_running"


def test_set_workflow_blocked_refreshes_source_and_batch(app_db, make_batch, make_source_video):
    from frameflow.db.repositories.batches import get_batch
    from frameflow.db.repositories.workflow import set_workflow_blocked

    batch = make_batch()
    source = make_source_video(batch_id=batch.id)

    def state():
        row = (
            app_db.connection()
            .execute(
                "SELECT updated_at, workflow_blocked FROM source_videos WHERE id=?", (source.id,)
            )
            .fetchone()
        )
        return row[0], row[1], get_batch(app_db.connection(), batch.id).revision

    base_updated, _, base_revision = state()
    with app_db.transaction() as tx:
        set_workflow_blocked(tx, source.id, "ai_config_missing")
    updated, blocked, revision = state()
    assert blocked == "ai_config_missing" and revision == base_revision + 1
    assert updated >= base_updated
    with app_db.transaction() as tx:
        set_workflow_blocked(tx, source.id, "ai_config_missing")  # unchanged: no extra bump
    assert state()[2] == base_revision + 1
    with app_db.transaction() as tx:
        set_workflow_blocked(tx, source.id, None)
    assert state()[1:] == (None, base_revision + 2)
