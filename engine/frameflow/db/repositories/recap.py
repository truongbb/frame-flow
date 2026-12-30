import json
from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.db.repositories.projects import require
from frameflow.db.rows import decode, insert, select
from frameflow.domain.enums import RecapItemStatus
from frameflow.domain.recap import (
    RecapArtifact,
    RecapItem,
    RecapJob,
    RecapJobAttempt,
    RecapNarration,
    RecapProject,
    RecapRender,
    RecapScript,
    RecapUnderstanding,
)


def create_recap_project(tx: Transaction, project: RecapProject) -> RecapProject:
    return insert(tx, "recap_projects", project)


def list_recap_projects(conn: Connection, project_id: str) -> list[RecapProject]:
    return select(
        conn, "recap_projects", RecapProject, "project_id=?", (project_id,), "updated_at DESC,id DESC"
    )


def get_recap_project_for_project(
    conn: Connection, project_id: str, recap_project_id: str
) -> RecapProject | None:
    return decode(
        RecapProject,
        conn.execute(
            "SELECT * FROM recap_projects WHERE project_id=? AND id=?",
            (project_id, recap_project_id),
        ).fetchone(),
    )


def _require_project(conn: Connection, project_id: str, recap_project_id: str) -> None:
    require(get_recap_project_for_project(conn, project_id, recap_project_id))


def _require_item(conn: Connection, project_id: str, recap_project_id: str, item_id: str) -> None:
    require(
        conn.execute(
            """SELECT i.id FROM recap_items i JOIN recap_projects p ON p.id=i.recap_project_id
        WHERE p.project_id=? AND p.id=? AND i.id=?""",
            (project_id, recap_project_id, item_id),
        ).fetchone()
    )


def _require_artifact(
    conn: Connection,
    recap_project_id: str,
    item_id: str | None,
    artifact_id: str | None,
) -> None:
    if artifact_id is not None:
        require(
            conn.execute(
                "SELECT id FROM recap_artifacts WHERE recap_project_id=? AND item_id IS ? AND id=?",
                (recap_project_id, item_id, artifact_id),
            ).fetchone()
        )


def _bump_project(tx: Transaction, recap_project_id: str) -> None:
    tx.conn.execute(
        "UPDATE recap_projects SET revision=revision+1, updated_at=? WHERE id=?",
        (tx.now_iso, recap_project_id),
    )


def _bump_item(tx: Transaction, recap_project_id: str, item_id: str) -> None:
    tx.conn.execute("UPDATE recap_items SET revision=revision+1 WHERE id=?", (item_id,))
    _bump_project(tx, recap_project_id)


def list_recap_items(conn: Connection, project_id: str, recap_project_id: str) -> list[RecapItem]:
    _require_project(conn, project_id, recap_project_id)
    return select(
        conn, "recap_items", RecapItem, "recap_project_id=?", (recap_project_id,), "ordinal,id"
    )


def insert_recap_item(tx: Transaction, project_id: str, item: RecapItem) -> RecapItem:
    _require_project(tx.conn, project_id, item.recap_project_id)
    _require_artifact(tx.conn, item.recap_project_id, item.id, item.source_artifact_id)
    insert(tx, "recap_items", item)
    _bump_project(tx, item.recap_project_id)
    return item


def update_recap_item_status(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    item_id: str,
    status: RecapItemStatus,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
) -> RecapItem:
    _require_item(tx.conn, project_id, recap_project_id, item_id)
    row = tx.conn.execute(
        """UPDATE recap_items SET status=?, error_code=?, error_message=?, revision=revision+1
        WHERE id=? RETURNING *""",
        (status, error_code, error_message, item_id),
    ).fetchone()
    _bump_project(tx, recap_project_id)
    return require(decode(RecapItem, row))


def get_understanding(
    conn: Connection,
    project_id: str,
    recap_project_id: str,
    item_id: str,
) -> RecapUnderstanding | None:
    _require_item(conn, project_id, recap_project_id, item_id)
    return decode(
        RecapUnderstanding,
        conn.execute(
            "SELECT * FROM recap_understanding WHERE recap_item_id=?",
            (item_id,),
        ).fetchone(),
    )


def insert_understanding(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    understanding: RecapUnderstanding,
) -> RecapUnderstanding:
    item_id = understanding.recap_item_id
    _require_item(tx.conn, project_id, recap_project_id, item_id)
    _require_artifact(tx.conn, recap_project_id, item_id, understanding.transcript_artifact_id)
    insert(tx, "recap_understanding", understanding)
    _bump_item(tx, recap_project_id, item_id)
    return understanding


def insert_script_version(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    script: RecapScript,
) -> RecapScript:
    _require_item(tx.conn, project_id, recap_project_id, script.recap_item_id)
    insert(tx, "recap_scripts", script)
    _bump_item(tx, recap_project_id, script.recap_item_id)
    return script


def insert_narration(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    narration: RecapNarration,
) -> RecapNarration:
    item_id = narration.recap_item_id
    _require_item(tx.conn, project_id, recap_project_id, item_id)
    require(
        tx.conn.execute(
            "SELECT id FROM recap_scripts WHERE id=? AND recap_item_id=?",
            (narration.script_id, item_id),
        ).fetchone()
    )
    _require_artifact(tx.conn, recap_project_id, item_id, narration.audio_artifact_id)
    insert(tx, "recap_narrations", narration)
    _bump_item(tx, recap_project_id, item_id)
    return narration


def insert_recap_render(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    render: RecapRender,
) -> RecapRender:
    item_id = render.recap_item_id
    _require_item(tx.conn, project_id, recap_project_id, item_id)
    require(
        tx.conn.execute(
            "SELECT id FROM recap_narrations WHERE id=? AND recap_item_id=?",
            (render.narration_id, item_id),
        ).fetchone()
    )
    _require_artifact(tx.conn, recap_project_id, item_id, render.output_artifact_id)
    insert(tx, "recap_renders", render)
    _bump_item(tx, recap_project_id, item_id)
    return render


def insert_recap_artifact(tx: Transaction, artifact: RecapArtifact) -> RecapArtifact:
    _require_project(tx.conn, artifact.project_id, artifact.recap_project_id)
    if artifact.item_id is not None:
        _require_item(tx.conn, artifact.project_id, artifact.recap_project_id, artifact.item_id)
    result = insert(tx, "recap_artifacts", artifact)
    _bump_project(tx, artifact.recap_project_id)
    return result


def insert_recap_job(tx: Transaction, job: RecapJob) -> RecapJob:
    _require_project(tx.conn, job.project_id, job.recap_project_id)
    if job.item_id is not None:
        _require_item(tx.conn, job.project_id, job.recap_project_id, job.item_id)
    _require_artifact(tx.conn, job.recap_project_id, job.item_id, job.checkpoint_artifact_id)
    result = insert(tx, "recap_jobs", job)
    _bump_project(tx, job.recap_project_id)
    return result


def claim_next_recap_job(
    tx: Transaction, *, blocked_projects: tuple[str, ...] = ()
) -> RecapJob | None:
    return decode(
        RecapJob,
        tx.conn.execute(
            """UPDATE recap_jobs SET status='running' WHERE id=(
            SELECT id FROM recap_jobs WHERE status='queued'
            AND project_id NOT IN (SELECT value FROM json_each(?))
            ORDER BY created_at,id LIMIT 1
        ) RETURNING *""",
            (json.dumps(blocked_projects),),
        ).fetchone(),
    )


def record_recap_attempt(
    tx: Transaction,
    project_id: str,
    recap_project_id: str,
    attempt: RecapJobAttempt,
) -> RecapJobAttempt:
    require(
        tx.conn.execute(
            "SELECT id FROM recap_jobs WHERE project_id=? AND recap_project_id=? AND id=?",
            (project_id, recap_project_id, attempt.job_id),
        ).fetchone()
    )
    return insert(tx, "recap_job_attempts", attempt)


def get_recap_script(conn: Connection, script_id: str) -> RecapScript | None:
    return decode(
        RecapScript, conn.execute("SELECT * FROM recap_scripts WHERE id=?", (script_id,)).fetchone()
    )
