import sqlite3
from pathlib import Path

import pytest
from frameflow.db.reconcile import reconcile_project_artifacts
from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.batches import update_batch
from frameflow.db.repositories.projects import insert_project
from frameflow.domain.project import Project
from frameflow.domain.types import new_id
from frameflow.errors import DuplicateProjectRoot, DuplicateSource


def test_project_and_source_duplicate_scope(app_db, project, make_project, make_source_video):
    with pytest.raises(DuplicateProjectRoot), app_db.transaction() as tx:
        insert_project(
            tx,
            Project(
                id=new_id(),
                name="duplicate",
                root_path=project.root_path,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
    source = make_source_video(platform="bilibili", platform_source_id="BV1xx")
    with pytest.raises(DuplicateSource) as error:
        make_source_video(platform="bilibili", platform_source_id="BV1xx")
    assert error.value.details == {"existing_source_id": source.id}
    other = make_project()
    make_source_video(project_id=other.id, platform="bilibili", platform_source_id="BV1xx")
    make_source_video(source_hash="a" * 64)
    with pytest.raises(DuplicateSource):
        make_source_video(source_hash="a" * 64)


def test_batch_update_one_revision(app_db, make_batch):
    batch = make_batch()
    with app_db.transaction() as tx:
        changed = update_batch(tx, batch.id, status="running", completed_count=1, failed_count=2)
    assert changed.revision == batch.revision + 1


def test_reconcile_missing_changed_and_symlink_without_reading(
    app_db, project, make_artifact, tmp_path
):
    good = make_artifact(kind="thumbnail", rel_path="a.jpg", content=b"ok")
    gone = make_artifact(kind="proxy", rel_path="gone.mp4", content=b"gone")
    (Path(project.root_path) / gone.path).unlink()
    modified = make_artifact(kind="watermark", rel_path="m.png", content=b"aa")
    (Path(project.root_path) / modified.path).write_bytes(b"bb")
    escaped = make_artifact(kind="source", rel_path="escape.mp4", content=b"in")
    outside = tmp_path / "out.mp4"
    outside.write_bytes(b"outside")
    p = Path(project.root_path) / escaped.path
    p.unlink()
    p.symlink_to(outside)
    report = reconcile_project_artifacts(app_db, project, verify_hashes=True)
    assert report.stale_ids == [gone.id, modified.id, escaped.id]
    assert get_artifact(app_db.connection(), good.id).status == "ready"
    assert get_artifact(app_db.connection(), gone.id).status == "stale"


def test_database_constraints_reject_bad_json_enums_and_foreign_keys(
    app_db, project, make_source_video, make_job
):
    source = make_source_video()
    job = make_job()
    for statement, args in [
        ("UPDATE source_videos SET platform='bad' WHERE id=?", (source.id,)),
        ("UPDATE source_videos SET localization_settings_json='bad' WHERE id=?", (source.id,)),
        ("UPDATE source_videos SET updated_at='yesterday' WHERE id=?", (source.id,)),
        ("UPDATE jobs SET source_video_id=NULL WHERE id=?", (job.id,)),
        ("UPDATE source_videos SET project_id=? WHERE id=?", (new_id(), source.id)),
    ]:
        with pytest.raises(sqlite3.IntegrityError), app_db.transaction() as tx:
            tx.conn.execute(statement, args)
