import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.projects import get_project
from frameflow.domain.artifact import Artifact
from frameflow.domain.types import new_id
from frameflow.errors import (
    DependenciesStale,
    DuplicateProjectRoot,
    ProjectBusy,
    ProjectRootInvalid,
)
from frameflow.services.relocate import relocate_project


def move(project, tmp_path):
    new_root = tmp_path / "Dự án đã chuyển"
    shutil.move(project.root_path, new_root)
    return new_root


def test_relocate_updates_only_root_after_hash_check(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    art = make_artifact(kind="source", rel_path="sources/generation/original.mp4", content=b"video")
    root = move(project, tmp_path)
    report = relocate_project(
        app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir
    )
    assert (
        report.updated and report.checked == 1 and report.missing_ids == report.mismatched_ids == []
    )
    current = get_project(app_db.connection(), project.id)
    assert current.root_path == str(root.resolve())
    assert (root / art.path).read_bytes() == b"video"


def test_missing_file_keeps_old_root(app_db, project, make_artifact, tmp_path, app_data_dir):
    art = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"a")
    root = move(project, tmp_path)
    (root / art.path).unlink()
    report = relocate_project(
        app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir
    )
    assert not report.updated and report.missing_ids == [art.id]
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_hash_mismatch_keeps_old_root_unless_explicitly_disabled(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    art = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"ab")
    root = move(project, tmp_path)
    (root / art.path).write_bytes(b"cd")
    report = relocate_project(
        app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir
    )
    assert report.mismatched_ids == [art.id] and not report.updated
    assert relocate_project(
        app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir, verify_hashes=False
    ).updated


@pytest.mark.parametrize("state", ["queued", "running"])
def test_busy_project_refused(app_db, project, make_job, tmp_path, app_data_dir, state):
    make_job(project_id=project.id, kind="render", state=state)
    root = tmp_path / "new"
    root.mkdir()
    with pytest.raises(ProjectBusy):
        relocate_project(app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir)
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_invalid_and_duplicate_roots_refused(app_db, project, make_project, app_data_dir):
    other = make_project()
    with pytest.raises(DuplicateProjectRoot):
        relocate_project(
            app_db, project_id=project.id, new_root=Path(other.root_path), app_data_dir=app_data_dir
        )
    for root in [Path("relative"), app_data_dir, app_data_dir / "missing"]:
        with pytest.raises(ProjectRootInvalid):
            relocate_project(
                app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir
            )


def test_symlink_escape_and_stale_artifact_handling(
    app_db, project, make_artifact, tmp_path, app_data_dir
):
    from frameflow.db.repositories.artifacts import mark_artifacts_stale

    escape = make_artifact(kind="source", rel_path="sources/escape.mp4", content=b"original")
    stale = make_artifact(kind="thumbnail", rel_path="sources/old.jpg", content=b"old")
    with app_db.transaction() as tx:
        mark_artifacts_stale(tx, [stale.id])
    root = move(project, tmp_path)
    (root / stale.path).unlink()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"original")
    (root / escape.path).unlink()
    (root / escape.path).symlink_to(outside)
    report = relocate_project(
        app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir
    )
    assert report.checked == 1 and report.mismatched_ids == [escape.id] and not report.updated


def test_new_job_during_verification_is_rechecked(
    app_db, project, make_artifact, make_job, tmp_path, app_data_dir, monkeypatch
):
    from frameflow.services import relocate

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    root = move(project, tmp_path)
    original = relocate.sha256_file

    def delayed(path):
        make_job(project_id=project.id, kind="render", state="queued")
        return original(path)

    monkeypatch.setattr(relocate, "sha256_file", delayed)
    with pytest.raises(ProjectBusy):
        relocate_project(app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir)
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_new_artifact_during_verification_requires_retry(
    app_db, project, make_artifact, tmp_path, app_data_dir, monkeypatch
):
    from frameflow.services import relocate

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    root = move(project, tmp_path)
    original = relocate.sha256_file

    def delayed(path):
        with app_db.transaction() as tx:
            insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=None,
                    kind="thumbnail",
                    path="new.jpg",
                    sha256="a" * 64,
                    size_bytes=1,
                    producer_step="probe",
                    producer_config_hash="b" * 64,
                    created_at=tx.now_iso,
                ),
            )
        return original(path)

    monkeypatch.setattr(relocate, "sha256_file", delayed)
    with pytest.raises(DependenciesStale):
        relocate_project(app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir)
    assert get_project(app_db.connection(), project.id).root_path == project.root_path


def test_cli_relocation_exit_codes(app_db, project, make_artifact, tmp_path, app_data_dir, capsys):
    import json

    from frameflow.__main__ import main

    art = make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    root = move(project, tmp_path)
    args = [
        "relocate-project",
        "--app-data",
        str(app_data_dir),
        "--project-id",
        project.id,
        "--new-root",
        str(root),
    ]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["updated"] is True
    (root / art.path).unlink()
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["missing_ids"] == [art.id]
    assert main([*args[:-1], "relative"]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_cli_relocation_rejects_missing_database_without_creating_one(tmp_path):
    app_data = tmp_path / "new-app-data"
    new_root = tmp_path / "new-root"
    app_data.mkdir()
    new_root.mkdir()
    result = run_relocation_cli(app_data, new_root)
    assert result.returncode == 2
    assert "error" in json.loads(result.stdout)
    assert not result.stderr
    assert not (app_data / "frameflow.db").exists()


@pytest.mark.parametrize("kind", ["corrupt", "empty", "older", "newer", "foreign"])
def test_cli_relocation_rejects_invalid_database_without_rewriting_it(tmp_path, kind):
    from frameflow.db.connection import Database
    from frameflow.db.migrate import SCHEMA_VERSION, migrate

    app_data = tmp_path / "bad-app-data"
    new_root = tmp_path / "new-root"
    app_data.mkdir()
    new_root.mkdir()
    db_path = app_data / "frameflow.db"
    if kind == "corrupt":
        db_path.write_bytes(b"not a sqlite database")
    elif kind in {"empty", "foreign"}:
        with sqlite3.connect(db_path) as conn:
            if kind == "foreign":
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                conn.execute("CREATE TABLE projects (id TEXT)")
    else:
        db = Database(db_path)
        migrate(db, target=SCHEMA_VERSION - 1 if kind == "older" else None)
        if kind == "newer":
            db.connection().execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
        db.close()
    original = db_path.read_bytes()
    result = run_relocation_cli(app_data, new_root)
    assert result.returncode == 2
    assert "error" in json.loads(result.stdout)
    assert not result.stderr
    assert db_path.read_bytes() == original


def run_relocation_cli(app_data, new_root):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "frameflow",
            "relocate-project",
            "--app-data",
            str(app_data),
            "--project-id",
            "missing",
            "--new-root",
            str(new_root),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=Path(__file__).parents[2],
    )


def test_duplicate_root_created_during_hash_check_is_classified(
    app_db, project, make_artifact, make_project, tmp_path, app_data_dir, monkeypatch
):
    from frameflow.db.repositories.projects import update_project_root
    from frameflow.services import relocate

    make_artifact(kind="source", rel_path="sources/a.mp4", content=b"video")
    root = move(project, tmp_path)
    other = make_project()
    original = relocate.sha256_file

    def delayed(path):
        with app_db.transaction() as tx:
            update_project_root(tx, other.id, str(root))
        return original(path)

    monkeypatch.setattr(relocate, "sha256_file", delayed)
    with pytest.raises(DuplicateProjectRoot):
        relocate_project(app_db, project_id=project.id, new_root=root, app_data_dir=app_data_dir)
    assert get_project(app_db.connection(), project.id).root_path == project.root_path
