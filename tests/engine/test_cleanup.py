import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from frameflow.jobs import cleanup as cleanup_module
from frameflow.jobs.cleanup import (
    cleanup_handler,
    enqueue_cleanup_if_due,
    pinned_artifact_ids,
    plan_cleanup,
)


def test_enqueue_cleanup_idempotent(app_db, project):
    with app_db.transaction() as tx:
        a = enqueue_cleanup_if_due(tx, project.id)
        b = enqueue_cleanup_if_due(tx, project.id)
    assert a is not None and b is None


def test_pinned_track_and_latest_preview_survive(
    app_db, project, render_ready_source, frozen_clock
):
    from frameflow.db.repositories.artifacts import get_artifact, insert_artifact
    from frameflow.domain.artifact import Artifact
    from frameflow.domain.enums import ArtifactKind
    from frameflow.domain.hashing import sha256_bytes, sha256_json
    from frameflow.domain.types import new_id
    from frameflow.jobs.cleanup import plan_cleanup
    from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
    from render_fixtures import RENDERER

    src = render_ready_source.source
    prepared = prepare_render_inputs(app_db, project)
    with app_db.transaction() as tx:
        create_render_snapshot_and_job(
            tx,
            project=project,
            source_id=src.id,
            expected_editor_revision=src.editor_revision,
            voice_artifact_ids=None,
            purpose="final",
            prepared=prepared,
            renderer=RENDERER,
        )
        old = insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=project.id,
                source_video_id=src.id,
                kind=ArtifactKind.voice_track,
                path="voice/orphan.wav",
                sha256=sha256_bytes(b"x"),
                size_bytes=1,
                producer_step="voice_track",
                producer_config_hash=sha256_json({}),
                created_at="2026-12-01T08:00:00.000Z",
            ),
        )
    frozen_clock.advance(8 * 86400000)
    with app_db.transaction() as tx:
        plan = plan_cleanup(tx, project, now=tx.now)
    assert render_ready_source.voice_track.id not in plan.artifact_ids
    assert old.id in plan.artifact_ids
    assert get_artifact(app_db.connection(), old.id).status == "stale"


def test_same_timestamp_previews_pin_inserted_latest_output(
    app_db, project, render_ready_source, frozen_clock
):
    from frameflow.db.repositories.artifacts import insert_artifact
    from frameflow.domain.artifact import Artifact
    from frameflow.domain.hashing import sha256_bytes
    from frameflow.domain.types import new_id
    from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
    from render_fixtures import RENDERER

    src = render_ready_source.source
    prepared = prepare_render_inputs(app_db, project)
    with app_db.transaction() as tx:
        # Deliberately reverse UUID ordering while preserving insertion order.
        with patch(
            "frameflow.jobs.service.new_id", return_value="ffffffff-ffff-4fff-afff-ffffffffffff"
        ):
            _, first = create_render_snapshot_and_job(
                tx,
                project=project,
                source_id=src.id,
                expected_editor_revision=src.editor_revision,
                voice_artifact_ids=None,
                purpose="preview",
                prepared=prepared,
                renderer=RENDERER,
            )
        first_art = insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=project.id,
                source_video_id=src.id,
                kind="render",
                path=f"previews/{new_id()}.mp4",
                sha256=sha256_bytes(b"first"),
                size_bytes=5,
                producer_step="preview_render",
                producer_config_hash=sha256_bytes(b"first"),
                created_at="2026-12-01T08:00:00.000Z",
            ),
        )
        tx.conn.execute("UPDATE jobs SET output_artifact_id=? WHERE id=?", (first_art.id, first.id))
        with patch(
            "frameflow.jobs.service.new_id", return_value="00000000-0000-4000-a000-000000000000"
        ):
            _, second = create_render_snapshot_and_job(
                tx,
                project=project,
                source_id=src.id,
                expected_editor_revision=src.editor_revision,
                voice_artifact_ids=None,
                purpose="preview",
                prepared=prepared,
                renderer=RENDERER,
            )
        second_art = insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=project.id,
                source_video_id=src.id,
                kind="render",
                path=f"previews/{new_id()}.mp4",
                sha256=sha256_bytes(b"second"),
                size_bytes=6,
                producer_step="preview_render",
                producer_config_hash=sha256_bytes(b"second"),
                created_at="2026-12-01T08:00:00.000Z",
            ),
        )
        tx.conn.execute(
            "UPDATE jobs SET output_artifact_id=? WHERE id=?", (second_art.id, second.id)
        )
    with app_db.read() as conn:
        pinned = pinned_artifact_ids(conn, project.id)
    assert second_art.id in pinned
    assert first_art.id not in pinned
    with app_db.transaction() as tx:
        plan = plan_cleanup(tx, project, now=tx.now)
    assert second_art.id not in plan.artifact_ids
    assert first_art.id in plan.artifact_ids


def _old_scratch(app_db, project, make_job, frozen_clock, *, state="completed"):
    from frameflow.db.repositories.jobs import list_job_attempts

    job = make_job(state=state)
    attempt = list_job_attempts(app_db.connection(), job.id)[0]
    work = Path(project.root_path) / attempt.work_path
    work.mkdir(parents=True)
    scratch = work / "scratch.bin"
    scratch.write_bytes(b"scratch")
    frozen_clock.advance(8 * 86400000)
    return job, scratch


def test_scratch_scan_has_no_transaction_and_protects_new_artifact_reference(
    app_db, project, make_job, make_artifact, frozen_clock, monkeypatch
):
    _, scratch = _old_scratch(app_db, project, make_job, frozen_clock)
    kept = scratch.with_name("registered-during-scan.bin")
    kept.write_bytes(b"registered")
    real_walk = os.walk
    saw_walk = []

    def walk(*args, **kwargs):
        assert not app_db.connection().in_transaction
        saw_walk.append(True)
        rows = list(real_walk(*args, **kwargs))
        make_artifact(
            kind="voice",
            rel_path=kept.relative_to(project.root_path).as_posix(),
            content=b"registered",
        )
        yield from rows

    monkeypatch.setattr(os, "walk", walk)
    cleanup_handler(SimpleNamespace(db=app_db, job=SimpleNamespace(project_id=project.id)))
    assert saw_walk
    assert not scratch.exists()
    assert kept.read_bytes() == b"registered"


def test_scratch_rechecks_terminal_job_after_scan(
    app_db, project, make_job, frozen_clock, monkeypatch
):
    from frameflow.jobs.service import retry_job

    job, scratch = _old_scratch(app_db, project, make_job, frozen_clock, state="failed")
    scan = cleanup_module._scan_scratch_files

    def scan_and_retry(*args):
        files = scan(*args)
        with app_db.transaction() as tx:
            retry_job(tx, job.id, acknowledge_possible_charge=False)
        return files

    monkeypatch.setattr(cleanup_module, "_scan_scratch_files", scan_and_retry)
    cleanup_handler(SimpleNamespace(db=app_db, job=SimpleNamespace(project_id=project.id)))
    assert scratch.exists()


def test_cleanup_abandons_scan_if_project_root_changed(
    app_db, project, make_job, frozen_clock, monkeypatch, tmp_path
):
    _, scratch = _old_scratch(app_db, project, make_job, frozen_clock)
    scan = cleanup_module._scan_scratch_files
    relocated = tmp_path / "relocated"
    relocated.mkdir()

    def scan_and_relocate(*args):
        files = scan(*args)
        with app_db.transaction() as tx:
            tx.conn.execute(
                "UPDATE projects SET root_path=? WHERE id=?", (str(relocated), project.id)
            )
        return files

    monkeypatch.setattr(cleanup_module, "_scan_scratch_files", scan_and_relocate)
    cleanup_handler(SimpleNamespace(db=app_db, job=SimpleNamespace(project_id=project.id)))
    assert scratch.exists()
