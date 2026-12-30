import subprocess
import sys

import pytest
from frameflow.db.repositories.jobs import get_job, list_job_attempts
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.jobs.lock import WorkerLock
from frameflow.jobs.recovery import recover_on_startup
from frameflow.jobs.service import create_job, enqueue_job, start_attempt


@pytest.mark.parametrize(
    "kind",
    ["download", "proxy", "separate", "extract", "translate", "tts", "render", "preview_render"],
)
def test_requeues_interrupted(app_db, project, make_source_video, kind):
    src = make_source_video()
    with app_db.transaction() as tx:
        j = enqueue_job(
            tx,
            create_job(
                tx,
                kind=JobKind(kind),
                project_id=project.id,
                source_video_id=src.id,
                input_snapshot_hash=sha256_json({}),
            ).id,
        )
        start_attempt(tx, j.id)
    result = recover_on_startup(app_db)
    assert result.requeued_job_ids == [j.id]
    assert get_job(app_db.connection(), j.id).state == "queued"
    assert list_job_attempts(app_db.connection(), j.id)[0].error_code == "SIDECAR_INTERRUPTED"
    assert recover_on_startup(app_db).interrupted_job_ids == []


def test_lock_cross_process(app_data_dir):
    lock = WorkerLock(app_data_dir)
    lock.acquire()
    try:
        code = (
            "from pathlib import Path; from frameflow.jobs.lock import WorkerLock; WorkerLock(Path("
            + repr(str(app_data_dir))
            + ")).acquire()"
        )
        child = subprocess.run([sys.executable, "-c", code], capture_output=True, check=False)
        assert child.returncode != 0
    finally:
        lock.release()
    child = subprocess.run([sys.executable, "-c", code], capture_output=True, check=False)
    assert child.returncode == 0


def test_sidecar_takes_over_when_previous_worker_releases_lock(app_context, monkeypatch):
    import threading
    from dataclasses import replace

    from frameflow.jobs import runtime

    app_context.settings = replace(app_context.settings, run_job_worker=True)
    previous = WorkerLock(app_context.settings.app_data_dir)
    previous.acquire()
    started = threading.Event()
    recovered = threading.Event()
    class Worker:
        _thread = None
        def __init__(self, *args, **kwargs): pass
        def start(self):
            assert recovered.is_set()
            started.set()
        def stop(self): pass
    monkeypatch.setattr(runtime, "JobWorker", Worker)
    monkeypatch.setattr(runtime, "recover_on_startup", lambda db, **_: recovered.set())
    monkeypatch.setattr(runtime.handlers, "RECOVERY_HOOKS", [])
    try:
        runtime.acquire_worker_and_recover_hook(app_context)
        runtime.start_job_worker_hook(app_context)
        assert app_context.worker is None
        previous.release()
        assert started.wait(4), "The sidecar never retried acquiring the worker lock"
        assert app_context.worker_lock is not None
    finally:
        previous.release()
        runtime.stop_job_worker_hook(app_context)


def test_shutdown_cancels_pending_worker_takeover(app_context):
    from dataclasses import replace

    from frameflow.jobs import runtime

    app_context.settings = replace(app_context.settings, run_job_worker=True)
    previous = WorkerLock(app_context.settings.app_data_dir)
    previous.acquire()
    try:
        runtime.start_job_worker_hook(app_context)
        runtime.stop_job_worker_hook(app_context)
        assert app_context.worker_retry_thread is None
        assert app_context.worker is None
        assert app_context.worker_lock is None
    finally:
        previous.release()


def test_stop_retains_lock_until_blocking_handler_exits(
    app_context, app_db, project, make_source_video
):
    import threading

    from frameflow.jobs.handlers import HandlerOutcome
    from frameflow.jobs.lock import WorkerLocked
    from frameflow.jobs.runtime import stop_job_worker_hook
    from frameflow.jobs.worker import JobWorker

    src = make_source_video()
    with app_db.transaction() as tx:
        enqueue_job(
            tx,
            create_job(
                tx,
                kind=JobKind.proxy,
                project_id=project.id,
                source_video_id=src.id,
                input_snapshot_hash=sha256_json({}),
            ).id,
        )
    entered = threading.Event()
    release = threading.Event()

    def handler(ctx):
        entered.set()
        release.wait(5)
        return HandlerOutcome("completed")

    worker = JobWorker(
        app_db, app_data_dir=app_context.settings.app_data_dir, resolve_handler=lambda kind: handler
    )
    app_context.worker = worker
    app_context.worker_lock = WorkerLock(app_context.settings.app_data_dir)
    app_context.worker_lock.acquire()
    worker.start()
    assert entered.wait(2)
    worker.stop(timeout_s=0.01)
    assert worker._thread is not None and worker._thread.is_alive()
    old_stop = worker.stop
    worker.stop = lambda: old_stop(timeout_s=0.01)
    stop_job_worker_hook(app_context)
    assert app_context.worker_lock is not None
    with pytest.raises(WorkerLocked):
        WorkerLock(app_context.settings.app_data_dir).acquire()
    release.set()
    old_stop(timeout_s=2)
    stop_job_worker_hook(app_context)
    assert app_context.worker_lock is None


@pytest.mark.parametrize(
    "terminal,expected",
    [
        ("completed", "ready"),
        ("failed", "failed"),
        ("cancelled", "needs_attention"),
        ("waiting_review", "needs_attention"),
    ],
)
def test_source_review_uses_insertion_order_for_equal_timestamps(
    app_db, project, make_source_video, terminal, expected
):
    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.jobs.service import transition_job
    from frameflow.services.source_view import compute_source_review

    src = make_source_video()
    with app_db.transaction() as tx:
        create_job(
            tx,
            kind=JobKind.extract,
            project_id=project.id,
            source_video_id=src.id,
            input_snapshot_hash=sha256_json({}),
        )
        new = enqueue_job(
            tx,
            create_job(
                tx,
                kind=JobKind.extract,
                project_id=project.id,
                source_video_id=src.id,
                input_snapshot_hash=sha256_json({}),
            ).id,
        )
        start_attempt(tx, new.id)
        transition_job(
            tx,
            new.id,
            JobState(terminal),
            attempt_state=JobAttemptState.completed
            if terminal in ("completed", "waiting_review")
            else JobAttemptState(terminal),
            error_code="RENDER_FAILED" if terminal != "completed" else None,
        )
    assert compute_source_review(app_db.connection(), src).state == expected
