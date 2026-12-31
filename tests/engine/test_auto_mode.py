import json
from datetime import UTC, datetime, timedelta

pytest_plugins = ("tests.engine.ai.test_runs",)


def _enable(ctx, *, limit=10):
    from frameflow.domain.auto_mode import AutoModeSettings
    from frameflow.services.auto_mode import save_settings

    return save_settings(
        ctx,
        AutoModeSettings(
            enabled=True,
            max_concurrent_videos=limit,
            allow_connection_switch=False,
            time_limit_hours=3,
        ),
    )


def _seed_item(ctx, source, *, started_at, status="active"):
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO auto_mode_items(source_id,project_id,status,started_at,updated_at,"
            "fingerprint,detail,next_attempt_at,last_action,attempts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (source.id, source.project_id, status, started_at, tx.now_iso, "old", "old", None, None, 0),
        )


def test_tick_persists_expired_video_without_invoking_apply_action(
    app_context, project, make_source_video, monkeypatch
):
    from frameflow.services import auto_mode_actions
    from frameflow.services.auto_mode import AutoModeWorker

    source = make_source_video()
    _enable(app_context)
    _seed_item(app_context, source, started_at="2026-12-11T04:00:00.000Z")
    calls = []
    monkeypatch.setattr(
        auto_mode_actions,
        "next_action", lambda *args, **kwargs: auto_mode_actions.AutoAction(
            "retry_job", fingerprint="fp", detail="retryable_failure"
        ),
    )
    monkeypatch.setattr(auto_mode_actions, "apply_action", lambda *args, **kwargs: calls.append(1))

    AutoModeWorker(app_context).tick()

    row = app_context.db.connection().execute(
        "SELECT status, detail FROM auto_mode_items WHERE source_id=?", (source.id,)
    ).fetchone()
    assert row is not None
    assert row["status"] == "gave_up"
    assert calls == []


def test_tick_persists_wait_quota_and_resume_time(
    app_context, project, make_source_video, monkeypatch
):
    from frameflow.services import auto_mode_actions
    from frameflow.services.auto_mode import AutoModeWorker

    source = make_source_video()
    _enable(app_context)
    resume_at = app_context.clock.now() + timedelta(minutes=15)
    monkeypatch.setattr(
        auto_mode_actions,
        "next_action",
        lambda *args, **kwargs: auto_mode_actions.AutoAction(
            "waiting_quota", fingerprint="quota", detail="provider quota", resume_at=resume_at
        ),
    )
    monkeypatch.setattr(
        auto_mode_actions,
        "apply_action",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("quota wait must not apply")),
    )

    AutoModeWorker(app_context).tick()

    row = app_context.db.connection().execute(
        "SELECT status, next_attempt_at FROM auto_mode_items WHERE source_id=?", (source.id,)
    ).fetchone()
    assert row is not None
    assert row["status"] == "quota_wait"
    from frameflow.domain.time import format_utc

    assert row["next_attempt_at"] == format_utc(resume_at)


def test_tick_honors_global_video_cap_in_fifo_order(
    app_context, make_source_video, monkeypatch
):
    from frameflow.services import auto_mode_actions
    from frameflow.services.auto_mode import AutoModeWorker

    first = make_source_video()
    second = make_source_video()
    _enable(app_context, limit=1)
    applied = []
    monkeypatch.setattr(
        auto_mode_actions,
        "next_action",
        lambda _ctx, source_id, **kwargs: auto_mode_actions.AutoAction(
            "start_source", fingerprint=source_id, detail="queued_source"
        ),
    )
    monkeypatch.setattr(
        auto_mode_actions,
        "apply_action",
        lambda _ctx, source_id, action: applied.append(source_id) or True,
    )

    AutoModeWorker(app_context).tick()

    assert applied == [first.id]
    rows = app_context.db.connection().execute(
        "SELECT source_id,status FROM auto_mode_items ORDER BY started_at,source_id"
    ).fetchall()
    assert [(row["source_id"], row["status"]) for row in rows] == [(first.id, "active")]
    assert second.id not in applied


def test_restart_keeps_persisted_backoff_until_due(
    app_context, project, make_source_video, monkeypatch
):
    from frameflow.domain.time import format_utc
    from frameflow.services import auto_mode_actions
    from frameflow.services.auto_mode import AutoModeWorker

    source = make_source_video()
    _enable(app_context)
    due = app_context.clock.now() + timedelta(minutes=2)
    _seed_item(app_context, source, started_at=format_utc(app_context.clock.now()), status="retry_wait")
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE auto_mode_items SET fingerprint='same',next_attempt_at=? WHERE source_id=?",
            (format_utc(due), source.id),
        )
    applied = []
    monkeypatch.setattr(
        auto_mode_actions,
        "next_action",
        lambda *args, **kwargs: auto_mode_actions.AutoAction(
            "retry_job", fingerprint="same", detail="retryable_failure"
        ),
    )
    monkeypatch.setattr(
        auto_mode_actions,
        "apply_action",
        lambda *args, **kwargs: applied.append(True) or True,
    )

    # A newly constructed worker represents a process restart; the deadline lives in SQLite.
    AutoModeWorker(app_context).tick()
    assert applied == []
    app_context.clock.advance(2 * 60 * 1000)
    AutoModeWorker(app_context).tick()

    assert applied == [True]


def test_disabled_mode_and_cancelled_or_human_items_never_apply(
    app_context, make_source_video, monkeypatch
):
    from frameflow.domain.auto_mode import AutoModeSettings
    from frameflow.services import auto_mode_actions
    from frameflow.services.auto_mode import AutoModeWorker, save_settings

    cancelled = make_source_video()
    human = make_source_video()
    applied = []
    monkeypatch.setattr(
        auto_mode_actions,
        "next_action",
        lambda _ctx, source_id, **kwargs: auto_mode_actions.AutoAction(
            "cancelled" if source_id == cancelled.id else "needs_human",
            fingerprint=source_id,
            detail="cancelled" if source_id == cancelled.id else "user_owned_settings",
        ),
    )
    monkeypatch.setattr(
        auto_mode_actions,
        "apply_action",
        lambda *args, **kwargs: applied.append(True) or True,
    )
    save_settings(
        app_context,
        AutoModeSettings(enabled=False, max_concurrent_videos=2, allow_connection_switch=False, time_limit_hours=3),
    )
    AutoModeWorker(app_context).tick()
    assert applied == []
    assert app_context.db.connection().execute("SELECT COUNT(*) FROM auto_mode_items").fetchone()[0] == 0

    _enable(app_context)
    AutoModeWorker(app_context).tick()
    rows = {
        row["source_id"]: (row["status"], row["detail"])
        for row in app_context.db.connection().execute(
            "SELECT source_id,status,detail FROM auto_mode_items"
        )
    }
    assert rows[cancelled.id] == ("needs_human", "cancelled")
    assert rows[human.id] == ("needs_human", "user_owned_settings")
    assert applied == []


def test_api_settings_default_off_save_and_validate(api_client):
    got = api_client.get("/auto-mode")
    assert got.status_code == 200
    assert got.json()["settings"] == {
        "enabled": False,
        "max_concurrent_videos": 10,
        "allow_connection_switch": False,
        "time_limit_hours": 3,
    }

    saved = api_client.put(
        "/auto-mode",
        json={
            "enabled": True,
            "max_concurrent_videos": 4,
            "allow_connection_switch": True,
            "time_limit_hours": 1.5,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["enabled"] is True
    assert saved.json()["settings"]["max_concurrent_videos"] == 4

    invalid = api_client.put(
        "/auto-mode",
        json={
            "enabled": True,
            "max_concurrent_videos": 51,
            "allow_connection_switch": False,
            "time_limit_hours": 0.1,
        },
    )
    assert invalid.status_code == 422
    assert api_client.get("/auto-mode").json()["settings"]["max_concurrent_videos"] == 4


def test_quota_resume_hint_gets_fifteen_minute_safety_buffer(
    run_context, project, make_source_video
):
    from frameflow.services.auto_mode_actions import next_action

    ctx, create = run_context
    source = make_source_video()
    run = create(source)
    reset = ctx.clock.now() + timedelta(minutes=30)
    checkpoint = {"auto_retry": {"next_at": reset.timestamp()}}
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='waiting_quota',checkpoint=? WHERE id=?",
            (json.dumps(checkpoint), run.id),
        )

    action = next_action(ctx, source.id, now=ctx.clock.now())

    assert action.kind == "waiting_quota"
    assert action.resume_at >= reset + timedelta(minutes=15)


def test_quota_helper_uses_only_exhausted_known_provider_markers(monkeypatch):
    from frameflow.ai.usage import QuotaLimit, QuotaWindow, UsageSnapshot
    from frameflow.services import auto_mode_quota

    now = datetime(2026, 12, 11, 8, tzinfo=UTC)
    reset = now + timedelta(hours=1)
    monkeypatch.setattr(
        auto_mode_quota,
        "get_snapshot",
        lambda _connection_id: UsageSnapshot(
            kind="gemini",
            requests=QuotaLimit(limit=10, remaining=2, resets_at=reset.isoformat()),
            windows=(QuotaWindow("primary", used_percent=99, resets_at=reset.isoformat()),),
        ),
    )
    # A future reset alone is not proof of exhaustion: remaining requests and <100% usage
    # must not lengthen the wait.
    safe = auto_mode_quota.quota_resume_at("connection", now)
    assert safe == now + timedelta(minutes=25)

    monkeypatch.setattr(
        auto_mode_quota,
        "get_snapshot",
        lambda _connection_id: UsageSnapshot(
            kind="gemini",
            requests=QuotaLimit(limit=10, remaining=0, resets_at=reset.isoformat()),
            windows=(QuotaWindow("primary", used_percent=100, resets_at=reset.isoformat()),),
        ),
    )
    guarded = auto_mode_quota.quota_resume_at("connection", now)
    assert guarded == reset + timedelta(minutes=15)
