import sqlite3

import pytest
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.extractions import upsert_extraction_config
from frameflow.db.repositories.render_specs import upsert_render_spec
from frameflow.db.repositories.snapshots import get_render_snapshot, insert_render_snapshot
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.render import RenderSpec, default_render_spec_value
from frameflow.domain.types import new_id
from frameflow.errors import RevisionConflict, SnapshotCorrupt


def test_snapshot_immutable_and_corrupt_hash_detected(app_db, make_snapshot_body):
    body = make_snapshot_body()
    with app_db.transaction() as tx:
        snap = insert_render_snapshot(
            tx, project_id=body.project_id, source_video_id=body.source_video_id, body=body
        )
    assert get_render_snapshot(app_db.connection(), snap.id).body == body
    with pytest.raises(sqlite3.IntegrityError, match="immutable"), app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE render_snapshots SET canonical_sha256=? WHERE id=?", ("0" * 64, snap.id)
        )
    app_db.connection().execute("DROP TRIGGER render_snapshots_immutable")
    app_db.connection().execute(
        "UPDATE render_snapshots SET canonical_sha256=? WHERE id=?", ("0" * 64, snap.id)
    )
    with pytest.raises(SnapshotCorrupt):
        get_render_snapshot(app_db.connection(), snap.id)


def test_config_cas_render_spec_save_revision(app_db, source_with_active_set):
    src, _seg = source_with_active_set
    with app_db.transaction() as tx:
        cfg = ExtractionConfig(
            source_video_id=src.id,
            revision=1,
            mode="embedded",
            source_hash=None,
            updated_at=tx.now_iso,
        )
        upsert_extraction_config(tx, cfg, expected_revision=None)
        changed = cfg.model_copy(update={"revision": 2})
        upsert_extraction_config(tx, changed, expected_revision=1)
    with pytest.raises(RevisionConflict), app_db.transaction() as tx:
        upsert_extraction_config(tx, changed, expected_revision=1)
    with app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            src.id,
            expected_editor_revision=1,
            expected_active_extraction_id=src.active_extraction_id,
        )
        spec = RenderSpec(
            id=new_id(),
            source_video_id=src.id,
            revision=2,
            value=default_render_spec_value(),
            updated_at=tx.now_iso,
        )
        upsert_render_spec(tx, spec)
    with pytest.raises(ValueError), app_db.transaction() as tx:
        upsert_render_spec(tx, spec.model_copy(update={"revision": 1}))
