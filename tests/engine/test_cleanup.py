from frameflow.jobs.cleanup import enqueue_cleanup_if_due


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
