import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from subprocess import CompletedProcess
from threading import Event

import pytest
from frameflow.db.repositories.recap import create_recap_project, insert_recap_item
from frameflow.db.rows import select
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.recap import RecapItem, RecapJobAttempt, RecapProject
from frameflow.domain.types import new_id
from frameflow.errors import InvalidStateTransition, NotFound
from frameflow.jobs import recap_handlers, recap_worker
from frameflow.jobs.recap_handlers import RecapHandlerOutcome, UnknownProviderOutcome
from frameflow.jobs.recap_runtime import start_recap_worker_hook, stop_recap_worker_hook
from frameflow.jobs.recap_worker import RecapWorker
from frameflow.media.tools import FfmpegTools
from frameflow.services.recap.ingest import import_local_video
from frameflow.services.recap.jobs import (
    cancel_recap_job,
    enqueue_recap_stage,
    get_job,
    resume_recap_item,
    retry_recap_job,
)


@pytest.fixture
def ctx(app_context):
    app_context.settings = replace(app_context.settings, ai_recap_studio=True)
    return app_context


def create_recap(ctx, project):
    rid = new_id()
    with ctx.db.transaction() as tx:
        create_recap_project(
            tx,
            RecapProject(
                id=rid,
                project_id=project.id,
                name=rid,
                settings={"rights_acknowledged": True},
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
    return rid


@pytest.fixture
def rid(ctx, project):
    return create_recap(ctx, project)


def enqueue(ctx, project, rid, stage="understand"):
    with ctx.db.transaction() as tx:
        iid = None
        if stage != "assemble":
            iid = new_id()
            insert_recap_item(
                tx,
                project.id,
                RecapItem(id=iid, recap_project_id=rid, ordinal=0, source_kind="local"),
            )
        return enqueue_recap_stage(tx, project.id, rid, iid, stage, "hash")


def attempts(ctx, job):
    return select(
        ctx.db.connection(),
        "recap_job_attempts",
        RecapJobAttempt,
        "job_id=?",
        (job.id,),
        "attempt_number",
    )


def read_job(ctx, job):
    return get_job(ctx.db.connection(), job.recap_project_id, job.id)


@pytest.fixture
def local_import(ctx, project, rid, monkeypatch):
    source = Path(project.root_path) / "source.mp4"
    source.write_bytes(b"original media")
    with ctx.db.transaction() as tx:
        item = import_local_video(project, rid, str(source), tx)
        job_id = tx.conn.execute(
            "SELECT id FROM recap_jobs WHERE item_id=?", (item.id,)
        ).fetchone()[0]
    monkeypatch.setattr(
        recap_handlers,
        "resolve_ffmpeg_tools",
        lambda settings: FfmpegTools(Path("ffmpeg"), Path("ffprobe")),
    )
    return get_job(ctx.db.connection(), rid, job_id)


def test_external_local_import_is_snapshotted_inside_project(ctx, project, rid, tmp_path):
    source = tmp_path / "outside.mp4"
    source.write_bytes(b"stable media")
    with ctx.db.transaction() as tx:
        item = import_local_video(project, rid, str(source), tx)
        payload = json.loads(tx.conn.execute(
            "SELECT json_extract(settings_json, ?) FROM recap_projects WHERE id=?",
            (f"$.import_inputs.{item.id}", rid),
        ).fetchone()[0])
    copied = Path(project.root_path) / payload["path"]
    assert payload["path"].startswith(f"recap/{rid}/imports/")
    assert copied.is_file() and payload["size_bytes"] == copied.stat().st_size
    source.unlink()
    assert copied.read_bytes() == b"stable media"


def fake_media(argv, *, cancel, cwd, timeout_s):
    cancel.raise_if_cancelled()
    if argv[0] == "ffprobe":
        probe = {
            "format": {"duration": "1.25"},
            "streams": [
                {
                    "codec_type": "video",
                    "index": 0,
                    "codec_name": "h264",
                    "width": 320,
                    "height": 180,
                }
            ],
        }
        return CompletedProcess(argv, 0, json.dumps(probe).encode(), b"")
    assert argv[0] == "ffmpeg"
    Path(argv[-1]).write_bytes(b"normalized media")
    return CompletedProcess(argv, 0, b"", b"")


def test_worker_publishes_import_and_updates_item(ctx, project, local_import, monkeypatch):
    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", fake_media)
    assert RecapWorker(ctx.db, app=ctx).run_once()
    job = read_job(ctx, local_import)
    assert job.status == "completed" and job.checkpoint_artifact_id
    row = (
        ctx.db.connection()
        .execute(
            """SELECT i.duration_ms,i.revision,a.id,a.rel_path,a.sha256 FROM recap_items i
        JOIN recap_artifacts a ON i.source_artifact_id=a.id WHERE i.id=?""",
            (job.item_id,),
        )
        .fetchone()
    )
    assert tuple(row[:3]) == (1250, job.input_revision + 1, job.checkpoint_artifact_id)
    assert (Path(project.root_path) / row[3]).read_bytes() == b"normalized media"
    assert row[4] == sha256_bytes(b"normalized media")
    assert attempts(ctx, job)[0].result_state["checkpoint"] == {
        "artifact_id": job.checkpoint_artifact_id
    }
    assert not RecapWorker(ctx.db, app=ctx).run_once()
    assert len(attempts(ctx, job)) == 1


def test_worker_records_new_attempt_on_retry(ctx, project, rid):
    job = enqueue(ctx, project, rid)
    calls = []

    def provider(context):
        calls.append(context.job.id)
        if len(calls) == 1:
            raise TimeoutError()
        return RecapHandlerOutcome()

    worker = RecapWorker(ctx.db, handlers={job.stage: provider})
    assert worker.run_once()
    assert read_job(ctx, job).status == "failed"
    assert retry_recap_job(ctx, rid, job.id).status == "queued"
    assert worker.run_once()
    first, second = attempts(ctx, job)
    assert first.id != second.id and first.finished_at and second.finished_at
    assert [(a.attempt_number, a.status) for a in (first, second)] == [
        (1, "failed"),
        (2, "completed"),
    ]
    assert calls == [job.id, job.id]


def test_resume_reuses_committed_checkpoint(ctx, project, rid, local_import, monkeypatch):
    calls = []

    def media(*args, **kwargs):
        calls.append(args[0][0])
        return fake_media(*args, **kwargs)

    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", media)
    assert RecapWorker(ctx.db, app=ctx).run_once()
    job = read_job(ctx, local_import)
    assert job.status == "completed"
    # A later import of the same input uses the committed artifact at the new item revision.
    with ctx.db.transaction() as tx:
        followup = enqueue_recap_stage(tx, project.id, rid, job.item_id, "import", job.input_hash)
        tx.conn.execute(
            "UPDATE recap_jobs SET status='paused',checkpoint_artifact_id=? WHERE id=?",
            (job.checkpoint_artifact_id, followup.id),
        )
    resumed = resume_recap_item(ctx, job.item_id, rid, project_id=project.id)
    assert resumed.id == followup.id and resumed.status == "queued"
    assert RecapWorker(ctx.db, app=ctx).run_once()
    assert read_job(ctx, resumed).status == "completed"
    assert calls == ["ffprobe", "ffmpeg", "ffprobe"]
    assert ctx.db.connection().execute("SELECT count(*) FROM recap_artifacts").fetchone()[0] == 1


def test_resume_rejects_item_from_other_recap(ctx, project, rid, make_project):
    job = enqueue(ctx, project, rid)
    cancel_recap_job(ctx, rid, job.id, pause=True)
    other = create_recap(ctx, project)
    with pytest.raises(NotFound):
        resume_recap_item(ctx, job.item_id, other, project_id=project.id)
    with pytest.raises(NotFound):
        resume_recap_item(ctx, job.item_id, rid, project_id=make_project().id)
    assert read_job(ctx, job).status == "paused"


def test_serial_claim_order_and_no_duplicate_publish_after_restart(ctx, project, rid):
    jobs = [enqueue(ctx, project, rid) for _ in range(3)]
    published = []

    def handler(context):
        assert not worker.run_once()
        return RecapHandlerOutcome(publish=lambda tx: published.append(context.job.id))

    worker = RecapWorker(ctx.db, handlers={"understand": handler})
    for _ in jobs:
        assert worker.run_once()
    assert not RecapWorker(ctx.db, handlers={"understand": handler}).run_once()
    assert published == [j.id for j in sorted(jobs, key=lambda j: (j.created_at, j.id))]


def test_cancel_before_handler(ctx, project, rid):
    job = enqueue(ctx, project, rid)
    cancel_recap_job(ctx, rid, job.id)
    assert not RecapWorker(ctx.db, handlers={job.stage: lambda c: pytest.fail()}).run_once()
    assert attempts(ctx, job) == []


@pytest.mark.parametrize("outcome", ["completed", "failed", "paused"])
def test_cancel_during_handler_wins_and_registers_nothing(ctx, project, rid, outcome):
    job = enqueue(ctx, project, rid)
    calls = []

    def handler(context):
        cancel_recap_job(ctx, rid, job.id, pause=outcome == "paused")
        assert context.cancel.is_cancelled()
        if outcome == "failed":
            raise RuntimeError()
        return RecapHandlerOutcome(
            checkpoint={"artifact_id": new_id()}, publish=lambda tx: calls.append(job.id)
        )

    ctx.recap_worker = RecapWorker(ctx.db, handlers={job.stage: handler})
    assert ctx.recap_worker.run_once()
    result = read_job(ctx, job)
    assert result.status == ("paused" if outcome == "paused" else "cancelled")
    assert not result.checkpoint_artifact_id and not calls
    assert attempts(ctx, job)[0].status == "cancelled"


def test_cancel_during_subprocess(ctx, project, rid):
    job = enqueue(ctx, project, rid)
    spawned = Event()

    def handler(context):
        context.run_subprocess(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            on_spawn=lambda pid: spawned.set(),
            timeout_s=10,
        )
        pytest.fail("Child should be cancelled")

    ctx.recap_worker = RecapWorker(ctx.db, handlers={job.stage: handler})
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(ctx.recap_worker.run_once)
        assert spawned.wait(5)
        cancel_recap_job(ctx, rid, job.id)
        assert future.result(timeout=5)
    assert read_job(ctx, job).status == "cancelled"
    assert attempts(ctx, job)[0].status == "cancelled"


def check_stale(ctx, project, rid, stage):
    job = enqueue(ctx, project, rid, stage)
    events = []

    def handler(context):
        events.append("started")
        with ctx.db.transaction() as tx:
            if stage == "assemble":
                tx.conn.execute("UPDATE recap_projects SET revision=revision+1 WHERE id=?", (rid,))
            else:
                tx.conn.execute(
                    "UPDATE recap_items SET revision=revision+1 WHERE id=?", (job.item_id,)
                )
        return RecapHandlerOutcome(publish=lambda tx: events.append("published"))

    assert RecapWorker(ctx.db, handlers={stage: handler}).run_once()
    assert events == ["started"]
    assert read_job(ctx, job).status == "failed"
    assert attempts(ctx, job)[0].error_code == "stale_revision"


def test_stale_item_revision_cannot_publish(ctx, project, rid):
    check_stale(ctx, project, rid, "understand")


def test_stale_project_revision_cannot_publish(ctx, project, rid):
    check_stale(ctx, project, rid, "assemble")


def test_unknown_provider_result_needs_review_without_retry(ctx, project, rid):
    job = enqueue(ctx, project, rid)

    def handler(context):
        raise UnknownProviderOutcome("lost response")

    worker = RecapWorker(ctx.db, handlers={job.stage: handler})
    assert worker.run_once()
    assert read_job(ctx, job).status == "needs_review"
    with pytest.raises(InvalidStateTransition):
        retry_recap_job(ctx, rid, job.id)
    assert not worker.run_once()
    assert len(attempts(ctx, job)) == 1
    assert attempts(ctx, job)[0].error_code == "unknown_provider_outcome"


@pytest.mark.parametrize("mode", ["token", "database", "both"])
def test_unknown_provider_cancel_race_is_cancelled(ctx, project, rid, mode):
    job = enqueue(ctx, project, rid)

    def handler(context):
        if mode == "token":
            context.cancel.cancel()
        else:
            cancel_recap_job(ctx, rid, job.id)
        raise UnknownProviderOutcome("late response")

    worker = RecapWorker(ctx.db, handlers={job.stage: handler})
    if mode == "both":
        ctx.recap_worker = worker
    assert worker.run_once()
    assert read_job(ctx, job).status == "cancelled"
    assert attempts(ctx, job)[0].status == "cancelled"


def test_disabled_enqueue_rejected(ctx, project, rid):
    ctx.settings = replace(ctx.settings, ai_recap_studio=False)
    with ctx.db.transaction() as tx, pytest.raises(InvalidStateTransition):
        enqueue_recap_stage(
            tx, project.id, rid, None, "assemble", "hash", enabled=ctx.settings.ai_recap_studio
        )
    job = enqueue(ctx, project, rid)
    assert not RecapWorker(ctx.db, app=ctx).run_once()
    assert read_job(ctx, job).status == "queued"
    cancel_recap_job(ctx, rid, job.id)
    with pytest.raises(InvalidStateTransition):
        retry_recap_job(ctx, rid, job.id)


def test_local_import_does_not_hold_database_writer(ctx, local_import, monkeypatch):
    probes = []

    def runner(argv, **kwargs):
        # A second connection cannot acquire this lock while the worker has a write transaction.
        conn = sqlite3.connect(ctx.db.path, timeout=0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("COMMIT")
            probes.append(argv[0])
        finally:
            conn.close()
        return fake_media(argv, **kwargs)

    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", runner)
    assert RecapWorker(ctx.db, app=ctx).run_once()
    assert probes == ["ffprobe", "ffmpeg", "ffprobe"]
    assert read_job(ctx, local_import).status == "completed"


def test_runtime_start_stop_joins_worker(ctx):
    ctx.settings = replace(ctx.settings, run_job_worker=True)
    start_recap_worker_hook(ctx)
    thread = ctx.recap_worker_thread
    try:
        assert thread and thread.is_alive()
        start_recap_worker_hook(ctx)
        assert ctx.recap_worker_thread is thread
    finally:
        stop_recap_worker_hook(ctx)
    assert not thread.is_alive() and ctx.recap_worker_thread is None
    assert ctx.recap_worker is None


def test_runtime_exclusive_recovery(ctx, project, rid):
    job = enqueue(ctx, project, rid)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE recap_jobs SET status='running' WHERE id=?", (job.id,))
        tx.conn.execute(
            """INSERT INTO recap_job_attempts(id,job_id,attempt_number,status,started_at)
            VALUES (?,?,1,'running',?)""",
            (new_id(), job.id, tx.now_iso),
        )
    ctx.settings = replace(ctx.settings, run_job_worker=True)
    second = replace(ctx)
    start_recap_worker_hook(ctx)
    try:
        start_recap_worker_hook(second)
        assert ctx.recap_worker and not second.recap_worker
        assert read_job(ctx, job).status == "needs_review"
        assert attempts(ctx, job)[0].error_code == "interrupted"
    finally:
        stop_recap_worker_hook(second)
        stop_recap_worker_hook(ctx)


def test_disabled_runtime_retires_interrupted_attempt_without_claiming_queued_work(
    ctx, api_client, make_project,
):
    # Create after classic job-worker recovery so it has no queued retention job.
    project = make_project()
    project_headers = {"X-FrameFlow-Project": project.id}
    rid = create_recap(ctx, project)
    running = enqueue(ctx, project, rid)
    queued = enqueue(ctx, project, rid, stage="import")
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE recap_jobs SET status='running' WHERE id=?", (running.id,))
        tx.conn.execute(
            "INSERT INTO recap_job_attempts(id,job_id,attempt_number,status,started_at) "
            "VALUES (?,?,1,'running',?)", (new_id(), running.id, tx.now_iso),
        )
    ctx.settings = replace(ctx.settings, ai_recap_studio=False, run_job_worker=True)
    start_recap_worker_hook(ctx)
    assert ctx.recap_worker is None and ctx.recap_worker_thread is None
    assert read_job(ctx, running).status == "needs_review"
    assert attempts(ctx, running)[0].status == "failed"
    assert attempts(ctx, running)[0].error_code == "interrupted"
    assert read_job(ctx, queued).status == "queued"
    assert not attempts(ctx, queued)

    project_url = f"/projects/{project.id}"
    recap_url = f"{project_url}/recap/{rid}"
    assert api_client.delete(recap_url, headers=project_headers).status_code == 409
    assert api_client.delete(project_url + "?delete_files=true").json()["code"] == "PROJECT_BUSY"
    cancel = api_client.post(f"{recap_url}/jobs/{queued.id}/cancel", headers=project_headers)
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    assert api_client.post(f"{recap_url}/jobs/{queued.id}/retry", headers=project_headers).status_code == 409
    delete = api_client.delete(project_url + "?delete_files=true")
    assert delete.status_code == 200, delete.text


def test_resume_route_checks_recap_and_revision(ctx, project, project_headers, api_client, rid, local_import, monkeypatch):
    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", fake_media)
    assert RecapWorker(ctx.db, app=ctx).run_once()
    original = read_job(ctx, local_import)
    assert original.status == "completed"
    with ctx.db.transaction() as tx:
        job = enqueue_recap_stage(tx,project.id,rid,original.item_id,"import",original.input_hash)
        tx.conn.execute("UPDATE recap_jobs SET status='paused', checkpoint_artifact_id=? WHERE id=?",
            (original.checkpoint_artifact_id,job.id))
    other = create_recap(ctx, project)

    def resume(recap_id):
        return api_client.post(
            f"/projects/{project.id}/recap/{recap_id}/items/{job.item_id}/resume",
            headers=project_headers,
        )

    assert resume(other).status_code == 404
    assert read_job(ctx, job).status == "paused"
    assert resume(rid).status_code == 200
    cancel_recap_job(ctx, rid, job.id, pause=True)
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE recap_items SET revision=revision+1 WHERE id=?", (job.item_id,))
    assert resume(rid).status_code == 409
    assert read_job(ctx, job).status == "paused"


def test_fresh_assemble_completes_at_current_project_revision(ctx,project,rid):
    before = ctx.db.connection().execute("SELECT revision FROM recap_projects WHERE id=?",(rid,)).fetchone()[0]
    job = enqueue(ctx,project,rid,"assemble")
    assert job.input_revision == before
    events=[]
    def assemble(context):
        return RecapHandlerOutcome(publish=lambda tx: events.append(context.job.id))
    assert RecapWorker(ctx.db,handlers={"assemble":assemble}).run_once()
    assert events == [job.id]
    assert read_job(ctx,job).status == "completed"


@pytest.mark.parametrize("invalid", ["missing","dangling","stage"])
def test_resume_requires_committed_checkpoint_and_valid_stage(ctx,project,rid,local_import,monkeypatch,invalid):
    monkeypatch.setattr(recap_worker,"run_cancellable_subprocess",fake_media)
    assert RecapWorker(ctx.db,app=ctx).run_once()
    original=read_job(ctx,local_import)
    assert original.status=="completed"
    with ctx.db.transaction() as tx:
        job=enqueue_recap_stage(tx,project.id,rid,original.item_id,"understand","hash")
        checkpoint={"missing":None,"dangling":new_id(),"stage":original.checkpoint_artifact_id}[invalid]
        tx.conn.execute("UPDATE recap_jobs SET status='paused',stage=?,checkpoint_artifact_id=? WHERE id=?",
            ("bogus" if invalid=="stage" else job.stage,checkpoint,job.id))
    with pytest.raises(InvalidStateTransition):
        resume_recap_item(ctx,job.item_id,rid,project_id=project.id)
    assert read_job(ctx,job).status=="paused"
