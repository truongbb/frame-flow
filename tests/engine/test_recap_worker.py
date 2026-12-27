from __future__ import annotations
import threading
import pytest
from frameflow.db.repositories.recap import create_recap_project, insert_recap_item, insert_recap_job
from frameflow.domain.recap import RecapItem, RecapJob, RecapProject
from frameflow.domain.types import new_id
from frameflow.errors import InvalidStateTransition
from frameflow.jobs.recap_handlers import RecapHandlerOutcome, UnknownProviderOutcome
from frameflow.jobs.recap_worker import RecapWorker
from frameflow.services.recap.jobs import cancel_recap_job, enqueue_recap_stage, retry_recap_job

def _fixture(app_db, project):
    rid, iid = new_id(), new_id()
    with app_db.transaction() as tx:
        create_recap_project(tx, RecapProject(id=rid, project_id=project.id, name="Recap", created_at=tx.now_iso, updated_at=tx.now_iso))
        insert_recap_item(tx, project.id, RecapItem(id=iid, recap_project_id=rid, ordinal=0, source_kind="local"))
    return rid, iid

def _job(app_db, project, rid, iid, stage="import", revision=1):
    with app_db.transaction() as tx:
        return insert_recap_job(tx, RecapJob(id=new_id(), project_id=project.id, recap_project_id=rid, item_id=iid, stage=stage, input_revision=revision, input_hash="h", created_at=tx.now_iso))

def _status(db, jid): return db.connection().execute("SELECT status FROM recap_jobs WHERE id=?", (jid,)).fetchone()[0]

def test_worker_publishes_import_and_updates_item(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid); calls = []
    def handler(ctx): return RecapHandlerOutcome(publish=lambda tx: (calls.append("published"), tx.conn.execute("UPDATE recap_items SET error_message='imported' WHERE id=?", (iid,))))
    assert RecapWorker(app_db, handlers={"import": handler}).run_once(); assert calls == ["published"]
    assert _status(app_db, job.id) == "completed" and app_db.connection().execute("SELECT error_message FROM recap_items WHERE id=?", (iid,)).fetchone()[0] == "imported"

def test_worker_records_new_attempt_on_retry(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid)
    worker = RecapWorker(app_db, handlers={"import": lambda ctx: RecapHandlerOutcome(state="failed", error_code="nope")}); worker.run_once()
    with app_db.transaction() as tx: tx.conn.execute("UPDATE recap_jobs SET status='queued' WHERE id=?", (job.id,))
    worker.run_once(); rows = app_db.connection().execute("SELECT attempt_number FROM recap_job_attempts WHERE job_id=? ORDER BY attempt_number", (job.id,)).fetchall()
    assert [r[0] for r in rows] == [1, 2]

def test_resume_reuses_committed_checkpoint(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid)
    checkpoint = new_id()
    with app_db.transaction() as tx: tx.conn.execute("UPDATE recap_jobs SET status='failed',checkpoint_artifact_id=? WHERE id=?", (checkpoint, job.id))
    class Ctx: pass
    ctx = Ctx(); ctx.db = app_db; ctx.recap_worker = None; ctx.settings = type("S", (), {"ai_recap_studio": True})()
    retry_recap_job(ctx, rid, job.id)
    row = app_db.connection().execute("SELECT checkpoint_artifact_id,status FROM recap_jobs WHERE id=?", (job.id,)).fetchone()
    assert tuple(row) == (checkpoint, "queued")

def test_cancel_during_handler_wins_and_registers_nothing(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid); entered = threading.Event()
    def handler(ctx): entered.set(); ctx.cancel.wait(2); ctx.cancel.raise_if_cancelled()
    worker = RecapWorker(app_db, handlers={"import": handler}); thread = threading.Thread(target=worker.run_once); thread.start(); assert entered.wait(2)
    class Ctx: pass
    ctx = Ctx(); ctx.db = app_db; ctx.recap_worker = worker; cancel_recap_job(ctx, rid, job.id); thread.join(2)
    assert _status(app_db, job.id) == "cancelled" and app_db.connection().execute("SELECT COUNT(*) FROM recap_artifacts WHERE recap_project_id=?", (rid,)).fetchone()[0] == 0

def test_stale_item_revision_cannot_publish(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid, revision=1)
    with app_db.transaction() as tx: tx.conn.execute("UPDATE recap_items SET revision=revision+1 WHERE id=?", (iid,))
    called = []; RecapWorker(app_db, handlers={"import": lambda ctx: RecapHandlerOutcome(publish=lambda tx: called.append(1))}).run_once()
    assert called == [] and _status(app_db, job.id) == "failed"

def test_stale_project_revision_cannot_publish(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, None, revision=2)
    with app_db.transaction() as tx: tx.conn.execute("UPDATE recap_projects SET revision=revision+1 WHERE id=?", (rid,))
    called = []; RecapWorker(app_db, handlers={"import": lambda ctx: RecapHandlerOutcome(publish=lambda tx: called.append(1))}).run_once()
    assert called == [] and _status(app_db, job.id) == "failed"

def test_unknown_provider_result_needs_review_without_retry(app_db, project):
    rid, iid = _fixture(app_db, project); job = _job(app_db, project, rid, iid)
    def handler(ctx): raise UnknownProviderOutcome("lost response")
    RecapWorker(app_db, handlers={"import": handler}).run_once()
    assert _status(app_db, job.id) == "needs_review" and app_db.connection().execute("SELECT COUNT(*) FROM recap_job_attempts WHERE job_id=?", (job.id,)).fetchone()[0] == 1

def test_disabled_enqueue_rejected(app_db, project):
    rid, iid = _fixture(app_db, project)
    with app_db.transaction() as tx:
        with pytest.raises(InvalidStateTransition): enqueue_recap_stage(tx, project.id, rid, iid, "import", "h", enabled=False)

def test_local_import_does_not_hold_database_writer(app_db, project):
    rid, iid = _fixture(app_db, project); _job(app_db, project, rid, iid); entered = threading.Event(); release = threading.Event()
    def handler(ctx): entered.set(); release.wait(2); return RecapHandlerOutcome()
    worker = RecapWorker(app_db, handlers={"import": handler}); thread = threading.Thread(target=worker.run_once); thread.start(); assert entered.wait(2)
    with app_db.transaction() as tx: tx.conn.execute("UPDATE recap_items SET error_message='concurrent' WHERE id=?", (iid,))
    release.set(); thread.join(2); assert app_db.connection().execute("SELECT error_message FROM recap_items WHERE id=?", (iid,)).fetchone()[0] == "concurrent"

def test_runtime_start_stop_joins_worker(app_context):
    from frameflow.jobs.recap_runtime import start_recap_worker_hook, stop_recap_worker_hook
    start_recap_worker_hook(app_context); thread = app_context.recap_worker_thread; stop_recap_worker_hook(app_context)
    assert thread is not None and not thread.is_alive()
