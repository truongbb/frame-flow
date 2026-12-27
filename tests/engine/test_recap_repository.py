import sqlite3

import pytest
from pydantic import ValidationError

from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
from frameflow.db.repositories import recap
from frameflow.domain.enums import RecapItemStatus
from frameflow.domain.recap import (
    RecapArtifact,
    RecapItem,
    RecapJob,
    RecapNarration,
    RecapProject,
    RecapRender,
    RecapScript,
    RecapUnderstanding,
)
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, PathOutsideProject


@pytest.fixture
def setup(tmp_path):
    db = Database(tmp_path / "recap.db")
    migrate(db)
    project_id, other_id, recap_id = (new_id() for _ in range(3))
    with db.transaction() as tx:
        for project in (project_id, other_id):
            tx.conn.execute(
                "INSERT INTO projects VALUES(?,?,?,?,?,?)",
                (project, "Project", f"/{project}", tx.now_iso, tx.now_iso, 1),
            )
        recap.create_recap_project(
            tx,
            RecapProject(
                id=recap_id,
                project_id=project_id,
                name="Recap",
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
    yield db, project_id, other_id, recap_id
    db.close()


def test_cross_project_queries_and_writes(setup):
    db, project_id, other_id, recap_id = setup
    item = RecapItem(id=new_id(), recap_project_id=recap_id, ordinal=0, source_kind="url")
    assert recap.get_recap_project_for_project(db.connection(), other_id, recap_id) is None
    with pytest.raises(NotFound):
        recap.list_recap_items(db.connection(), other_id, recap_id)
    with db.transaction() as tx:
        with pytest.raises(NotFound):
            recap.insert_recap_item(tx, other_id, item)
        recap.insert_recap_item(tx, project_id, item)
        with pytest.raises(NotFound):
            recap.update_recap_item_status(tx, other_id, recap_id, item.id, RecapItemStatus.failed)
        with pytest.raises(NotFound):
            recap.insert_recap_job(
                tx,
                RecapJob(
                    id=new_id(),
                    project_id=other_id,
                    recap_project_id=recap_id,
                    item_id=item.id,
                    stage="understand",
                    input_revision=1,
                    created_at=tx.now_iso,
                ),
            )
        assert recap.list_recap_items(tx.conn, project_id, recap_id) == [item]


@pytest.mark.parametrize("suffix", ["other/file", "items/{other}/x", "items/{item}/../../x"])
def test_artifact_namespace_validation(suffix):
    recap_id, item_id, other_id = (new_id() for _ in range(3))
    with pytest.raises((ValidationError, PathOutsideProject)):
        RecapArtifact(
            id=new_id(),
            project_id=new_id(),
            recap_project_id=recap_id,
            item_id=item_id,
            kind="render",
            rel_path=f"recap/{recap_id}/" + suffix.format(other=other_id, item=item_id),
            sha256="0" * 64,
            size_bytes=1,
        )


def test_revisions_and_script_immutability(setup):
    db, project_id, _, recap_id = setup
    item_id = new_id()
    with db.transaction() as tx:

        def revisions(project_revision, item_revision):
            project = recap.get_recap_project_for_project(tx.conn, project_id, recap_id)
            assert project.revision == project_revision
            assert (
                recap.list_recap_items(tx.conn, project_id, recap_id)[0].revision == item_revision
            )

        recap.insert_recap_item(
            tx,
            project_id,
            RecapItem(
                id=item_id,
                recap_project_id=recap_id,
                ordinal=0,
                source_kind="url",
            ),
        )
        revisions(2, 1)
        recap.update_recap_item_status(
            tx, project_id, recap_id, item_id, RecapItemStatus.understanding
        )
        revisions(3, 2)
        understanding = RecapUnderstanding(
            recap_item_id=item_id,
            model_id="local",
            config_hash="hash",
            scene_map=[{"start": 0}],
        )
        recap.insert_understanding(tx, project_id, recap_id, understanding)
        assert recap.get_understanding(tx.conn, project_id, recap_id, item_id) == understanding
        revisions(4, 3)
        script = RecapScript(
            id=new_id(),
            recap_item_id=item_id,
            version=1,
            language="vi",
            style="recap",
            text="Original text",
            created_at=tx.now_iso,
        )
        recap.insert_script_version(tx, project_id, recap_id, script)
        revisions(5, 4)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            tx.conn.execute("UPDATE recap_scripts SET text=? WHERE id=?", ("edited", script.id))
        assert (
            tx.conn.execute("SELECT text FROM recap_scripts WHERE id=?", (script.id,)).fetchone()[0]
            == script.text
        )
        narration = RecapNarration(
            id=new_id(),
            recap_item_id=item_id,
            script_id=script.id,
            voice_id="voice",
        )
        recap.insert_narration(tx, project_id, recap_id, narration)
        revisions(6, 5)
        recap.insert_recap_render(
            tx,
            project_id,
            recap_id,
            RecapRender(
                id=new_id(),
                recap_item_id=item_id,
                narration_id=narration.id,
                created_at=tx.now_iso,
            ),
        )
        revisions(7, 6)
        recap.insert_recap_artifact(
            tx,
            RecapArtifact(
                id=new_id(),
                project_id=project_id,
                recap_project_id=recap_id,
                item_id=item_id,
                kind="render",
                rel_path=f"recap/{recap_id}/items/{item_id}/render.mp4",
                sha256="0" * 64,
                size_bytes=1,
            ),
        )
        revisions(8, 6)
        recap.insert_recap_job(
            tx,
            RecapJob(
                id=new_id(),
                project_id=project_id,
                recap_project_id=recap_id,
                item_id=item_id,
                stage="render",
                input_revision=6,
                created_at=tx.now_iso,
            ),
        )
        revisions(9, 6)
