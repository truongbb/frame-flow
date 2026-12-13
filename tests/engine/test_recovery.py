import subprocess
import sys
import pytest
from frameflow.db.repositories.jobs import get_job, list_job_attempts
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.jobs.service import create_job, enqueue_job, start_attempt
from frameflow.jobs.recovery import recover_on_startup
from frameflow.jobs.lock import WorkerLock


@pytest.mark.parametrize("kind", ["download", "proxy", "separate", "extract", "translate", "tts", "render", "preview_render"])
def test_requeues_interrupted(app_db, project, make_source_video, kind):
    src = make_source_video()
    with app_db.transaction() as tx:
        j = enqueue_job(tx, create_job(tx, kind=JobKind(kind), project_id=project.id, source_video_id=src.id, input_snapshot_hash=sha256_json({})).id)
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
        code = "from pathlib import Path; from frameflow.jobs.lock import WorkerLock; WorkerLock(Path(" + repr(str(app_data_dir)) + ")).acquire()"
        child = subprocess.run([sys.executable, "-c", code], capture_output=True)
        assert child.returncode != 0
    finally:
        lock.release()
    child = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert child.returncode == 0
