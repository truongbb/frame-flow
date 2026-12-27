"""Exercise real queue claims and handler lifetimes across background worker slots."""

import threading
import time

from frameflow.db.repositories.jobs import get_job
from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.service import cancel_job
from frameflow.jobs.worker import JobWorker


def _wait_for(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_two_final_renders_run_concurrently_and_cancel_is_per_job(
    app_db, app_data_dir, make_job, make_source_video
):
    entered = [threading.Event(), threading.Event()]
    release = threading.Event()
    jobs = [make_job(kind="render", state="queued", source_video_id=make_source_video().id) for _ in range(2)]
    ids = [j.id for j in jobs]

    def handle(ctx):
        entered[ids.index(ctx.job.id)].set()
        while not release.wait(.01):
            ctx.cancel.raise_if_cancelled()
        return HandlerOutcome("completed")

    worker = JobWorker(app_db, app_data_dir=app_data_dir, resolve_handler=lambda _: handle, max_concurrency=2, poll_interval_s=.01)
    worker.start()
    try:
        assert all(e.wait(2) for e in entered), "the two renders must overlap"
        with app_db.transaction() as tx:
            cancel_job(tx, jobs[1].id)
        worker.request_cancel(jobs[1].id)
        assert _wait_for(lambda: jobs[1].id not in worker.current_job_ids)
        assert jobs[0].id in worker.current_job_ids
        release.set()
        assert _wait_for(lambda: get_job(app_db.connection(), jobs[0].id).state == "completed")
        assert get_job(app_db.connection(), jobs[1].id).state == "cancelled"
    finally:
        release.set()
        worker.stop(timeout_s=5)


def test_same_video_does_not_overlap_and_does_not_block_other_videos(
    app_db, app_data_dir, make_job, make_source_video
):
    first_source, other_source = make_source_video(), make_source_video()
    first = make_job(kind="render", state="queued", source_video_id=first_source.id)
    second = make_job(kind="render", state="queued", source_video_id=first_source.id)
    other = make_job(kind="render", state="queued", source_video_id=other_source.id)
    entered = set()
    release = threading.Event()

    def handle(ctx):
        entered.add(ctx.job.id)
        release.wait(4)
        return HandlerOutcome("completed")

    worker = JobWorker(app_db, app_data_dir=app_data_dir, resolve_handler=lambda _: handle, max_concurrency=2, poll_interval_s=.01)
    worker.start()
    try:
        assert _wait_for(lambda: first.id in entered and other.id in entered)
        assert second.id not in entered
        release.set()
        assert _wait_for(lambda: get_job(app_db.connection(), second.id).state == "completed")
    finally:
        release.set()
        worker.stop(timeout_s=5)
