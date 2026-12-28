from pathlib import Path

import pytest
from frameflow.db.repositories.recap import create_recap_project, insert_recap_artifact
from frameflow.domain.recap import RecapArtifact, RecapProject
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import PathOutsideProject, ProjectBusy
from frameflow.jobs.cleanup import cleanup_recap_scratch
from frameflow.jobs.lock import WorkerLock
from frameflow.services.deletion import delete_recap_project


def _recap(app_db, project):
    rid = new_id()
    now = format_utc(app_db.clock.now())
    path = f"recap/{rid}/clip.mp4"
    project_root = Path(project.root_path) / path
    project_root.parent.mkdir(parents=True)
    project_root.write_bytes(b"clip")
    with app_db.transaction() as tx:
        create_recap_project(tx, RecapProject(id=rid, project_id=project.id, name="R", created_at=now, updated_at=now))
        insert_recap_artifact(tx, RecapArtifact(id=new_id(), project_id=project.id, recap_project_id=rid, kind="clip", rel_path=path, sha256="0" * 64, size_bytes=4))
    return rid, project_root

def test_recap_delete_uses_manifest_and_removes_file(app_db, project):
    rid, path = _recap(app_db, project)
    result = delete_recap_project(app_db, project.id, rid)
    assert result.deleted and result.deleted_files == 1 and not path.exists()
    assert not app_db.connection().execute("SELECT 1 FROM recap_projects WHERE id=?", (rid,)).fetchone()

def test_recap_delete_blocks_running_job(app_db, project):
    rid, path = _recap(app_db, project)
    with app_db.transaction() as tx:
        tx.conn.execute("INSERT INTO recap_jobs(id,project_id,recap_project_id,stage,input_revision,status,created_at) VALUES(?,?,?,?,?,?,?)", (new_id(), project.id, rid, "understand", 1, "running", tx.now_iso))
    with pytest.raises(ProjectBusy):
        delete_recap_project(app_db, project.id, rid)
    assert path.exists()


def test_project_delete_cascades_recap_manifest(api_client, project, project_headers, app_context):
    from dataclasses import replace
    app_context.settings = replace(app_context.settings, ai_recap_studio=True)
    response = api_client.post(f"/projects/{project.id}/recap", headers=project_headers, json={"name": "R"})
    assert response.status_code == 201, response.text
    rid = response.json()["id"]
    path = Path(project.root_path) / f"recap/{rid}/unregistered.tmp"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"keep")
    result = api_client.delete(f"/projects/{project.id}?delete_files=true", headers=project_headers)
    assert result.status_code == 200, result.text
    assert not app_context.db.connection().execute("SELECT 1 FROM recap_projects WHERE id=?", (rid,)).fetchone()
    assert path.exists()

def test_disabled_recap_mutation_has_stable_error(api_client, project, project_headers, app_context):
    response = api_client.post(f"/projects/{project.id}/recap", headers=project_headers, json={"name": "R"})
    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_STATE_TRANSITION"


def test_cancelled_recap_waits_for_running_attempt(app_db, project):
    rid, path = _recap(app_db, project)
    job_id = new_id()
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO recap_jobs(id,project_id,recap_project_id,stage,input_revision,status,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (job_id, project.id, rid, "assemble", 1, "cancelled", tx.now_iso),
        )
        tx.conn.execute(
            "INSERT INTO recap_job_attempts(id,job_id,attempt_number,status,started_at) VALUES(?,?,?,?,?)",
            (new_id(), job_id, 1, "running", tx.now_iso),
        )
    with pytest.raises(ProjectBusy):
        delete_recap_project(app_db, project.id, rid)
    assert path.read_bytes() == b"clip"
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE recap_job_attempts SET status='cancelled', finished_at=? WHERE job_id=?",
            (tx.now_iso, job_id),
        )
    assert delete_recap_project(app_db, project.id, rid).deleted_files == 1


def test_manifest_never_deletes_files_from_a_replacement_directory(app_db, project):
    rid, path = _recap(app_db, project)
    path.unlink()
    path.mkdir()
    user_file = path / "keep.txt"
    user_file.write_text("keep")
    with pytest.raises(PathOutsideProject):
        delete_recap_project(app_db, project.id, rid)
    assert user_file.read_text() == "keep"


def test_orphan_recap_scratch_cleanup_uses_worker_lease(tmp_path):
    recap_root = tmp_path / "recap"
    orphan = recap_root / "tmp" / "recap-abcdefgh"
    orphan.mkdir(parents=True)
    (orphan / "render.partial.mp4").write_bytes(b"partial")
    protected = recap_root / "tmp" / "keep"
    protected.mkdir()
    lease = WorkerLock(recap_root)
    lease.acquire()
    try:
        cleanup_recap_scratch(tmp_path)
        assert orphan.is_dir()
    finally:
        lease.release()
    cleanup_recap_scratch(tmp_path)
    assert not orphan.exists()
    assert protected.is_dir()
