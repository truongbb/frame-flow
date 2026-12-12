import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest
from frameflow.domain.enums import JobKind
from frameflow.errors import ErrorCode, NotFound
from frameflow.jobs.handlers import (
    CancelToken,
    HandlerOutcome,
    JobCancelled,
    clear_handlers,
    get_handler,
    register_handler,
    run_handler,
)
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.logging.redaction import register_secret

SPAWNER = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(sys.argv[1], "w") as f:
    f.write(f"{__import__('os').getpid()} {child.pid}")
time.sleep(60)
"""

PIPE_HOLDER = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print("parent done", flush=True)
"""


def wait_until(pred, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def test_register_get_and_replace_handler():
    clear_handlers()

    def h1(ctx):
        return HandlerOutcome("completed")

    def h2(ctx):
        return HandlerOutcome("completed")

    register_handler(JobKind.download, h1)
    register_handler(JobKind.download, h2)
    assert get_handler(JobKind.download) is h2
    with pytest.raises(LookupError):
        get_handler(JobKind.render)
    clear_handlers()


def test_handler_outcome_validates_error_code():
    with pytest.raises(ValueError):
        HandlerOutcome("failed")
    with pytest.raises(ValueError):
        HandlerOutcome("waiting_review")
    with pytest.raises(ValueError):
        HandlerOutcome("completed", error_code=ErrorCode.INTERNAL_ERROR)


def test_run_handler_maps_job_cancelled_to_cancelled(job_context, make_job):
    ctx = job_context(make_job(state="queued"))

    def handler(c):
        raise JobCancelled()

    assert run_handler(handler, ctx).state == "cancelled"


def test_run_handler_checks_cancellation_before_invoking(job_context, make_job):
    ctx = job_context(make_job(state="queued"))
    ctx.cancel.cancel()
    calls = []
    result = run_handler(lambda c: calls.append(1) or HandlerOutcome("completed"), ctx)
    assert result.state == "cancelled" and calls == []


def test_run_handler_maps_frameflow_error_to_failed_with_code(job_context, make_job):
    ctx = job_context(make_job(state="queued"))

    def handler(c):
        raise NotFound("x")

    r = run_handler(handler, ctx)
    assert r.state == "failed" and r.error_code == ErrorCode.NOT_FOUND and r.error_detail == "x"


def test_run_handler_hides_unexpected_exception_message(job_context, make_job, caplog):
    register_secret("sekret-cookie-value-123")

    def boom(ctx):
        raise RuntimeError("sekret-cookie-value-123")

    r = run_handler(boom, job_context(make_job(state="queued")))
    assert r.state == "failed" and r.error_code == ErrorCode.INTERNAL_ERROR
    assert "sekret-cookie-value-123" not in (r.error_detail or "")
    assert "sekret-cookie-value-123" not in caplog.text


def test_run_handler_redacts_outcome_detail(job_context, make_job):
    register_secret("another-secret-777")
    ctx = job_context(make_job(state="queued"))
    r = run_handler(
        lambda c: HandlerOutcome(
            "failed", error_code=ErrorCode.SOURCE_UNAVAILABLE, error_detail="x another-secret-777"
        ),
        ctx,
    )
    assert r.error_detail == "x [REDACTED]"


def test_run_subprocess_returns_output_and_nonzero_exit_without_raising():
    cp = run_cancellable_subprocess(
        [sys.executable, "-c", "import sys; print('hi'); sys.exit(3)"], cancel=CancelToken()
    )
    assert cp.returncode == 3 and cp.stdout.strip() == b"hi"


def test_run_subprocess_rejects_string_argv():
    with pytest.raises(TypeError):
        run_cancellable_subprocess("echo hi", cancel=CancelToken())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        run_cancellable_subprocess([], cancel=CancelToken())


def test_run_subprocess_refuses_to_spawn_after_cancel(tmp_path):
    token = CancelToken()
    token.cancel()
    marker = tmp_path / "spawned"
    with pytest.raises(JobCancelled):
        run_cancellable_subprocess(
            [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"], cancel=token
        )
    time.sleep(0.2)
    assert not marker.exists()


def test_cancel_kills_process_tree_including_grandchild(tmp_path):
    spawner = tmp_path / "spawner.py"
    spawner.write_text(SPAWNER)
    pids_file = tmp_path / "pids"
    token = CancelToken()
    timer = threading.Timer(1.0, token.cancel)
    timer.start()
    try:
        with pytest.raises(JobCancelled):
            run_cancellable_subprocess([sys.executable, str(spawner), str(pids_file)], cancel=token)
    finally:
        timer.cancel()
    pids = [int(x) for x in pids_file.read_text().split()]
    assert len(pids) == 2
    assert wait_until(lambda: not any(alive(p) for p in pids), 5)


def test_exited_parent_with_pipe_inheriting_descendant_is_bounded(tmp_path):
    script = tmp_path / "holder.py"
    script.write_text(PIPE_HOLDER)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_cancellable_subprocess([sys.executable, str(script)], cancel=CancelToken())
    assert time.monotonic() - started < 5


def test_cancel_and_deadline_still_checked_after_direct_child_exit(tmp_path, monkeypatch):
    from frameflow.jobs import subprocess_runner

    script = tmp_path / "holder.py"
    script.write_text(PIPE_HOLDER)
    monkeypatch.setattr(subprocess_runner, "EOF_GRACE_S", 30.0)
    token = CancelToken()
    timer = threading.Timer(1.0, token.cancel)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(JobCancelled):
            run_cancellable_subprocess([sys.executable, str(script)], cancel=token)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 5
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_cancellable_subprocess(
            [sys.executable, str(script)], cancel=CancelToken(), timeout_s=1.0
        )
    assert time.monotonic() - started < 5


def test_run_subprocess_timeout_kills_child():
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_cancellable_subprocess(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cancel=CancelToken(),
            timeout_s=0.5,
        )
    assert time.monotonic() - started < 5


def test_fake_job_context_project_job_work_dir(job_context, make_job, project):
    ctx = job_context(make_job(kind="download", state="queued"))
    assert ctx.work_dir == Path(project.root_path) / "work" / ctx.job.id / "attempt-1"
    assert ctx.work_dir.is_dir()
    assert ctx.job.state == "running" and ctx.job.active_attempt_id == ctx.attempt.id


def test_fake_job_context_projectless_job_uses_app_data(job_context, make_job, app_data_dir):
    ctx = job_context(
        make_job(kind="tool_update", project_id=None, source_video_id=None, state="queued")
    )
    assert ctx.project_root == app_data_dir == ctx.app_data_dir
    assert ctx.work_dir == app_data_dir / "work" / ctx.job.id / "attempt-1"
