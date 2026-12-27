import sys
import threading
import time
from pathlib import Path

import psutil
import pytest
from frameflow.db.repositories.batches import get_batch, update_batch
from frameflow.db.repositories.jobs import get_job, list_job_attempts
from frameflow.db.repositories.provider_requests import (
    list_unresolved_provider_requests,
    mark_provider_request_sent,
    reserve_provider_request,
)
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.enums import JobAttemptState, JobState, SourceStatus
from frameflow.errors import ArtifactMissing, DatabaseBusy, ErrorCode, InvalidStateTransition
from frameflow.jobs import worker as worker_module
from frameflow.jobs.batch_status import refresh_batch_status
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.policy import classify_error
from frameflow.jobs.service import cancel_job, create_job, enqueue_job, retry_job
from frameflow.services.source_view import build_source_summary

SPAWNER = Path(__file__).parent.parent / "fixtures" / "processes" / "spawn_grandchild.py"


def _job(db, job_id):
    return get_job(db.connection(), job_id)


def test_run_once_returns_false_when_queue_empty(worker):
    assert worker.run_once() is False


def test_job_model_cleanup_precedes_publishing_completed(app_db, worker, fake_handlers, make_job, monkeypatch):
    from frameflow.media import local_resources as resources
    lease = resources.HeavyModelLease(start_timers=False, release_memory=lambda: None)
    monkeypatch.setattr(resources, "local_resources", lambda: resources.LocalResourcePolicy(lease))
    observed = []
    job = make_job(kind="tts", state="queued")

    def handle(ctx):
        with lease.use("f5", object, close=lambda _: observed.append(_job(app_db, job.id).state)):
            pass
        return HandlerOutcome("completed")

    fake_handlers["tts"] = handle
    worker.run_once()
    assert observed == [JobState.running]
    assert lease.resident is None and _job(app_db, job.id).state == JobState.completed


def test_fifo_order_across_two_projects(
    app_db, worker, fake_handlers, make_project, make_job, make_source_video
):
    seen = []

    def h(ctx):
        seen.append((ctx.job.id, ctx.project_root))
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    p1, p2 = make_project(), make_project()
    jobs = []
    for p in (p1, p2, p1, p2):
        src = make_source_video(project_id=p.id)
        jobs.append(
            (make_job(state="queued", project_id=p.id, source_video_id=src.id), p.root_path)
        )
    while worker.run_once():
        pass
    assert [(j, str(r)) for j, r in seen] == [(j.id, root) for j, root in jobs]


def test_downloaded_video_becomes_usable_before_the_next_download(
    app_db, worker, fake_handlers, make_project, make_job, make_source_video
):
    """Several links added at once: a finished video must not wait for the other downloads."""
    ran = []
    locked = []  # finished videos the card still shows as downloading, at each download start

    def h(ctx):
        source_id = ctx.job.source_video_id
        conn = app_db.connection()
        if ctx.job.kind == "download":
            done = [s for kind, s in ran if kind == "download"]
            summaries = [build_source_summary(conn, get_source_video(conn, s)) for s in done]
            locked.extend(s.source.id for s in summaries if s.setup_status == "downloading")
            with app_db.transaction() as tx:
                update_source_video(tx, source_id, source_status=SourceStatus.downloaded)
        ran.append((ctx.job.kind, source_id))
        return HandlerOutcome("completed")

    fake_handlers["download"] = fake_handlers["proxy"] = h
    project = make_project()
    sources = [
        make_source_video(project_id=project.id, source_status="queued").id for _ in range(3)
    ]
    for source_id in sources:
        proxy = make_job(kind="proxy", project_id=project.id, source_video_id=source_id)
        make_job(
            kind="download",
            state="queued",
            project_id=project.id,
            source_video_id=source_id,
            next_job_id=proxy.id,
        )
    while worker.run_once():
        pass
    assert ran == [(kind, s) for s in sources for kind in ("download", "proxy")]
    assert locked == []


def test_started_video_and_its_media_prep_run_before_waiting_downloads(
    app_db, worker, fake_handlers, make_project, make_job
):
    ran = []
    project_id = make_project().id

    def h(ctx):
        ran.append(ctx.job.kind)
        return HandlerOutcome("completed")

    other = ["extract", "translate", "model_install", "tool_update", "cleanup"]
    for kind in ("download", "proxy", *other):
        fake_handlers[kind] = h
    # Enqueued in this order: the downloads of the other links came first.
    for kind in ("download", "download", *other, "proxy"):
        make_job(kind=kind, state="queued", project_id=project_id)
    while worker.run_once():
        pass
    assert ran == ["proxy", *other, "download", "download"]


def test_context_has_absolute_work_dir_created_per_attempt(
    app_db, worker, fake_handlers, make_job, project_root
):
    got = {}

    def h(ctx):
        got.update(wd=ctx.work_dir, root=ctx.project_root, exists=ctx.work_dir.is_dir())
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    j = make_job(state="queued")
    worker.run_once()
    assert got["root"] == project_root
    assert got["wd"] == project_root / "work" / j.id / "attempt-1" and got["exists"]
    assert got["wd"].is_absolute()


def test_project_less_job_runs_under_app_data(
    app_db, worker, fake_handlers, make_job, app_data_dir
):
    got = {}

    def h(ctx):
        got.update(wd=ctx.work_dir, root=ctx.project_root, app=ctx.app_data_dir)
        return HandlerOutcome("completed")

    fake_handlers["tool_update"] = h
    j = make_job(kind="tool_update", state="queued")
    worker.run_once()
    assert got["root"] == app_data_dir and got["app"] == app_data_dir
    assert got["wd"] == app_data_dir / "work" / j.id / "attempt-1"
    assert _job(app_db, j.id).state == "completed"


def test_subprocess_runs_in_work_dir(app_db, worker, fake_handlers, make_job):
    got = {}

    def h(ctx):
        cp = ctx.run_subprocess([sys.executable, "-c", "import os;print(os.getcwd())"])
        got.update(out=cp.stdout.decode().strip(), wd=ctx.work_dir)
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    make_job(state="queued")
    worker.run_once()
    assert Path(got["out"]).resolve() == got["wd"].resolve()


@pytest.mark.parametrize(
    "outcome,state,attempt_state",
    [
        (HandlerOutcome("completed"), "completed", "completed"),
        (
            HandlerOutcome("waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING),
            "waiting_review",
            "completed",
        ),
        (
            HandlerOutcome("waiting_review", error_code=ErrorCode.SPEND_CAP_REACHED),
            "waiting_review",
            "failed",
        ),
        (
            HandlerOutcome("waiting_review", error_code=ErrorCode.PROVIDER_OUTCOME_UNKNOWN),
            "waiting_review",
            "outcome_unknown",
        ),
        (HandlerOutcome("failed", error_code=ErrorCode.SOURCE_UNAVAILABLE), "failed", "failed"),
    ],
)
def test_outcome_applied_with_attempt_state(
    outcome, state, attempt_state, app_db, worker, fake_handlers, make_job
):
    fake_handlers["extract"] = lambda ctx: outcome
    j = make_job(state="queued")
    worker.run_once()
    job = _job(app_db, j.id)
    assert job.state == state and job.active_attempt_id is None
    assert job.error_code == (str(outcome.error_code) if outcome.error_code else None)
    assert [a.state for a in list_job_attempts(app_db.connection(), j.id)] == [attempt_state]


def test_completed_output_artifact_recorded(app_db, worker, fake_handlers, make_job, make_artifact):
    j = make_job(state="queued")
    art = make_artifact(kind="extraction", rel_path="x/result.json", content=b"{}")
    fake_handlers["extract"] = lambda ctx: HandlerOutcome("completed", output_artifact_id=art.id)
    worker.run_once()
    assert _job(app_db, j.id).output_artifact_id == art.id
    assert list_job_attempts(app_db.connection(), j.id)[0].output_artifact_id == art.id


def test_exceptions_map_to_failed_codes(app_db, worker, fake_handlers, make_job):
    def missing(ctx):
        raise ArtifactMissing("Pinned file missing")

    def boom(ctx):
        raise RuntimeError("secret-xyz")

    a = make_job(state="queued")
    fake_handlers["extract"] = missing
    worker.run_once()
    b = make_job(state="queued")
    fake_handlers["extract"] = boom
    worker.run_once()
    assert (
        _job(app_db, a.id).state == "failed" and _job(app_db, a.id).error_code == "ARTIFACT_MISSING"
    )
    jb = _job(app_db, b.id)
    assert jb.state == "failed" and jb.error_code == "INTERNAL_ERROR"
    assert "secret-xyz" not in (jb.error_detail or "")


def test_missing_handler_fails_job_with_internal_error(app_db, worker, fake_handlers, make_job):
    del fake_handlers["extract"]
    j = make_job(state="queued")
    worker.run_once()
    job = _job(app_db, j.id)
    assert job.state == "failed" and job.error_code == "INTERNAL_ERROR"


def test_existing_attempt_dir_fails_preflight_without_handler(
    app_db, worker, fake_handlers, make_job, project_root
):
    called = []
    fake_handlers["extract"] = lambda ctx: called.append(1) or HandlerOutcome("completed")
    j = make_job(state="queued")
    (project_root / "work" / j.id / "attempt-1").mkdir(parents=True)
    worker.run_once()
    assert called == [] and _job(app_db, j.id).state == "failed"


def test_late_outcome_after_cancel_is_not_applied(app_db, worker, fake_handlers, make_job):
    def h(ctx):
        with app_db.transaction() as tx:
            cancel_job(tx, ctx.job.id)
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    j = make_job(state="queued")
    worker.run_once()
    job = _job(app_db, j.id)
    assert job.state == "cancelled" and job.output_artifact_id is None
    assert [a.state for a in list_job_attempts(app_db.connection(), j.id)] == ["cancelled"]


def _gone(pid):
    try:
        p = psutil.Process(pid)
        return p.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_request_cancel_kills_child_tree(app_db, worker, fake_handlers, make_job, tmp_path):
    pidfile = tmp_path / "pids.txt"

    def h(ctx):
        ctx.run_subprocess([sys.executable, str(SPAWNER), str(pidfile)])
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    j = make_job(state="queued")

    def cancel():
        deadline = time.monotonic() + 10
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        with app_db.transaction() as tx:
            cancel_job(tx, j.id)
        worker.request_cancel(j.id)

    t = threading.Timer(0.2, cancel)
    t.start()
    started = time.monotonic()
    worker.run_once()
    t.join()
    assert time.monotonic() - started < 10
    assert _job(app_db, j.id).state == "cancelled"
    child, grandchild = (int(x) for x in pidfile.read_text().split())
    deadline = time.monotonic() + 5
    while not (_gone(child) and _gone(grandchild)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _gone(child) and _gone(grandchild)


def test_progress_is_throttled_to_one_checkpoint_per_second(
    app_db, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    def h(ctx):
        for _ in range(10):
            ctx.progress(0.5, "working")
            fake_monotonic.advance(0.09)
        before = sum(1 for e in publisher.published if e.event_type == "progress")
        fake_monotonic.now = fake_monotonic.now + 0.2  # now >= 1.0 s after the first
        ctx.progress(0.6, "working")
        after = sum(1 for e in publisher.published if e.event_type == "progress")
        progress_counts.extend([before, after])
        with pytest.raises(ValueError):
            ctx.progress(1.5, "bad")
        return HandlerOutcome("completed")

    progress_counts = []
    fake_handlers["extract"] = h
    make_job(state="queued")
    worker.run_once()
    assert progress_counts == [1, 2]


def test_a_new_step_is_shown_at_once_but_its_counter_is_throttled(
    app_db, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    """A step can begin right after another one and then stay silent for minutes."""

    def h(ctx):
        ctx.progress(0.05, "Source inspected")
        ctx.progress(0.05, "Reading 1 / 20")
        ctx.progress(0.10, "Reading 2 / 20")
        messages.extend(e.message for e in publisher.published if e.event_type == "progress")
        return HandlerOutcome("completed")

    messages = []
    fake_handlers["extract"] = h
    make_job(state="queued")
    worker.run_once()
    assert messages == ["Source inspected", "Reading 1 / 20"]


def test_progress_after_cancel_cancels_token(app_db, worker, fake_handlers, make_job):
    seen = {}

    def h(ctx):
        with app_db.transaction() as tx:
            cancel_job(tx, ctx.job.id)
        ctx.progress(0.1, "x")
        seen["cancelled"] = ctx.cancel.is_cancelled()
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    make_job(state="queued")
    worker.run_once()
    assert seen["cancelled"] is True


def test_concurrent_cancel_between_selection_and_start_does_not_stop_worker(
    app_db, worker, fake_handlers, make_job, monkeypatch
):
    original = worker_module.start_attempt
    calls = []

    def flaky(tx, job_id):
        calls.append(job_id)
        if len(calls) == 1:
            raise InvalidStateTransition("claim lost")
        return original(tx, job_id)

    monkeypatch.setattr(worker_module, "start_attempt", flaky)
    j = make_job(state="queued")
    assert worker.run_once() is False
    assert worker.run_once() is True
    assert _job(app_db, j.id).state == "completed"


def test_cancel_after_claim_before_token_publication_does_not_invoke_handler(
    app_db, worker, fake_handlers, make_job
):
    spy = []
    fake_handlers["extract"] = lambda ctx: spy.append(ctx.job.id) or HandlerOutcome("completed")
    a = make_job(state="queued")
    b = make_job(state="queued")

    def on_claimed(job, attempt):
        if job.id == a.id:
            with app_db.transaction() as tx:
                cancel_job(tx, job.id)
            worker.request_cancel(job.id)  # no token yet: a no-op

    worker._on_claimed = on_claimed
    assert worker.run_once() is True
    assert spy == [] and _job(app_db, a.id).state == "cancelled"
    assert worker.current_job_id is None
    worker.run_once()
    assert spy == [b.id] and _job(app_db, b.id).state == "completed"


def test_stop_after_claim_before_token_publication_skips_handler(
    app_db, worker, fake_handlers, make_job
):
    called = []
    fake_handlers["extract"] = lambda ctx: called.append(ctx.job.id) or HandlerOutcome("completed")
    job = make_job(state="queued")
    worker._on_claimed = lambda job, attempt: worker.stop(timeout_s=0)
    assert worker.run_once() is True
    assert called == [] and worker.current_job_id is None
    # No fabricated terminal outcome: startup recovery owns the interrupted attempt.
    assert _job(app_db, job.id).state == "running"


def test_cancel_after_token_publication_before_handler_is_seen(
    app_db, worker, fake_handlers, make_job
):
    spy = []
    fake_handlers["extract"] = lambda ctx: spy.append(1) or HandlerOutcome("completed")
    j = make_job(state="queued")

    def on_published(job, attempt):
        with app_db.transaction() as tx:
            cancel_job(tx, job.id)
        worker.request_cancel(job.id)

    worker._on_published = on_published
    worker.run_once()
    assert spy == [] and _job(app_db, j.id).state == "cancelled"


def _reserve_sent(app_db, ctx):
    from frameflow.db.repositories.spend_limits import put_spend_limit
    from frameflow.domain.provider import SpendLimit

    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="llm-test",
                billing_unit="1k_tokens",
                unit_price=1.0,
                daily_cap=1000.0,
                updated_at=tx.now_iso,
            ),
        )
        req = reserve_provider_request(
            tx,
            job_attempt_id=ctx.attempt.id,
            segment_id=None,
            provider="llm-test",
            operation="translate",
            request_hash="b" * 64,
            idempotency_key=None,
            reserved_cost=1.0,
        )
        mark_provider_request_sent(tx, req.id)
    return req


def test_databasebusy_after_paid_response_blocks_automatic_retry(
    app_db, worker, fake_handlers, make_job
):
    def h(ctx):
        _reserve_sent(app_db, ctx)
        raise DatabaseBusy()

    fake_handlers["translate"] = h
    j = make_job(kind="translate", state="queued", max_attempts=3)
    worker.run_once()
    job = _job(app_db, j.id)
    assert job.state == "waiting_review" and job.error_code == "PROVIDER_OUTCOME_UNKNOWN"
    assert [a.state for a in list_job_attempts(app_db.connection(), j.id)] == ["outcome_unknown"]
    assert worker.run_once() is False


def test_cancelled_job_with_unresolved_request_stays_cancelled_and_requires_ack(
    app_db, worker, fake_handlers, make_job
):
    from frameflow.errors import AcknowledgementRequired

    def h(ctx):
        _reserve_sent(app_db, ctx)
        with app_db.transaction() as tx:
            cancel_job(tx, ctx.job.id)
        return HandlerOutcome("completed")

    fake_handlers["translate"] = h
    j = make_job(kind="translate", state="queued")
    worker.run_once()
    assert _job(app_db, j.id).state == "cancelled"
    assert list_unresolved_provider_requests(app_db.connection(), job_id=j.id)
    with pytest.raises(AcknowledgementRequired), app_db.transaction() as tx:
        retry_job(tx, j.id, acknowledge_possible_charge=False)


@pytest.mark.parametrize(
    "code,expected",
    [
        (ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "outcome_unknown"),
        (ErrorCode.SPEND_CAP_REACHED, "failed"),
        (ErrorCode.SPEND_PRICE_UNKNOWN, "failed"),
        (ErrorCode.SPEND_LIMIT_UNSET, "failed"),
        (ErrorCode.TTS_OVERFLOW, "completed"),
        (ErrorCode.EXTRACTION_REPLACEMENT_PENDING, "completed"),
        (ErrorCode.DEPENDENCIES_STALE, "completed"),
    ],
)
def test_waiting_review_attempt_mapping_matches_R26(code, expected):
    from frameflow.jobs.handlers import HandlerResult
    from frameflow.jobs.worker import attempt_state_for
    from localization.conftest import attempt_state_for as m4_mapping

    result = HandlerResult("waiting_review", code, None, None)
    assert attempt_state_for(result) == JobAttemptState(expected)
    assert m4_mapping(HandlerOutcome("waiting_review", error_code=code)) == JobAttemptState(
        expected
    )


def test_auto_retry_requeues_retryable_failure_until_max_attempts(
    app_db, worker, fake_handlers, make_job
):
    def busy(ctx):
        raise DatabaseBusy()

    fake_handlers["extract"] = busy
    j = make_job(state="queued", max_attempts=2)
    worker.run_once()
    assert _job(app_db, j.id).state == "queued"
    worker.run_once()
    job = _job(app_db, j.id)
    assert job.state == "failed" and job.attempts == 2 and job.error_code == "DATABASE_BUSY"
    assert worker.run_once() is False


def test_completed_job_enqueues_next_and_worker_runs_it(
    app_db, worker, fake_handlers, make_source_video
):
    src = make_source_video()
    with app_db.transaction() as tx:
        second = create_job(
            tx,
            kind="translate",
            project_id=src.project_id,
            source_video_id=src.id,
            input_snapshot_hash="c" * 64,
        )
        first = create_job(
            tx,
            kind="extract",
            project_id=src.project_id,
            source_video_id=src.id,
            input_snapshot_hash="d" * 64,
            next_job_id=second.id,
        )
        enqueue_job(tx, first.id)
    worker.run_until_idle()
    assert _job(app_db, first.id).state == "completed"
    assert _job(app_db, second.id).state == "completed"


def test_run_until_idle_honours_until_and_timeout(app_db, worker, make_job, fake_monotonic):
    a = make_job(state="queued")
    make_job(state="queued")
    worker.run_until_idle(until=lambda: _job(app_db, a.id).state == "completed")
    assert worker.run_once() is True  # the second job was left queued by `until`
    make_job(state="queued")
    fake_monotonic.advance(0)
    with pytest.raises(TimeoutError):
        worker.run_until_idle(timeout_s=0)


def _batch_with_sources(app_db, make_batch, make_source_video, n):
    batch = make_batch(input_count=n)
    with app_db.transaction() as tx:
        update_batch(tx, batch.id, status="running")
    sources = [make_source_video(batch_id=batch.id) for _ in range(n)]
    return batch, sources


def _job_for(app_db, src, state):
    with app_db.transaction() as tx:
        job = create_job(
            tx,
            kind="extract",
            project_id=src.project_id,
            source_video_id=src.id,
            input_snapshot_hash="e" * 64,
        )
        if state != "created":
            job = enqueue_job(tx, job.id)
    return job


@pytest.mark.parametrize(
    "outcomes,status,counts",
    [
        (["processing", "ready"], "running", (1, 0)),
        (["needs_attention", "ready"], "needs_review", (1, 0)),
        (["failed", "failed"], "failed", (0, 2)),
        (["ready", "failed"], "completed", (1, 1)),
    ],
)
def test_batch_status_follows_compute_source_review(
    outcomes, status, counts, app_db, worker, fake_handlers, make_batch, make_source_video
):
    batch, sources = _batch_with_sources(app_db, make_batch, make_source_video, 2)
    plan = {
        "ready": HandlerOutcome("completed"),
        "failed": HandlerOutcome("failed", error_code=ErrorCode.SOURCE_UNAVAILABLE),
        "needs_attention": HandlerOutcome(
            "waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING
        ),
    }
    by_job = {}
    for src, outcome in zip(sources, outcomes, strict=True):
        # A created (not yet queued) job keeps its source "processing".
        job = _job_for(app_db, src, "created" if outcome == "processing" else "queued")
        by_job[job.id] = outcome
    fake_handlers["extract"] = lambda ctx: plan[by_job[ctx.job.id]]
    worker.run_until_idle()
    b = get_batch(app_db.connection(), batch.id)
    assert b.status == status and (b.completed_count, b.failed_count) == counts
    assert (b.completed_at is not None) == (status == "completed")


def test_batch_unchanged_while_created(app_db, make_batch):
    batch = make_batch()
    with app_db.transaction() as tx:
        assert refresh_batch_status(tx, batch.id).revision == batch.revision


def test_batch_revision_bumped_on_member_transition_and_carried_in_event(
    app_db, worker, publisher, make_batch, make_source_video
):
    batch, (src,) = _batch_with_sources(app_db, make_batch, make_source_video, 1)
    job = _job_for(app_db, src, "queued")
    before = get_batch(app_db.connection(), batch.id).revision
    worker.run_once()
    b = get_batch(app_db.connection(), batch.id)
    assert b.revision > before
    last = [
        e for e in publisher.published if e.job_id == job.id and e.event_type == "state_changed"
    ][-1]
    assert last.state == "completed" and last.batch_revision == b.revision
    assert last.source_video_id == src.id and last.batch_id == batch.id


@pytest.mark.parametrize(
    "code,cls",
    [
        (None, None),
        ("SIDECAR_INTERRUPTED", "retryable"),
        ("DATABASE_BUSY", "retryable"),
        ("ARTIFACT_MISSING", "needs_user_action"),
        ("PROVIDER_OUTCOME_UNKNOWN", "needs_user_action"),
        ("ENCODER_UNAVAILABLE", "needs_user_action"),
        ("RENDER_FAILED", "terminal"),
    ],
)
def test_classify_error(code, cls):
    assert classify_error(code) == cls


def test_background_thread_runs_queued_jobs_and_stops(app_db, worker, make_job):
    j = make_job(state="queued")
    worker.poll_interval_s = 0.05
    worker.start()
    deadline = time.monotonic() + 5
    while _job(app_db, j.id).state != "completed" and time.monotonic() < deadline:
        time.sleep(0.02)
    worker.stop(timeout_s=5)
    assert _job(app_db, j.id).state == "completed"


def test_stop_leaves_running_job_for_recovery(app_db, worker, fake_handlers, make_job, tmp_path):
    started = threading.Event()

    def h(ctx):
        started.set()
        ctx.run_subprocess([sys.executable, "-c", "import time; time.sleep(30)"])
        return HandlerOutcome("completed")

    fake_handlers["extract"] = h
    j = make_job(state="queued")
    worker.poll_interval_s = 0.05
    worker.start()
    assert started.wait(5)
    time.sleep(0.2)
    worker.stop(timeout_s=10)
    job = _job(app_db, j.id)
    assert job.state == JobState.running
