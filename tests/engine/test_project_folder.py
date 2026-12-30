"""A project folder that went missing, was found again, or is moved by the app."""

import json
import shutil
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from frameflow.api.app import create_app
from frameflow.db.repositories.jobs import get_job, next_queued_job
from frameflow.db.repositories.projects import get_project
from frameflow.errors import DuplicateProjectRoot, ProjectBusy, ProjectRootInvalid
from frameflow.services.project_folder import (
    MARKER,
    move_project_folder,
    open_project_folder,
    unavailable_project_ids,
    write_marker,
)


def _client(app_context, settings):
    return TestClient(
        create_app(settings, context=app_context),
        headers={"Authorization": f"Bearer {settings.api_token}"},
        client=("127.0.0.1", 50000),
        raise_server_exceptions=True,
    )


def test_engine_starts_when_a_project_folder_was_moved(
    app_context, sidecar_settings, project, make_artifact, make_job, tmp_path, app_db
):
    art = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    running = make_job(kind="download", state="running")
    queued = make_job(kind="render", state="queued")
    shutil.move(project.root_path, tmp_path / "moved")
    settings = replace(sidecar_settings, run_job_worker=True)
    app_context.settings = settings
    with _client(app_context, settings) as client:
        listed = client.get("/projects").json()
        assert [(p["id"], p["available"]) for p in listed] == [(project.id, False)]
        # Project-scoped work is refused with a clear code; only delete and reopen remain.
        blocked = client.get(
            f"/projects/{project.id}/batches", headers={"X-FrameFlow-Project": project.id}
        )
        assert blocked.status_code == 409 and blocked.json()["code"] == "PROJECT_FOLDER_MISSING"
    conn = app_db.connection()
    # Nothing was marked stale or failed for good while the folder was away.
    assert (
        conn.execute("SELECT status FROM artifacts WHERE id=?", (art.id,)).fetchone()[0] == "ready"
    )
    assert get_job(conn, queued.id).state == "queued"
    assert get_job(conn, running.id).state == "queued"  # interrupted, requeued as usual


def test_jobs_of_a_missing_project_wait_in_the_queue(app_db, project, make_job, tmp_path):
    job = make_job(kind="render", state="queued")
    shutil.move(project.root_path, tmp_path / "away")
    conn = app_db.connection()
    offline = tuple(unavailable_project_ids(conn))
    assert offline == (project.id,)
    assert next_queued_job(conn, blocked_projects=offline) is None
    assert next_queued_job(conn).id == job.id


def test_open_by_marker_resumes_where_it_was(
    app_db, project, make_artifact, make_job, tmp_path, app_data_dir
):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    queued = make_job(kind="render", state="queued")
    write_marker(project)
    moved = tmp_path / "other disk" / "Dự án"
    moved.parent.mkdir()
    shutil.move(project.root_path, moved)
    opened = open_project_folder(app_db, root_path=moved, app_data_dir=app_data_dir)
    assert opened.id == project.id and opened.root_path == str(moved.resolve())
    conn = app_db.connection()
    assert get_job(conn, queued.id).state == "queued"
    assert conn.execute("SELECT status FROM artifacts").fetchone()[0] == "ready"
    assert not unavailable_project_ids(conn)


def test_open_without_marker_matches_the_projects_files(
    app_db, project, make_project, make_artifact, tmp_path, app_data_dir
):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    make_project()  # an unrelated, available project
    moved = tmp_path / "moved"
    shutil.move(project.root_path, moved)
    assert not (moved / MARKER).exists()
    assert open_project_folder(app_db, root_path=moved, app_data_dir=app_data_dir).id == project.id
    assert json.loads((moved / MARKER).read_text())["project_id"] == project.id


def test_open_refuses_unknown_folders_and_copies(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(app_db, root_path=stranger, app_data_dir=app_data_dir)
    with pytest.raises(ProjectRootInvalid):  # none of the project's files are there
        open_project_folder(
            app_db, root_path=stranger, app_data_dir=app_data_dir, project_id=project.id
        )
    copy = tmp_path / "copy"
    shutil.copytree(project.root_path, copy)
    with pytest.raises(DuplicateProjectRoot):  # the original is still in place
        open_project_folder(
            app_db, root_path=copy, app_data_dir=app_data_dir, project_id=project.id
        )
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_open_marks_files_that_did_not_come_along_stale(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    kept = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"a")
    lost = make_artifact(kind="proxy", rel_path="sources/b.mp4", content=b"b")
    moved = tmp_path / "moved"
    shutil.move(project.root_path, moved)
    (moved / lost.path).unlink()
    open_project_folder(app_db, root_path=moved, app_data_dir=app_data_dir, project_id=project.id)
    rows = dict(app_db.connection().execute("SELECT id, status FROM artifacts").fetchall())
    assert rows == {kept.id: "ready", lost.id: "stale"}


def test_move_project_api(api_client, project, make_artifact, tmp_path):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    dest = tmp_path / "new place"
    dest.mkdir()
    r = api_client.post(f"/projects/{project.id}/move", json={"destination": str(dest)})
    assert r.status_code == 200, r.text
    body = r.json()
    target = dest / "Dự án thử"
    assert body["root_path"] == str(target.resolve()) and body["available"] and not body["moving"]
    assert (target / "sources/a.mp4").read_bytes() == b"video"
    assert not (tmp_path / "Dự án thử").exists()


def test_move_across_disks_copies_then_removes(
    app_db, project, make_artifact, tmp_path, app_data_dir, monkeypatch
):
    import frameflow.services.project_folder as folder

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    dest = tmp_path / "disk2"
    dest.mkdir()
    monkeypatch.setattr(folder, "_same_device", lambda a, b: False)
    moved = move_project_folder(
        app_db, project_id=project.id, destination=dest, app_data_dir=app_data_dir
    )
    assert (folder.Path(moved.project.root_path) / "sources/a.mp4").read_bytes() == b"video"
    assert not (tmp_path / "Dự án thử").exists()
    assert not list(dest.glob(".*frameflow-moving*"))


def test_move_refuses_busy_projects_and_existing_targets(
    app_db, project, make_job, tmp_path, app_data_dir
):
    dest = tmp_path / "dest"
    (dest / "Dự án thử").mkdir(parents=True)
    with pytest.raises(ProjectRootInvalid):
        move_project_folder(
            app_db, project_id=project.id, destination=dest, app_data_dir=app_data_dir
        )
    make_job(kind="render", state="queued")
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ProjectBusy):
        move_project_folder(
            app_db, project_id=project.id, destination=other, app_data_dir=app_data_dir
        )
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_a_missing_project_can_still_be_deleted(api_client, project, make_artifact, tmp_path):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    shutil.move(project.root_path, tmp_path / "gone")
    r = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert r.status_code == 200, r.text
    assert api_client.get("/projects").json() == []
    assert (tmp_path / "gone" / "sources/a.mp4").exists()  # files elsewhere are not touched


def test_copied_marker_or_look_alike_files_are_not_taken_for_the_project(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    write_marker(project)
    shutil.move(project.root_path, tmp_path / "away")
    fake = tmp_path / "fake"
    (fake / "sources").mkdir(parents=True)
    shutil.copy(tmp_path / "away" / MARKER, fake / MARKER)
    with pytest.raises(ProjectRootInvalid):  # marker only, none of the files
        open_project_folder(app_db, root_path=fake, app_data_dir=app_data_dir)
    (fake / "sources/a.mp4").write_bytes(b"VIDEO")  # same size, other bytes
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(app_db, root_path=fake, app_data_dir=app_data_dir)
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(
            app_db, root_path=fake, app_data_dir=app_data_dir, project_id=project.id
        )
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_a_project_without_files_needs_a_project_shaped_folder(
    app_db, project, tmp_path, app_data_dir
):
    shutil.move(project.root_path, tmp_path / "away")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(
            app_db, root_path=empty, app_data_dir=app_data_dir, project_id=project.id
        )
    for name in ("sources", "work", "outputs"):
        (empty / name).mkdir()
    assert open_project_folder(
        app_db, root_path=empty, app_data_dir=app_data_dir, project_id=project.id
    ).root_path == str(empty.resolve())


def test_interrupted_job_of_a_missing_project_is_requeued_even_on_its_last_attempt(
    app_db, project, make_job, tmp_path
):
    from frameflow.jobs.recovery import recover_on_startup

    job = make_job(kind="render", state="running", max_attempts=1)
    shutil.move(project.root_path, tmp_path / "away")
    recover_on_startup(app_db, offline_projects=frozenset({project.id}))
    assert get_job(app_db.connection(), job.id).state == "queued"


def test_last_attempt_still_fails_when_the_folder_is_present(app_db, project, make_job):
    from frameflow.jobs.recovery import recover_on_startup

    job = make_job(kind="render", state="running", max_attempts=1)
    recover_on_startup(app_db)
    assert get_job(app_db.connection(), job.id).state == "failed"


def test_move_reports_an_old_folder_it_could_not_remove(
    api_client, project, make_artifact, tmp_path, monkeypatch
):
    import frameflow.services.project_folder as folder

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    dest = tmp_path / "disk2"
    dest.mkdir()
    monkeypatch.setattr(folder, "_same_device", lambda a, b: False)
    real_rmtree = folder.shutil.rmtree

    def rmtree(path, ignore_errors=False, **kw):
        if folder.Path(path) == folder.Path(project.root_path).resolve():
            return None  # e.g. a file locked by another app
        return real_rmtree(path, ignore_errors=ignore_errors, **kw)

    monkeypatch.setattr(folder.shutil, "rmtree", rmtree)
    r = api_client.post(f"/projects/{project.id}/move", json={"destination": str(dest)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["old_folder_left"] == str(folder.Path(project.root_path).resolve())
    assert body["root_path"] == str((dest / "Dự án thử").resolve())


def test_expired_ai_run_of_a_missing_project_is_left_as_it_was(
    app_context, project, make_source_video, tmp_path
):
    from frameflow.ai import runs
    from frameflow.ai.connections import create_connection
    from frameflow.api.schemas.ai_connections import AIConnectionCreate

    source = make_source_video()
    view = create_connection(app_context, AIConnectionCreate(label="T", model="m"))
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
            "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,"
            "lease_until,created_at,updated_at) "
            "VALUES('r1',?,?,?,1,'{}',1,'running','request_inflight',1,1,'ai_auto',0,?,?)",
            (project.id, source.id, view.id, tx.now_iso, tx.now_iso),
        )
    shutil.move(project.root_path, tmp_path / "away")
    assert runs.claim(app_context.db) is None
    row = app_context.db.connection().execute("SELECT state, step FROM ai_runs").fetchone()
    assert tuple(row) == ("running", "request_inflight")


def test_move_refuses_a_folder_holding_another_project(
    app_db, project, make_project, tmp_path, app_data_dir
):
    from frameflow.db.repositories.projects import update_project_root

    inner = make_project()
    nested = tmp_path / "Dự án thử" / "inner"
    shutil.move(inner.root_path, nested)
    with app_db.transaction() as tx:
        update_project_root(tx, inner.id, str(nested))
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ProjectRootInvalid):
        move_project_folder(
            app_db, project_id=project.id, destination=dest, app_data_dir=app_data_dir
        )


def test_a_large_look_alike_file_is_still_hash_checked(
    app_db, project, make_artifact, tmp_path, app_data_dir, monkeypatch
):
    import frameflow.services.project_folder as folder

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    monkeypatch.setattr(folder, "HASH_BUDGET_BYTES", 1)  # every file is "too large" for the budget
    write_marker(project)
    shutil.move(project.root_path, tmp_path / "away")
    fake = tmp_path / "fake"
    (fake / "sources").mkdir(parents=True)
    shutil.copy(tmp_path / "away" / MARKER, fake / MARKER)
    (fake / "sources/a.mp4").write_bytes(b"VIDEO")
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(app_db, root_path=fake, app_data_dir=app_data_dir)
    assert (
        open_project_folder(app_db, root_path=tmp_path / "away", app_data_dir=app_data_dir).id
        == project.id
    )


def test_stale_records_still_need_matching_files(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    art = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE artifacts SET status='stale' WHERE id=?", (art.id,))
    shutil.move(project.root_path, tmp_path / "away")
    shaped = tmp_path / "shaped"
    for name in ("sources", "work", "outputs"):
        (shaped / name).mkdir(parents=True)
    with pytest.raises(ProjectRootInvalid):
        open_project_folder(
            app_db, root_path=shaped, app_data_dir=app_data_dir, project_id=project.id
        )


def test_delete_is_refused_while_the_project_is_moving(api_client, project):
    import frameflow.services.project_folder as folder

    folder._moving.add(project.id)
    try:
        r = api_client.delete(f"/projects/{project.id}?delete_files=true")
        assert r.status_code == 409 and r.json()["code"] == "PROJECT_BUSY"
    finally:
        folder._moving.discard(project.id)


def test_a_missing_project_with_queued_work_can_be_deleted(api_client, project, make_job, tmp_path):
    make_job(kind="render", state="queued")
    shutil.move(project.root_path, tmp_path / "gone")
    r = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert r.status_code == 200, r.text
    assert api_client.get("/projects").json() == []


def test_a_missing_project_with_a_running_job_still_waits(api_client, project, make_job, tmp_path):
    make_job(kind="render", state="running")
    shutil.move(project.root_path, tmp_path / "gone")
    r = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert r.status_code == 409 and r.json()["code"] == "PROJECT_BUSY"


def _pending_deletion(app_db, root, rel):
    path = root / rel
    stat = path.lstat()
    entry = {"path": rel, "identity": [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]}
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO pending_file_deletions VALUES(?,?,?,?)",
            ("c1", str(root.resolve()), json.dumps([entry]), tx.now_iso),
        )


def test_cross_disk_move_finishes_pending_deletions_first(
    app_db, project, tmp_path, app_data_dir, monkeypatch
):
    import frameflow.services.project_folder as folder

    root = folder.Path(project.root_path)
    (root / "work").mkdir()
    (root / "work/old.wav").write_bytes(b"x")
    _pending_deletion(app_db, root, "work/old.wav")
    monkeypatch.setattr(folder, "_same_device", lambda a, b: False)
    dest = tmp_path / "disk2"
    dest.mkdir()
    moved = move_project_folder(
        app_db, project_id=project.id, destination=dest, app_data_dir=app_data_dir
    )
    assert not (folder.Path(moved.project.root_path) / "work/old.wav").exists()
    assert (
        app_db.connection().execute("SELECT COUNT(*) FROM pending_file_deletions").fetchone()[0]
        == 0
    )


def test_cross_disk_move_waits_for_a_stuck_pending_deletion(
    app_db, project, tmp_path, app_data_dir, monkeypatch
):
    import frameflow.services.project_folder as folder
    from frameflow.services import deletion

    root = folder.Path(project.root_path)
    (root / "work").mkdir()
    (root / "work/old.wav").write_bytes(b"x")
    _pending_deletion(app_db, root, "work/old.wav")
    monkeypatch.setattr(folder, "_same_device", lambda a, b: False)
    monkeypatch.setattr(deletion, "_cleanup_pending", lambda db, cid: (0, True))
    dest = tmp_path / "disk2"
    dest.mkdir()
    with pytest.raises(ProjectBusy):
        move_project_folder(
            app_db, project_id=project.id, destination=dest, app_data_dir=app_data_dir
        )
    assert get_project(app_db.connection(), project.id).root_path == project.root_path
    assert (root / "work/old.wav").exists()


@pytest.mark.parametrize("folder_present", [True, False])
def test_a_running_ai_run_blocks_project_deletion(
    api_client, app_context, project, make_source_video, tmp_path, folder_present
):
    from frameflow.ai.connections import create_connection
    from frameflow.api.schemas.ai_connections import AIConnectionCreate

    source = make_source_video()
    view = create_connection(app_context, AIConnectionCreate(label="T", model="m"))
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
            "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,"
            "created_at,updated_at) VALUES('r1',?,?,?,1,'{}',1,'running','request',1,1,'ai_auto',?,?)",
            (project.id, source.id, view.id, tx.now_iso, tx.now_iso),
        )
    if not folder_present:
        shutil.move(project.root_path, tmp_path / "gone")
    r = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert r.status_code == 409 and r.json()["code"] == "PROJECT_BUSY"
    conn = app_context.db.connection()
    assert conn.execute("SELECT COUNT(*) FROM ai_runs").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
