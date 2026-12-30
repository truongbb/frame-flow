"""Worker admission: scanning past a head that does not fit, CPU/download budgets, backoff retries."""

import threading
import time
from types import SimpleNamespace

import pytest
from frameflow.db.repositories.jobs import get_job
from frameflow.errors import ErrorCode
from frameflow.jobs import worker as worker_module
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.policy import auto_retry_plan
from frameflow.jobs.service import cancel_job
from frameflow.jobs.video_logs import read_video_logs
from frameflow.jobs.worker import JobWorker

GIB = 1024**3


def _wait_for(predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class _Gate:
    """Handlers that record which jobs started and hold them until released."""

    def __init__(self):
        self.entered: list[str] = []
        self.release = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, ctx):
        with self._lock:
            self.entered.append(ctx.job.id)
        while not self.release.wait(0.01):
            ctx.cancel.raise_if_cancelled()
        return HandlerOutcome("completed")


@pytest.fixture
def plenty_of_memory(monkeypatch):
    monkeypatch.setattr(
        worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(available=64 * GIB, total=64 * GIB)
    )


def _parallel(app_db, app_data_dir, gate, **kwargs):
    return JobWorker(
        app_db,
        app_data_dir=app_data_dir,
        resolve_handler=lambda _: gate,
        poll_interval_s=0.01,
        **kwargs,
    )


def _queued(make_job, kind):
    return make_job(kind=kind, state="queued")


def test_a_later_job_that_fits_starts_when_the_head_does_not_fit_in_memory(
    app_db, app_data_dir, make_job, monkeypatch
):
    # 3.5 GiB free: a voice step (2 GiB + 2 GiB kept free) cannot start beside the running one,
    # a translation (0.25 GiB) can. Before, the worker looked only at the head and gave up.
    monkeypatch.setattr(
        worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(available=3.5 * GIB, total=16 * GIB)
    )
    gate = _Gate()
    running = _queued(make_job, "translate")
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=3, cpu_budget=3)
    worker.start()
    try:
        assert _wait_for(lambda: running.id in gate.entered)
        head = _queued(make_job, "tts")
        later = _queued(make_job, "translate")
        assert _wait_for(lambda: later.id in gate.entered)
        time.sleep(0.1)
        assert head.id not in gate.entered
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_cpu_budget_caps_heavy_steps_and_the_rest_waits_its_turn(
    app_db, app_data_dir, make_job, plenty_of_memory
):
    gate = _Gate()
    extracts = [_queued(make_job, "extract") for _ in range(3)]
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=6, cpu_budget=2)
    worker.start()
    try:
        assert _wait_for(lambda: len(gate.entered) == 2)
        time.sleep(0.15)
        assert set(gate.entered) == {extracts[0].id, extracts[1].id}  # queue order, third waits
        gate.release.set()
        assert _wait_for(lambda: all(get_job(app_db.connection(), j.id).state == "completed" for j in extracts))
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_downloads_and_light_steps_run_beside_a_full_cpu_budget(
    app_db, app_data_dir, make_job, plenty_of_memory
):
    gate = _Gate()
    render = _queued(make_job, "render")
    waiting_heavy = _queued(make_job, "extract")  # ahead of the others in queue order
    translate = _queued(make_job, "translate")
    download = _queued(make_job, "download")
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=6, cpu_budget=1)
    worker.start()
    try:
        assert _wait_for(lambda: {render.id, translate.id, download.id} <= set(gate.entered))
        time.sleep(0.1)
        assert waiting_heavy.id not in gate.entered
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_downloads_have_their_own_cap(app_db, app_data_dir, make_job, plenty_of_memory):
    gate = _Gate()
    downloads = [_queued(make_job, "download") for _ in range(5)]
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=8, cpu_budget=2)
    worker.start()
    try:
        assert _wait_for(lambda: len(gate.entered) == worker_module.DOWNLOAD_SLOTS)
        time.sleep(0.15)
        assert set(gate.entered) == {d.id for d in downloads[: worker_module.DOWNLOAD_SLOTS]}
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_a_lone_job_still_starts_without_free_memory(app_db, app_data_dir, make_job, monkeypatch):
    monkeypatch.setattr(
        worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(available=0, total=8 * GIB)
    )
    gate = _Gate()
    job = _queued(make_job, "tts")
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=4, cpu_budget=2)
    worker.start()
    try:
        assert _wait_for(lambda: job.id in gate.entered)
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


# -- thread budgets ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "physical,concurrency,budget", [(8, 8, 4), (6, 8, 3), (16, 8, 8), (2, 8, 2), (8, 1, 1), (1, 4, 2)]
)
def test_cpu_job_budget_is_two_cores_per_heavy_step(monkeypatch, physical, concurrency, budget):
    monkeypatch.setattr(worker_module, "physical_cores", lambda: physical)
    assert worker_module.cpu_job_budget(concurrency) == budget


@pytest.mark.parametrize(
    "physical,jobs,threads", [(8, 1, 8), (8, 2, 4), (8, 4, 2), (8, 8, 2), (6, 4, 2), (12, 3, 4), (1, 4, 1)]
)
def test_threads_per_session_split_the_physical_cores(monkeypatch, physical, jobs, threads):
    monkeypatch.setattr(worker_module, "physical_cores", lambda: physical)
    assert worker_module.cpu_threads_for(jobs) == threads


def test_heavy_jobs_get_a_share_of_the_cores_sized_by_waiting_work(
    app_db, app_data_dir, make_job, plenty_of_memory, monkeypatch
):
    from frameflow.media.compute import job_cpu_threads

    monkeypatch.setattr(worker_module, "physical_cores", lambda: 8)
    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 8)
    seen: dict[str, int] = {}
    release = threading.Event()

    def handle(ctx):
        seen[ctx.job.id] = job_cpu_threads()
        release.wait(4)
        return HandlerOutcome("completed")

    heavy = [_queued(make_job, "extract") for _ in range(4)]
    translate = _queued(make_job, "translate")
    worker = JobWorker(
        app_db, app_data_dir=app_data_dir, resolve_handler=lambda _: handle,
        poll_interval_s=0.01, max_concurrency=6, cpu_budget=4,
    )
    worker.start()
    try:
        assert _wait_for(lambda: len(seen) == 5)
        assert [seen[j.id] for j in heavy] == [2, 2, 2, 2]  # four heavy steps on eight cores
        assert seen[translate.id] == 8  # not a CPU step: no share is set
    finally:
        release.set()
        worker.stop(timeout_s=5)


def test_a_single_slot_worker_gives_the_job_every_core(app_db, worker, fake_handlers, make_job, monkeypatch):
    from frameflow.media.compute import job_cpu_threads

    monkeypatch.setattr(worker_module, "physical_cores", lambda: 6)
    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 6)
    seen = []
    fake_handlers["extract"] = lambda ctx: seen.append(job_cpu_threads()) or HandlerOutcome("completed")
    make_job(state="queued")
    make_job(state="queued")
    worker.run_once()
    assert seen == [6]


def test_default_slots_follow_cores_and_memory(monkeypatch):
    monkeypatch.delenv("FRAMEFLOW_JOB_CONCURRENCY", raising=False)
    monkeypatch.setattr(worker_module.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(total=16 * GIB))
    assert worker_module.default_job_concurrency() == 8
    monkeypatch.setattr(worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(total=8 * GIB))
    assert worker_module.default_job_concurrency() == 4
    monkeypatch.setattr(worker_module.os, "cpu_count", lambda: 32)
    monkeypatch.setattr(worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(total=128 * GIB))
    assert worker_module.default_job_concurrency() == 8
    monkeypatch.setenv("FRAMEFLOW_JOB_CONCURRENCY", "2")
    assert worker_module.default_job_concurrency() == 2


# -- automatic retries with backoff ------------------------------------------------------------


def _failing_then_completed(failures: list[ErrorCode]):
    calls = []

    def handle(ctx):
        calls.append(ctx.attempt.attempt_number)
        if len(calls) <= len(failures):
            return HandlerOutcome("failed", error_code=failures[len(calls) - 1], error_detail="x")
        return HandlerOutcome("completed")

    return handle, calls


def test_network_error_waits_for_each_backoff_then_runs(
    app_db, app_data_dir, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    handle, calls = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR] * 2)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)

    assert worker.run_once() is True
    assert get_job(app_db.connection(), job.id).state == "queued"
    assert worker.run_once() is False  # inside the 10 s backoff
    fake_monotonic.advance(9.9)
    assert worker.run_once() is False
    fake_monotonic.advance(0.2)
    assert worker.run_once() is True  # second attempt: fails again, now waits 30 s
    fake_monotonic.advance(29)
    assert worker.run_once() is False
    fake_monotonic.advance(1.1)
    assert worker.run_once() is True
    final = get_job(app_db.connection(), job.id)
    assert (final.state, final.attempts, calls) == ("completed", 3, [1, 2, 3])

    messages = [e.message for e in publisher.published if e.job_id == job.id]
    assert "Network error, retrying in 10 s (1/3)" in messages
    assert "Network error, retrying in 30 s (2/3)" in messages
    logs, _ = read_video_logs(app_data_dir, job.source_video_id)
    assert {"Network error, retrying in 10 s (1/3)", "Network error, retrying in 30 s (2/3)"} <= {
        row["message"] for row in logs
    }


def test_network_error_retries_stop_after_the_last_backoff(
    app_db, worker, fake_handlers, make_job, fake_monotonic
):
    handle, calls = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR] * 10)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    for _ in range(4):
        assert worker.run_once() is True
        fake_monotonic.advance(91)
    final = get_job(app_db.connection(), job.id)
    assert (final.state, final.error_code, calls) == ("failed", "SOURCE_NETWORK_ERROR", [1, 2, 3, 4])
    assert worker.run_once() is False


def test_a_waiting_retry_does_not_block_other_jobs(app_db, worker, fake_handlers, make_job):
    handle, _ = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR])
    fake_handlers["download"] = handle
    download = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()
    other = make_job(kind="download", state="queued")
    assert worker.run_once() is True
    assert get_job(app_db.connection(), other.id).state == "completed"
    assert get_job(app_db.connection(), download.id).state == "queued"


def test_a_cancelled_then_retried_job_does_not_keep_the_old_backoff(
    app_db, worker, fake_handlers, make_job
):
    from frameflow.jobs.service import retry_job

    handle, _ = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR])
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()
    with app_db.transaction() as tx:
        cancel_job(tx, job.id)
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert worker.run_once() is True  # the user's retry runs at once
    assert get_job(app_db.connection(), job.id).state == "completed"


def test_rate_limit_is_retried_once_after_two_minutes(app_db, worker, fake_handlers, make_job, fake_monotonic):
    handle, calls = _failing_then_completed([ErrorCode.SOURCE_RATE_LIMITED] * 3)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()
    fake_monotonic.advance(119)
    assert worker.run_once() is False
    fake_monotonic.advance(2)
    assert worker.run_once() is True
    final = get_job(app_db.connection(), job.id)
    assert (final.state, final.error_code, calls) == ("failed", "SOURCE_RATE_LIMITED", [1, 2])


@pytest.mark.parametrize("code", [ErrorCode.SOURCE_AUTH_REQUIRED, ErrorCode.SOURCE_UNAVAILABLE])
def test_sign_in_and_unavailable_errors_are_never_retried(app_db, worker, fake_handlers, make_job, fake_monotonic, code):
    handle, calls = _failing_then_completed([code])
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()
    fake_monotonic.advance(1000)
    assert worker.run_once() is False
    assert (get_job(app_db.connection(), job.id).state, calls) == ("failed", [1])


def test_run_until_idle_waits_for_a_pending_retry(app_db, app_data_dir, fake_handlers, make_job):
    handle, calls = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR])
    clock = SimpleNamespace(now=0.0)

    def monotonic():
        clock.now += 0.5  # every look at the clock moves it on: the 10 s pass quickly
        return clock.now

    worker = JobWorker(
        app_db, app_data_dir=app_data_dir, resolve_handler=lambda _: handle,
        monotonic=monotonic, poll_interval_s=0.001,
    )
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_until_idle(timeout_s=10_000)
    assert (get_job(app_db.connection(), job.id).state, calls) == ("completed", [1, 2])


def test_retry_plan_messages_and_limits():
    plan = auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=2, attempts=2, max_attempts=4)
    assert (plan.delay_s, plan.message) == (30.0, "Network error, retrying in 30 s (2/3)")
    # Default max_attempts (3) leaves room for two network retries.
    assert auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=1, attempts=1, max_attempts=3).message.endswith("(1/2)")
    assert auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=3, attempts=3, max_attempts=3) is None
    assert auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=4, attempts=4, max_attempts=9) is None
    assert auto_retry_plan("SOURCE_RATE_LIMITED", same_code_failures=1, attempts=1, max_attempts=4).delay_s == 120
    assert auto_retry_plan("SOURCE_RATE_LIMITED", same_code_failures=2, attempts=2, max_attempts=4) is None
    assert auto_retry_plan("SOURCE_AUTH_REQUIRED", same_code_failures=1, attempts=1, max_attempts=4) is None
    assert auto_retry_plan("SOURCE_UNAVAILABLE", same_code_failures=1, attempts=1, max_attempts=4) is None
    assert auto_retry_plan("DATABASE_BUSY", same_code_failures=1, attempts=1, max_attempts=3).delay_s == 0


def test_new_downloads_get_room_for_every_network_retry(app_db, make_source_video):
    from frameflow.domain.enums import JobKind
    from frameflow.jobs.chains import build_chain

    source = make_source_video()
    with app_db.transaction() as tx:
        jobs = build_chain(tx, source, [JobKind.download, JobKind.proxy], None)
    assert [(j.kind, j.max_attempts) for j in jobs] == [("download", 4), ("proxy", 3)]


def test_ytdlp_retries_transient_failures_inside_one_run():
    from frameflow.media.sources.ytdlp_adapter import COMMON_ARGS

    args = list(COMMON_ARGS)
    for flag, value in (("--retries", "5"), ("--fragment-retries", "10"), ("--extractor-retries", "3")):
        assert args[args.index(flag) + 1] == value


# -- review follow-ups -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "stderr",
    [
        # Windows
        ("ERROR: [youtube] abc: Unable to download webpage: ('Connection aborted.', "
        "ConnectionResetError(10054, 'An existing connection was forcibly closed by the remote host', "
        "None, 10054, None))"),
        ("ERROR: [BiliBili] BV1: Unable to download JSON metadata: [WinError 10060] A connection attempt "
        "failed because the connected party did not properly respond after a period of time"),
        ("ERROR: [douyin] 7: Unable to download webpage: [WinError 10051] A socket operation was "
        "attempted to an unreachable network"),
        "ERROR: [douyin] 7: [WinError 10065] A socket operation was attempted to an unreachable host",
        ("ERROR: [youtube] abc: Unable to download webpage: [WinError 10053] An established connection "
        "was aborted by the software in your host machine"),
        ("ERROR: [youtube] abc: Unable to download webpage: [WinError 10061] No connection could be made "
        "because the target machine actively refused it"),
        "ERROR: unable to download video data: HTTP Error 503: Service Unavailable",
        "ERROR: unable to download video data: HTTP Error 502: Bad Gateway",
        "ERROR: unable to download video data: HTTP Error 504: Gateway Time-out",
        # Linux / macOS
        "ERROR: [youtube] abc: Unable to download webpage: [Errno -3] Temporary failure in name resolution",
        "ERROR: [youtube] abc: Unable to download webpage: [Errno 101] Network is unreachable",
        "ERROR: unable to download video data: IncompleteRead(1048576 bytes read, 52428800 more expected)",
        "ERROR: [tiktok] 1: Unable to download webpage: Remote end closed connection without response",
        ("ERROR: [youtube] abc: HTTPSConnectionPool(host='www.youtube.com', port=443): Read timed out. "
        "(read timeout=20.0)"),
    ],
)
def test_network_failures_on_windows_and_linux_are_retryable_network_errors(stderr):
    from frameflow.media.sources.errors import classify_ytdlp_failure

    assert classify_ytdlp_failure(stderr, had_cookies=False).code == ErrorCode.SOURCE_NETWORK_ERROR


def test_specific_rules_still_win_over_the_network_fallback():
    from frameflow.media.sources.errors import classify_ytdlp_failure

    assert (
        classify_ytdlp_failure("ERROR: Sign in to confirm you're not a bot. Connection aborted", had_cookies=False).code
        == ErrorCode.SOURCE_AUTH_REQUIRED
    )
    assert classify_ytdlp_failure("ERROR: HTTP Error 404: Not Found", had_cookies=False).code == ErrorCode.SOURCE_UNAVAILABLE


def test_memory_misfits_cannot_fill_the_scan_window(app_db, app_data_dir, make_job, monkeypatch):
    # 0.75 GiB free for new work: no extraction (1 GiB) fits, a download (0.25 GiB) does. With
    # 25 extractions ahead of it, the 20-job window used to hold only jobs that cannot start.
    monkeypatch.setattr(
        worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(available=3.0 * GIB, total=16 * GIB)
    )
    gate = _Gate()
    running = _queued(make_job, "translate")
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=4, cpu_budget=4)
    worker.start()
    try:
        assert _wait_for(lambda: running.id in gate.entered)
        for _ in range(25):
            _queued(make_job, "extract")
        download = _queued(make_job, "download")
        assert _wait_for(lambda: download.id in gate.entered)
        assert set(gate.entered) == {running.id, download.id}
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_a_head_starved_of_memory_gets_its_memory_kept_free(
    app_db, app_data_dir, make_job, fake_monotonic, monkeypatch
):
    memory = SimpleNamespace(available=3.5 * GIB, total=16 * GIB)
    monkeypatch.setattr(worker_module.psutil, "virtual_memory", lambda: memory)
    worker = JobWorker(app_db, app_data_dir=app_data_dir, monotonic=fake_monotonic, max_concurrency=4, cpu_budget=4)
    owned = make_job(kind="translate", state="running")
    worker._claimed_at[owned.id] = fake_monotonic() - 1000  # long past its warm-up
    head = _queued(make_job, "tts")  # needs 2 GiB; 1.5 GiB is free
    extract = _queued(make_job, "extract")
    _queued(make_job, "translate")
    conn = app_db.connection()

    def pick():
        picked = worker._pick(conn, (owned,), ())
        return picked[0].id if picked else None

    assert pick() == extract.id  # at first smaller work goes ahead
    fake_monotonic.advance(worker_module.STARVATION_S + 1)
    assert pick() is None  # now nothing may take the memory the head is waiting for
    memory.available = 4.5 * GIB
    assert pick() == head.id


def test_waiting_download_retry_shows_the_video_queued_not_failed(app_db, worker, fake_handlers, make_job):
    from frameflow.db.repositories.jobs import list_jobs
    from frameflow.db.repositories.sources import get_source_video, update_source_video
    from frameflow.services.source_view import compute_setup_status, compute_source_review

    def fail(ctx):
        with ctx.db.transaction() as tx:  # what the real download handler records
            update_source_video(
                tx, ctx.job.source_video_id, source_status="failed", error_code="SOURCE_NETWORK_ERROR"
            )
        return HandlerOutcome("failed", error_code=ErrorCode.SOURCE_NETWORK_ERROR, error_detail="x")

    fake_handlers["download"] = fail
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()
    conn = app_db.connection()
    source = get_source_video(conn, job.source_video_id)
    assert (source.source_status, source.error_code) == ("queued", None)
    # Even with a failed source (e.g. an older app version), a live download is shown as such.
    with app_db.transaction() as tx:
        update_source_video(tx, source.id, source_status="failed", error_code="SOURCE_NETWORK_ERROR")
    source = get_source_video(conn, source.id)
    jobs = list_jobs(conn, source_video_id=source.id)
    assert compute_setup_status(conn, source, jobs, compute_source_review(conn, source)) == "downloading"


def test_a_user_retry_starts_a_fresh_automatic_retry_budget(
    app_db, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    from frameflow.jobs.service import retry_job

    handle, calls = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR] * 10)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    for _ in range(4):
        worker.run_once()
        fake_monotonic.advance(91)
    assert get_job(app_db.connection(), job.id).state == "failed"
    publisher.published.clear()
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    assert worker.run_once() is True
    assert get_job(app_db.connection(), job.id).state == "queued"  # retried on its own again
    assert "Network error, retrying in 10 s (1/3)" in [e.message for e in publisher.published]
    assert calls == [1, 2, 3, 4, 5]


def test_startup_recovery_does_not_use_up_the_network_retry_budget(
    app_db, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    from frameflow.jobs.recovery import recover_on_startup
    from frameflow.jobs.service import start_attempt

    handle, _ = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR] * 10)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    worker.run_once()  # attempt 1: network error, retry 1/3 waits
    with app_db.transaction() as tx:
        start_attempt(tx, job.id)  # attempt 2 is running when the app quits
    recovery = recover_on_startup(app_db)
    assert job.id in recovery.requeued_job_ids
    publisher.published.clear()
    assert worker.run_once() is True  # attempt 3: network error again
    assert "Network error, retrying in 30 s (2/3)" in [e.message for e in publisher.published]


def test_retry_history_replay_resets_after_a_failure_that_needed_the_user():
    from frameflow.jobs.policy import retry_plan_for_history

    def attempts(*codes):
        return [
            SimpleNamespace(attempt_number=i + 1, state="failed", error_code=c) for i, c in enumerate(codes)
        ]

    net, cut = "SOURCE_NETWORK_ERROR", "SIDECAR_INTERRUPTED"
    assert retry_plan_for_history(attempts(net, net, net, net), max_attempts=4) is None
    # Four network failures used the budget up; the user retried; the next failure starts over.
    plan = retry_plan_for_history(attempts(net, net, net, net, net), max_attempts=4)
    assert plan is not None and plan.message.endswith("(1/3)")
    plan = retry_plan_for_history(attempts(net, cut, net), max_attempts=4)
    assert (plan.delay_s, plan.message) == (30.0, "Network error, retrying in 30 s (2/3)")
    assert retry_plan_for_history(attempts(net, "SOURCE_AUTH_REQUIRED", net), max_attempts=4).delay_s == 10


def test_error_class_of_download_failures():
    from frameflow.jobs.policy import classify_error

    # Failed with a rate limit means its one automatic retry is used up: wait and retry later.
    assert classify_error("SOURCE_RATE_LIMITED") == "needs_user_action"
    assert classify_error("SOURCE_NETWORK_ERROR") == "retryable"


def test_a_failed_apply_forgets_the_delayed_retry(app_db, worker, fake_handlers, make_job, monkeypatch):
    applying = []

    def fail(ctx):
        applying.append(True)
        return HandlerOutcome("failed", error_code=ErrorCode.SOURCE_NETWORK_ERROR, error_detail="x")

    real = worker_module.refresh_source_batch

    def refresh(tx, source_id):
        if applying:
            raise RuntimeError("disk full")
        return real(tx, source_id)

    fake_handlers["download"] = fail
    monkeypatch.setattr(worker_module, "refresh_source_batch", refresh)
    job = make_job(kind="download", state="queued", max_attempts=4)
    with pytest.raises(RuntimeError):
        worker.run_once()
    assert worker._not_before == {}
    assert get_job(app_db.connection(), job.id).state == "running"  # rolled back; recovery requeues it


def test_offline_project_jobs_are_skipped_by_the_parallel_scan(
    app_db, app_data_dir, make_job, make_project, make_source_video, plenty_of_memory, monkeypatch
):
    other = make_project()
    gate = _Gate()
    first = _queued(make_job, "translate")
    worker = _parallel(app_db, app_data_dir, gate, max_concurrency=4, cpu_budget=4)
    worker.start()
    try:
        assert _wait_for(lambda: first.id in gate.entered)
        monkeypatch.setattr(worker_module, "unavailable_project_ids", lambda conn: {other.id})
        offline_source = make_source_video(project_id=other.id)
        offline = make_job(
            kind="translate", state="queued", project_id=other.id, source_video_id=offline_source.id
        )
        online = _queued(make_job, "translate")
        assert _wait_for(lambda: online.id in gate.entered)
        time.sleep(0.1)
        assert offline.id not in gate.entered
    finally:
        gate.release.set()
        worker.stop(timeout_s=5)


def test_retried_warnings_do_not_decide_the_failure():
    from frameflow.media.sources.errors import classify_ytdlp_failure

    stderr = (
        "WARNING: [youtube] abc: Read timed out. Retrying (1/3)...\n"
        "WARNING: [youtube] abc: HTTP Error 429: Too Many Requests. Retrying (2/3)...\n"
        "ERROR: [youtube] abc: Unable to extract initial player response; please report this issue\n"
    )
    assert classify_ytdlp_failure(stderr, had_cookies=False).code == ErrorCode.SOURCE_EXTRACTOR_FAILED
    # Without any ERROR line the whole output still decides.
    assert (
        classify_ytdlp_failure("[download] Got error: Read timed out. Giving up", had_cookies=False).code
        == ErrorCode.SOURCE_NETWORK_ERROR
    )


def test_a_starving_job_keeps_its_claim_when_another_job_becomes_the_head(
    app_db, app_data_dir, make_job, fake_monotonic, monkeypatch
):
    memory = SimpleNamespace(available=3.5 * GIB, total=16 * GIB)
    monkeypatch.setattr(worker_module.psutil, "virtual_memory", lambda: memory)
    worker = JobWorker(app_db, app_data_dir=app_data_dir, monotonic=fake_monotonic, max_concurrency=4, cpu_budget=4)
    owned = make_job(kind="translate", state="running")
    worker._claimed_at[owned.id] = fake_monotonic() - 1000
    starving = _queued(make_job, "tts")  # needs 2 GiB; 1.5 GiB is free
    extract = _queued(make_job, "extract")
    conn = app_db.connection()

    def pick():
        picked = worker._pick(conn, (owned,), ())
        return picked[0].id if picked else None

    assert pick() == extract.id
    proxy = _queued(make_job, "proxy")  # proxies sort first: it is the new head, and it fits
    fake_monotonic.advance(30)
    assert pick() == proxy.id
    fake_monotonic.advance(31)  # 61 s since the voice step was first kept out
    assert pick() is None  # the new head did not restart its wait
    memory.available = 4.5 * GIB
    assert pick() in (starving.id, proxy.id)
    assert worker._starving is not None and worker._starving[0] == starving.id


def test_cancel_and_retry_while_waiting_for_a_backoff_gets_a_fresh_budget(
    app_db, worker, fake_handlers, make_job, fake_monotonic, publisher
):
    from frameflow.jobs.service import retry_job

    handle, calls = _failing_then_completed([ErrorCode.SOURCE_NETWORK_ERROR] * 10)
    fake_handlers["download"] = handle
    job = make_job(kind="download", state="queued", max_attempts=4)
    for _ in range(3):  # three failures: the last automatic retry (90 s) is waiting
        worker.run_once()
        fake_monotonic.advance(31)
    assert get_job(app_db.connection(), job.id).state == "queued"
    with app_db.transaction() as tx:
        cancel_job(tx, job.id)
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    publisher.published.clear()
    assert worker.run_once() is True  # the user's retry runs at once and fails again
    assert get_job(app_db.connection(), job.id).state == "queued"
    assert "Network error, retrying in 10 s (1/3)" in [e.message for e in publisher.published]
    assert calls == [1, 2, 3, 4]


def test_a_job_counts_as_warming_until_its_models_have_loaded(
    app_db, app_data_dir, make_job, fake_monotonic, monkeypatch
):
    from frameflow.media.compute import TaskCompute

    monkeypatch.setattr(
        worker_module.psutil, "virtual_memory", lambda: SimpleNamespace(available=10 * GIB, total=16 * GIB)
    )
    worker = JobWorker(app_db, app_data_dir=app_data_dir, monotonic=fake_monotonic, max_concurrency=4)
    owned = make_job(kind="extract", state="running")
    worker._claimed_at[owned.id] = fake_monotonic() - 1000  # long past the fixed warm-up
    worker._needs[owned.id] = worker_module.JobNeed(2.5)
    task = TaskCompute(True, models_loading=1)  # e.g. waiting for a speech-model load slot
    worker._tasks[owned.id] = task
    assert worker._free_gib((owned,)) == pytest.approx(10 - 2 - 2.5)
    task.models_loading, task.models_loaded = 0, True
    assert worker._free_gib((owned,)) == pytest.approx(10 - 2)
    # Claimed a moment ago and nothing loaded yet: warming by the fixed time.
    worker._tasks.pop(owned.id)
    worker._claimed_at[owned.id] = fake_monotonic()
    assert worker._free_gib((owned,)) == pytest.approx(10 - 2 - 2.5)


def test_a_lone_heavy_job_gets_every_core_and_a_batch_splits_them(
    app_db, app_data_dir, make_job, plenty_of_memory, monkeypatch
):
    from frameflow.media.compute import job_cpu_threads

    monkeypatch.setattr(worker_module, "physical_cores", lambda: 8)
    monkeypatch.setattr("frameflow.jobs.priority.physical_cores", lambda: 8)
    seen: dict[str, int] = {}
    release = threading.Event()

    def handle(ctx):
        seen[ctx.job.id] = job_cpu_threads()
        release.wait(4)
        return HandlerOutcome("completed")

    worker = JobWorker(
        app_db, app_data_dir=app_data_dir, resolve_handler=lambda _: handle,
        poll_interval_s=0.01, max_concurrency=6, cpu_budget=4,
    )
    lone = _queued(make_job, "extract")
    worker.start()
    try:
        assert _wait_for(lambda: lone.id in seen)
        assert seen[lone.id] == 8
    finally:
        release.set()
        worker.stop(timeout_s=5)
