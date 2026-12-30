from types import SimpleNamespace

import pytest
from frameflow.db.connection import Database
from frameflow.services import deletion


def test_missing_project_folder_does_not_claim_files_were_deleted(
    api_client,
    project,
    project_root,
    app_db,
):
    # A project whose folder is gone can still be removed, but only its records go.
    project_root.rmdir()
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 200, result.text
    assert result.json() == {"deleted": True, "deleted_files": 0, "cleanup_pending": False}
    assert not (
        app_db.connection().execute("SELECT 1 FROM projects WHERE id=?", (project.id,)).fetchone()
    )


def test_missing_folder_still_refuses_batch_and_video_deletes(
    api_client, project, project_root, make_batch, project_headers
):
    batch = make_batch()
    project_root.rmdir()
    result = api_client.delete(f"/batches/{batch.id}?delete_files=true", headers=project_headers)
    assert result.status_code == 409 and result.json()["code"] == "PROJECT_FOLDER_MISSING"


def test_project_delete_requires_confirmation_and_preserves_unrelated_files(
    api_client,
    project,
    project_root,
    make_batch,
    make_source_video,
    make_artifact,
    app_db,
):
    batch = make_batch()
    source = make_source_video(batch_id=batch.id)
    audio = make_artifact(
        kind="voice",
        rel_path=f"work/{source.id}/voice.wav",
        content=b"audio",
        source_video_id=source.id,
    )
    unrelated = project_root / "my-notes.txt"
    unrelated.write_text("keep")
    assert api_client.delete(f"/projects/{project.id}").status_code == 422
    assert (project_root / audio.path).exists()
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 200, result.text
    assert result.json()["deleted"]
    assert not (project_root / audio.path).exists()
    assert unrelated.read_text() == "keep"
    assert (
        not app_db.connection()
        .execute("SELECT 1 FROM projects WHERE id=?", (project.id,))
        .fetchone()
    )
    assert not list(app_db.connection().execute("PRAGMA foreign_key_check"))


def test_batch_delete_removes_scratch_and_keeps_sibling_shared_audio(
    api_client,
    project,
    project_root,
    project_headers,
    make_batch,
    make_source_video,
    make_artifact,
    make_job,
    app_db,
):
    batch = make_batch()
    sibling = make_batch()
    source = make_source_video(batch_id=batch.id)
    other = make_source_video(batch_id=sibling.id)
    job = make_job(source_video_id=source.id, state="completed")
    shared = make_artifact(
        kind="voice",
        rel_path=f"work/{job.id}/shared.wav",
        content=b"shared",
        source_video_id=source.id,
    )
    scratch = project_root / f"work/{job.id}/scratch.txt"
    scratch.write_text("temporary")
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO source_voice_tracks(source_video_id, artifact_id, stale, updated_at) "
            "VALUES(?,?,?,?)",
            (other.id, shared.id, 0, tx.now_iso),
        )
    result = api_client.delete(f"/batches/{batch.id}?delete_files=true", headers=project_headers)
    assert result.status_code == 200, result.text
    assert not scratch.exists()
    assert (project_root / shared.path).read_bytes() == b"shared"
    conn = app_db.connection()
    assert conn.execute("SELECT 1 FROM batches WHERE id=?", (sibling.id,)).fetchone()
    assert (
        conn.execute("SELECT source_video_id FROM artifacts WHERE id=?", (shared.id,)).fetchone()[0]
        is None
    )
    assert not list(conn.execute("PRAGMA foreign_key_check"))


def test_delete_blocks_running_jobs_without_changing_files(
    api_client,
    project,
    make_job,
    project_root,
    app_db,
):
    job = make_job(state="running")
    file = project_root / f"work/{job.id}/pending.wav"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"pending")
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 409
    assert result.json()["code"] == "PROJECT_BUSY"
    assert file.read_bytes() == b"pending"
    assert app_db.connection().execute("SELECT 1 FROM jobs WHERE id=?", (job.id,)).fetchone()


def test_batch_delete_is_project_scoped(api_client, make_batch, make_project):
    batch = make_batch()
    other = make_project()
    result = api_client.delete(
        f"/batches/{batch.id}?delete_files=true", headers={"X-FrameFlow-Project": other.id}
    )
    assert result.status_code == 404


@pytest.mark.parametrize("owned_directory", ["assets", ".frameflow/ai"])
def test_delete_refuses_symlinked_parent_and_rolls_back(
    owned_directory,
    api_client,
    project,
    project_root,
    make_source_video,
    make_artifact,
    tmp_path,
    app_db,
):
    source = make_source_video()
    audio = make_artifact(
        kind="voice",
        rel_path=f"{owned_directory}/voice.wav",
        content=b"audio",
        source_video_id=source.id,
    )
    external = tmp_path / "outside"
    external.mkdir()
    (external / "voice.wav").write_bytes(b"keep")
    (project_root / audio.path).unlink()
    (project_root / owned_directory).rmdir()
    (project_root / owned_directory).symlink_to(external, target_is_directory=True)
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 403, result.text
    assert (external / "voice.wav").read_bytes() == b"keep"
    assert (
        app_db.connection()
        .execute("SELECT 1 FROM source_videos WHERE id=?", (source.id,))
        .fetchone()
    )


@pytest.mark.parametrize("rel_path", [".frameflow/private.json", ".frameflow/ai-backup/file.json"])
def test_delete_still_refuses_unowned_hidden_paths(
    rel_path, api_client, project, project_root, make_artifact, app_db
):
    artifact = make_artifact(kind="extraction", rel_path=rel_path, content=b"keep")
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 403, result.text
    assert (project_root / artifact.path).read_bytes() == b"keep"
    assert app_db.connection().execute(
        "SELECT 1 FROM artifacts WHERE id=?", (artifact.id,)
    ).fetchone()


def test_database_failure_keeps_all_files_and_rolls_back_cleanup_journal(
    api_client,
    project,
    project_root,
    make_artifact,
    app_db,
):
    a = make_artifact(kind="voice", rel_path="assets/a.wav", content=b"a")
    b = make_artifact(kind="voice", rel_path="assets/b.wav", content=b"b")
    app_db.connection().execute(
        "CREATE TRIGGER refuse_delete BEFORE DELETE ON projects "
        "BEGIN SELECT RAISE(ABORT, 'blocked'); END"
    )
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 500
    assert (project_root / a.path).read_bytes() == b"a"
    assert (project_root / b.path).read_bytes() == b"b"
    assert (
        app_db.connection()
        .execute("SELECT count(*) FROM artifacts WHERE project_id=?", (project.id,))
        .fetchone()[0]
        == 2
    )
    assert not app_db.connection().execute("SELECT 1 FROM pending_file_deletions").fetchone()


def test_interrupted_cleanup_resumes_after_reopening_database(
    project,
    project_root,
    make_artifact,
    app_db,
    monkeypatch,
):
    audio = make_artifact(kind="voice", rel_path="assets/voice.wav", content=b"audio")

    def interrupt(*args):
        raise SystemExit("process stopped after commit")

    with monkeypatch.context() as patch:
        patch.setattr(deletion, "_cleanup_pending", interrupt)
        with pytest.raises(SystemExit):
            deletion.delete_workspace(app_db, project.id)
    assert (
        not app_db.connection()
        .execute("SELECT 1 FROM projects WHERE id=?", (project.id,))
        .fetchone()
    )
    assert (project_root / audio.path).exists()
    reopened = Database(app_db.path)
    try:
        deletion.resume_file_deletions(reopened)
        assert not (project_root / audio.path).exists()
        assert not reopened.connection().execute("SELECT 1 FROM pending_file_deletions").fetchone()
    finally:
        reopened.close()


def test_cleanup_keeps_replacement_files_after_an_interruption(
    project,
    project_root,
    make_artifact,
    app_db,
    monkeypatch,
):
    audio = make_artifact(kind="voice", rel_path="assets/voice.wav", content=b"audio")
    with monkeypatch.context() as patch:
        patch.setattr(deletion, "_cleanup_pending", lambda *args: (0, True))
        assert deletion.delete_workspace(app_db, project.id).cleanup_pending
    (project_root / audio.path).write_bytes(b"new user content")
    deletion.resume_file_deletions(app_db)
    assert (project_root / audio.path).read_bytes() == b"new user content"


def test_cancelled_job_still_owned_by_worker_blocks_delete(
    api_client,
    project,
    make_job,
    app_context,
    monkeypatch,
):
    job = make_job(state="cancelled")
    monkeypatch.setattr(app_context, "worker", SimpleNamespace(current_job_id=job.id))
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 409, result.text


def test_read_only_sidecar_cannot_delete_while_another_worker_owns_queue(
    api_client,
    project,
    app_context,
    monkeypatch,
):
    # The fixture's existing WorkerLock is still held by its queue owner.
    monkeypatch.setattr(app_context, "worker_lock", None)
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 409, result.text


def test_project_delete_removes_ai_run_evidence(
    api_client,
    project,
    project_root,
    make_batch,
    make_source_video,
    make_artifact,
    app_db,
):
    source = make_source_video(batch_id=make_batch().id)
    evidence = make_artifact(
        kind="thumbnail",
        rel_path="ai/run-1/evidence/frame.jpg",
        content=b"jpeg",
        source_video_id=source.id,
    )
    result = api_client.delete(f"/projects/{project.id}?delete_files=true")
    assert result.status_code == 200, result.text
    assert not (project_root / evidence.path).exists()
    assert (
        not app_db.connection()
        .execute("SELECT 1 FROM projects WHERE id=?", (project.id,))
        .fetchone()
    )


@pytest.mark.parametrize("workspace_kind", ["project", "batch"])
def test_delete_removes_hidden_frameflow_ai_evidence(
    workspace_kind,
    api_client,
    project,
    project_root,
    project_headers,
    make_batch,
    make_source_video,
    make_artifact,
    app_db,
):
    batch = make_batch()
    source = make_source_video(batch_id=batch.id)
    evidence = make_artifact(
        kind="extraction",
        rel_path=f".frameflow/ai/{source.id}/extraction.json",
        content=b"{}",
        source_video_id=source.id,
    )
    unrelated = project_root / ".frameflow/notes.txt"
    unrelated.write_text("keep")
    route = f"/projects/{project.id}" if workspace_kind == "project" else f"/batches/{batch.id}"
    result = api_client.delete(f"{route}?delete_files=true", headers=project_headers)
    assert result.status_code == 200, result.text
    assert not result.json()["cleanup_pending"]
    assert not (project_root / evidence.path).exists()
    assert unrelated.read_text() == "keep"
    assert not app_db.connection().execute(
        "SELECT 1 FROM batches WHERE id=?", (batch.id,)
    ).fetchone()
    assert not list(app_db.connection().execute("PRAGMA foreign_key_check"))
