from pathlib import Path

import pytest
from frameflow.db.repositories.recap import create_recap_project, insert_recap_artifact
from frameflow.domain.recap import RecapArtifact, RecapProject
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import ProjectBusy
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
