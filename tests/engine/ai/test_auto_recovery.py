"""AI runs that go on by themselves after a lost reply, a crash or a busy database."""

import json
import sqlite3
import threading
import time
from contextlib import closing

import pytest
from frameflow.ai import retry, runs
from frameflow.ai.contracts import AITurn
from frameflow.ai.coordinator import AICoordinator
from frameflow.api.schemas.ai_runs import AIRunResume
from frameflow.errors import DatabaseBusy, ErrorCode, FrameFlowError, RevisionConflict

from tests.engine.ai.test_runs import _coordinator, _drain

pytest_plugins = ("tests.engine.ai.test_runs",)

_WAITS = (5, 15, 45, 90, 180)
_NON_REPLAYABLE_TOOLS = {"record_review", "set_subtitle_layout", "set_caption_regions"}


def _text(content="Done"):
    return AITurn({"role": "assistant", "content": content}, [], {})


def _tools(*names, **arguments):
    calls = [{"id": f"c{i}", "name": n, "arguments": arguments} for i, n in enumerate(names)]
    return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})


def _lost(**details):
    return FrameFlowError(
        ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Lost", status_code=502, details=details or None
    )


class _Script:
    """A provider that raises or returns each item in turn, then keeps answering in text."""

    def __init__(self, *items):
        self.items, self.calls, self.messages, self.options = list(items), 0, [], []

    def __call__(self, _ctx, _conn, messages, _tools, **options):
        self.calls += 1
        self.messages.append(json.loads(json.dumps(messages)))
        self.options.append(options)
        item = self.items.pop(0) if self.items else _text()
        if isinstance(item, Exception):
            raise item
        return item


def _crash(ctx, run_id, **columns):
    """The process died: the lease of the running step expires without anyone updating it."""
    sets = "".join(f", {name}=?" for name in columns)
    ctx.db.connection().execute(
        f"UPDATE ai_runs SET lease_until=0{sets} WHERE id=?", (*columns.values(), run_id)
    )


# --- requests with an unknown outcome ---


def test_lost_replies_are_retried_five_times_then_wait_for_the_user(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    provider = _Script(*[_lost() for _ in range(6)])
    worker = _coordinator(ctx, provider)
    for number, wait in enumerate(_WAITS, start=1):
        _drain(worker)
        run = runs.get_run(ctx, project.id, view.id)
        assert (run.state, run.step, run.turn_count) == ("queued", "request", number)
        assert (run.retry_code, run.retry_attempt, run.retry_limit) == (
            "MODEL_OUTCOME_UNKNOWN", number, 5
        )
        assert run.error_detail.endswith(f"Retrying in {wait} s ({number}/5)")
        assert run.auto_retries_used is None  # still going
        clock.advance(wait - 1)
        assert not worker.process_once()
        clock.advance(1)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, run.turn_count) == ("waiting_review", "request_unknown", 6)
    assert provider.calls == 6
    assert run.auto_retries_used == 5 and run.retry_next_at is None
    assert runs.list_runs(ctx, project.id, source.id)[0].auto_retries_used == 5
    clock.advance(3600)
    assert not worker.process_once()

    resumed = runs.resume_run(ctx, project.id, view.id, AIRunResume(retry_model_request=True))
    assert resumed.auto_retries_used is None
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


@pytest.mark.parametrize("max_turns", [1, 4])
def test_truncated_batch_reply_counts_usage_and_retries_without_tools(
    run_context, source_with_active_set, project, clock, max_turns
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=max_turns)
    provider = _Script(_lost(response_received=True, usage={"input_tokens": 10, "output_tokens": 7}))
    media = [
        {"type": "audio", "mime_type": "audio/wav", "data_base64": sample * 800_000}
        for sample in "AB"
    ]

    def dispatch(*_args):
        pytest.fail("A truncated evidence reply must not execute tools")

    worker = AICoordinator(
        ctx,
        generate=provider,
        dispatch=dispatch,
        definitions=lambda: [{"name": "apply_segment_changes"}],
        initial_context=lambda *_: [{"role": "user", "content": media}],
        check_completion=lambda *_: {"status": "pass"},
    )
    _drain(worker)
    saved = runs.get_run(ctx, project.id, view.id)
    assert saved.usage == {"input_tokens": 10, "output_tokens": 7}
    # Two chunks go out together: the budget decides how many (the lost one is billed as well).
    assert saved.turn_count == (1 if max_turns == 1 else 2)
    if max_turns == 1:
        assert saved.state == "waiting_review"
        assert provider.calls == 1
        return

    assert (saved.state, saved.retry_code) == ("queued", "MODEL_INVALID_RESPONSE")
    clock.advance(5)
    _drain(worker)
    lost = [part for part in provider.messages[0][0]["content"] if part["type"] == "audio"]
    assert lost in ([media[0]], [media[1]])
    # Only the lost chunk is pending: it is the final batch, so tools stay available.
    retry_request = provider.messages[2]
    assert [part for part in retry_request[0]["content"] if part["type"] == "audio"] == lost
    assert any("cut off" in str(m.get("content")) for m in retry_request)
    assert not any("Do not call tools" in str(m.get("content")) for m in retry_request)
    assert runs.get_run(ctx, project.id, view.id).usage == saved.usage
    assert provider.calls == 3


def test_one_lost_reply_needs_no_user_action(run_context, source_with_active_set, project, clock):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Script(_lost())
    worker = _coordinator(ctx, provider)
    _drain(worker)
    clock.advance(5)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.turn_count, run.auto_retries_used) == ("completed", 2, None)
    assert provider.messages[0] == provider.messages[1]  # the same request again


def test_a_lost_reply_on_the_last_turn_pauses_at_once(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=2)
    provider = _Script(_lost(), _lost())
    worker = _coordinator(ctx, provider)
    _drain(worker)
    clock.advance(5)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.turn_count, provider.calls) == ("waiting_review", 2, 2)
    assert run.error_detail == "The AI run exhausted its model turn limit."
    assert run.auto_retries_used == 1


def test_different_failures_share_one_budget_of_five(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Script(
        _lost(),
        FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "Offline", status_code=502),
        _lost(not_processed=True),
        _lost(response_received=True),
        FrameFlowError(ErrorCode.PROVIDER_RATE_LIMITED, "Busy", status_code=429),
        _lost(),
    )
    worker = _coordinator(ctx, provider)
    for _ in range(7):
        _drain(worker)
        clock.advance(600)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, provider.calls, run.auto_retries_used) == ("waiting_review", 6, 5)
    assert run.turn_count == 3  # only the tries that may have been billed


def test_a_request_that_timed_out_gets_more_time(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Script(_lost(timed_out_s=60.0), _lost(timed_out_s=120), _lost(timed_out_s=240))
    worker = _coordinator(ctx, provider)
    for _ in range(4):
        _drain(worker)
        clock.advance(600)
    assert [o.get("timeout_s") for o in provider.options] == [300, 120, 240, 300]
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_errors_only_the_user_can_fix_make_no_retry(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    for code, details, state in (
        (ErrorCode.PROVIDER_AUTH_FAILED, None, "waiting_auth"),
        (ErrorCode.PROVIDER_RATE_LIMITED, {"auto_retry": False}, "waiting_quota"),
        (ErrorCode.PROVIDER_REQUEST_FAILED, None, "failed"),
    ):
        view = create(source)
        provider = _Script(FrameFlowError(code, "No", status_code=400, details=details))
        _drain(_coordinator(ctx, provider))
        run = runs.get_run(ctx, project.id, view.id)
        assert (run.state, provider.calls, run.auto_retries_used) == (state, 1, None)
        ctx.db.connection().execute("UPDATE ai_runs SET state='cancelled' WHERE id=?", (view.id,))


def test_the_lease_outlives_a_slow_request(
    run_context, source_with_active_set, project, monkeypatch
):
    """Renewal does not depend on the request: a reply may take many leases' time."""
    monkeypatch.setattr(runs, "LEASE_SECONDS", 0.6)
    ctx, create = run_context
    view = create(source_with_active_set[0])
    others = []

    def slow(*_args, **_kwargs):
        for _ in range(6):
            time.sleep(0.3)
            others.append(runs.claim(ctx.db))
        return _text()

    _drain(_coordinator(ctx, slow))
    assert others == [None] * 6
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.turn_count) == ("completed", 1)


def test_heartbeat_retries_after_sqlite_busy(run_context, source_with_active_set, clock):
    ctx, create = run_context
    create(source_with_active_set[0])
    run = runs.claim(ctx.db)
    assert run is not None
    ctx.db.connection().execute("PRAGMA busy_timeout=1")
    waits = []

    with closing(sqlite3.connect(ctx.db.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")

        class Stop:
            def wait(self, delay):
                waits.append(delay)
                if len(waits) == 2:
                    # Model the standard 15 s busy wait without sleeping in this test.
                    clock.advance(15)
                    writer.rollback()
                if len(waits) == 3:
                    return True
                clock.advance(delay)
                return False

        _coordinator(ctx, _Script())._heartbeat(run, Stop())

    assert waits == [10, 1, 10]
    lease_until = ctx.db.connection().execute(
        "SELECT lease_until FROM ai_runs WHERE id=?", (run["id"],)
    ).fetchone()[0]
    assert lease_until == pytest.approx(clock.time() + runs.LEASE_SECONDS)


# --- steps cut off by a crash, a shutdown or an unexpected error ---


def test_a_request_lost_in_a_crash_is_sent_again_and_a_crash_loop_ends(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    worker = _coordinator(ctx, _Script())
    assert worker.process_once()  # initialize
    taken = []
    for _ in range(20):
        clock.advance(100)
        claimed = runs.claim(ctx.db)
        if claimed is None:  # a repeated crash waits before the next try
            continue
        taken.append(claimed["step"])
        with ctx.db.transaction() as tx:
            runs.update_step(
                tx, claimed, step="request_inflight", turn_count=claimed["turn_count"] + 1
            )
        _crash(ctx, view.id)
    run = runs.get_run(ctx, project.id, view.id)
    assert taken == ["request"] * 6
    assert (run.state, run.step, run.turn_count) == ("waiting_review", "request_unknown", 6)
    assert run.auto_retries_used == 5


def test_a_crash_is_recovered_at_once_the_first_time(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    worker = _coordinator(ctx, _Script())
    assert worker.process_once()
    assert runs.claim(ctx.db) is not None
    _crash(ctx, view.id, step="request_inflight", turn_count=1)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.turn_count) == ("completed", 2)


def test_a_step_that_kills_the_app_every_time_fails_in_the_end(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    taken = 0
    for _ in range(20):
        clock.advance(100)
        claimed = runs.claim(ctx.db)
        if claimed is not None:
            taken += 1
            assert claimed["step"] == "initialize"
            _crash(ctx, view.id)
    assert taken == 6
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.auto_retries_used) == ("failed", 5)


def test_an_interrupted_last_turn_waits_for_a_higher_limit(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=1)
    assert _coordinator(ctx, _Script()).process_once()
    assert runs.claim(ctx.db) is not None
    _crash(ctx, view.id, step="request_inflight", turn_count=1)
    assert runs.claim(ctx.db) is None
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step) == ("waiting_review", "review_required")
    assert run.error_detail == "The AI run exhausted its model turn limit."


def test_shutdown_during_a_request_continues_after_restart(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    started, release = threading.Event(), threading.Event()

    def slow(*_args, **_kwargs):
        started.set()
        release.wait(5)
        return _text("late")

    worker = _coordinator(ctx, slow)
    worker.thread.start()
    try:
        assert started.wait(3)
        assert worker.interrupt()
        run = runs.get_run(ctx, project.id, view.id)
        assert (run.state, run.step, run.turn_count) == ("queued", "request", 1)
        assert run.error_detail is None
    finally:
        release.set()
        worker.thread.join(timeout=3)
    assert runs.get_run(ctx, project.id, view.id).state == "queued"  # the late reply is fenced

    provider = _Script()
    _drain(_coordinator(ctx, provider))
    assert runs.get_run(ctx, project.id, view.id).state == "completed" and provider.calls == 1


@pytest.mark.parametrize("where", ["request", "gate"])
def test_unexpected_errors_are_retried_then_stop(
    where, run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    for failures, state in ((2, "completed"), (6, "failed" if where == "gate" else "waiting_review")):
        view = create(source)
        left = [failures]

        def flaky(*_args, left=left, **_kwargs):
            if left[0]:
                left[0] -= 1
                raise RuntimeError("bug")

        def generate(*args, **_kwargs):
            if where == "request":
                flaky()
            return _text()

        def gate(*_args):
            if where == "gate":
                flaky()
            return {"status": "pass"}

        worker = _coordinator(ctx, generate, gate=gate)
        for _ in range(8):
            _drain(worker)
            clock.advance(100)
        run = runs.get_run(ctx, project.id, view.id)
        assert run.state == state and left == [0]
        assert run.auto_retries_used == (None if state == "completed" else 5)
        if state != "completed":
            ctx.db.connection().execute(
                "UPDATE ai_runs SET state='cancelled' WHERE id=?", (view.id,)
            )


# --- interrupted tool calls ---


def test_every_tool_was_checked_for_running_twice():
    """A new tool must be classified: safe to repeat after a crash, or pausing the run."""
    from frameflow.ai.tools import tool_definitions

    assert {d["name"] for d in tool_definitions()} - _NON_REPLAYABLE_TOOLS == retry.REPLAY_SAFE_TOOLS


@pytest.mark.parametrize("tool", sorted(_NON_REPLAYABLE_TOOLS))
def test_a_non_replayable_tool_stops_after_losing_its_checkpoint(
    run_context, source_with_active_set, project, clock, tool
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = []

    def dispatch(_ctx, run, name, _arguments):
        calls.append(name)
        with ctx.db.transaction() as tx:
            runs.update_step(tx, run, changes=[{"tool": name}])
        raise RuntimeError("checkpoint lost after commit")

    coordinator = _coordinator(ctx, _Script(_tools(tool)), dispatch)
    _drain(coordinator)
    clock.advance(600)
    _drain(coordinator)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step) == ("waiting_review", "tool_unknown")
    assert (calls, run.changes) == ([tool], [{"tool": tool}])


def test_a_tool_lost_in_a_crash_runs_again_as_the_same_command(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    commands = []

    def dispatch(_ctx, run, _name, _args):
        commands.append(run["command_id"])
        if len(commands) == 1:
            raise RuntimeError("bug")
        return {"status": "ok"}

    provider = _Script(_tools("save_speech_plan"))
    _drain(_coordinator(ctx, provider, dispatch))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert len(commands) == 2 and commands[0] == commands[1]
    assert provider.calls == 2  # the tool turn is not paid twice


def test_an_unclassified_tool_is_never_run_twice(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    ran = []

    def dispatch(*_args):
        ran.append(1)
        raise RuntimeError("bug")

    worker = _coordinator(ctx, _Script(_tools("send_somewhere")), dispatch)
    _drain(worker)
    clock.advance(600)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, ran) == ("waiting_review", "tool_unknown", [1])


@pytest.mark.parametrize("committed", [False, True])
def test_cue_edits_cut_off_by_a_crash_are_saved_exactly_once(
    committed, run_context, make_source_video, project, clock
):
    from frameflow.ai.tools import dispatch_tool

    ctx, create = run_context
    source = make_source_video(source_hash="b" * 64, duration_ms=5000)
    view = create(source, max_turns=1)
    command = {
        "op": "create", "draft_id": "draft:x", "start_ms": 0, "end_ms": 1000,
        "source_text": "a", "translated_text": "b",
    }
    calls = []

    def dispatch(app, run, name, arguments):
        calls.append(1)
        if len(calls) == 1:
            if committed:
                assert dispatch_tool(app, run, name, arguments)["status"] == "ok"
            raise RuntimeError("the process died here")
        return dispatch_tool(app, run, name, arguments)

    turn = _tools("apply_segment_changes", commands=[command], reason="Add", evidence_ids=[])
    _drain(_coordinator(ctx, _Script(turn), dispatch))
    run = runs.get_run(ctx, project.id, view.id)
    assert run.state == "completed", (run.error_detail, run.issues)
    assert len(calls) == (1 if committed else 2)  # a receipt answers without running it
    count = ctx.db.connection().execute("SELECT count(*) FROM ai_content_revisions").fetchone()[0]
    assert count == 1


def test_a_safe_tool_that_always_fails_stops_and_can_be_resumed(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    broken = [True]

    def dispatch(*_args):
        if broken[0]:
            raise RuntimeError("bug")
        return {"status": "ok"}

    provider = _Script(_tools("get_frames", "analyze_audio"))
    worker = _coordinator(ctx, provider, dispatch)
    for _ in range(7):
        _drain(worker)
        clock.advance(100)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, run.auto_retries_used) == ("waiting_review", "review_required", 5)

    broken[0] = False
    runs.resume_run(ctx, project.id, view.id)
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    answered = [m["tool_call_id"] for m in provider.messages[-1] if m["role"] == "tool"]
    assert answered == ["c0", "c1"]  # a provider rejects tool calls without a result


def test_resume_after_the_user_edited_between_two_tool_calls_answers_the_rest(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)

    def dispatch(app, _run, name, _args):
        if name == "get_frames":
            app.db.connection().execute(
                "UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,)
            )
        return {"status": "ok"}

    provider = _Script(_tools("get_frames", "analyze_audio"))
    worker = _coordinator(ctx, provider, dispatch)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.auto_retries_used) == ("waiting_review", None)  # the user's own edit
    with pytest.raises(RevisionConflict):
        runs.resume_run(ctx, project.id, view.id)
    runs.resume_run(
        ctx, project.id, view.id,
        AIRunResume(expected_editor_revision=source.editor_revision + 1),
    )
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    results = [json.loads(m["content"]) for m in provider.messages[-1] if m["role"] == "tool"]
    assert [r["status"] for r in results] == ["ok", "skipped"]


# --- database and media jobs ---


def test_a_busy_database_in_a_tool_costs_no_repair(
    run_context, source_with_active_set, project, clock, monkeypatch
):
    from frameflow.ai import tools

    ctx, create = run_context
    view = create(source_with_active_set[0])
    busy = [True]

    def candidates(*_args):
        if busy.pop() if busy else False:
            raise DatabaseBusy("Database is busy; retry the request")
        return []

    monkeypatch.setattr(tools.media, "candidate_views", candidates)
    provider = _Script(_tools("analyze_audio"))
    _drain(_coordinator(ctx, provider, tools.dispatch_tool))
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.repair_count, provider.calls) == ("completed", 0, 2)


def test_a_busy_database_outside_a_tool_does_not_fail_the_run(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    busy = [True]

    def gate(*_args):
        if busy:
            busy.pop()
            raise DatabaseBusy("Database is busy; retry the request")
        return {"status": "pass"}

    _drain(_coordinator(ctx, _Script(), gate=gate))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_a_media_job_queued_again_is_waited_for(
    run_context, source_with_active_set, project
):
    from frameflow.db.repositories.jobs import insert_job
    from frameflow.domain.job import Job
    from frameflow.domain.types import new_id

    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    job_id = new_id()
    with ctx.db.transaction() as tx:
        insert_job(
            tx,
            Job(
                id=job_id, project_id=project.id, source_video_id=source.id, kind="tts",
                state="failed", input_snapshot_hash="a" * 64,
                created_at=tx.now_iso, updated_at=tx.now_iso,
            ),
        )
    conn = ctx.db.connection()
    state = ["waiting_job"]

    def dispatch(_ctx, run, *_args):
        if run["job_id"] and state[0] == "waiting_job":  # retried between the wake and this call
            conn.execute("UPDATE jobs SET state='queued' WHERE id=?", (job_id,))
        return {"status": state[0], "job_id": job_id}

    worker = _coordinator(ctx, _Script(_tools("render_preview")), dispatch)
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "waiting_job"
    state[0] = "ok"
    conn.execute("UPDATE jobs SET state='completed' WHERE id=?", (job_id,))
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_the_child_job_is_known_before_the_run_starts_waiting(
    run_context, source_with_active_set, project
):
    """A crash right after queueing the job must not hide it (its result bumps the revision)."""
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    run = {"id": view.id, "turn_count": 2, "job_id": None, "checkpoint": {"call_index": 1}}
    conn = ctx.db.connection()
    assert runs.child_job_id(conn, run) is None
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute(
        "INSERT INTO ai_media_operations VALUES('op',?,?,'run_extraction','job','{}',NULL)",
        (view.id, f"{view.id}:2:1"),
    )
    assert runs.child_job_id(conn, run) == "job"


# --- the worker pool ---


def test_idle_workers_do_not_wait_for_the_write_lock(app_db, run_context):
    ctx, _ = run_context
    held, release = threading.Event(), threading.Event()

    def writer():
        with app_db.transaction():
            held.set()
            release.wait(5)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert held.wait(2)
        started = time.monotonic()
        assert runs.claim(ctx.db) is None
        assert time.monotonic() - started < 1
    finally:
        release.set()
        thread.join()


def test_an_unexpected_error_does_not_end_the_worker_thread(run_context, monkeypatch):
    ctx, _ = run_context
    calls = []
    again = threading.Event()

    def claim(_db):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("disk error")
        again.set()

    monkeypatch.setattr(runs, "claim", claim)
    worker = AICoordinator(ctx)
    worker.thread.start()
    try:
        assert again.wait(3)
    finally:
        worker.stop()


def test_evidence_that_was_never_sent_may_be_asked_for_again():
    """Calls over the turn's media limit were counted as seen, so asking again as told looked
    like a loop and took the evidence tools away."""
    from frameflow.ai.coordinator import _repeated_evidence

    def turn(number, answer):
        call = {"id": f"c{number}", "name": "get_audio_excerpt", "arguments": {"start_ms": 0}}
        return [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(answer)},
        ]

    skipped = [m for n in range(4) for m in turn(n, {"status": "skipped", "reason": "limit"})]
    assert not _repeated_evidence(skipped + turn(9, {"status": "ok"}))
    assert _repeated_evidence([m for n in range(3) for m in turn(n, {"status": "ok"})])
