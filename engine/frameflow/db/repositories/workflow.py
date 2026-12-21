from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.domain.voice_engine import VoiceEngine
from frameflow.domain.workflow import NOTE_MAX_CHARS, WorkflowMode, WorkflowSettings
from frameflow.errors import NotFound, ValidationFailed


def get_workflow_settings(conn: Connection) -> WorkflowSettings:
    row = conn.execute("SELECT value_json FROM workflow_settings WHERE id=1").fetchone()
    return WorkflowSettings() if row is None else WorkflowSettings.model_validate_json(row[0])


def put_workflow_settings(tx: Transaction, value: WorkflowSettings) -> WorkflowSettings:
    tx.conn.execute(
        "INSERT INTO workflow_settings (id, value_json, updated_at) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET value_json=excluded.value_json, "
        "updated_at=excluded.updated_at",
        (value.model_dump_json(), tx.now_iso),
    )
    return value


def get_source_workflow(conn: Connection, source_id: str) -> tuple[WorkflowMode | None, str | None]:
    row = conn.execute(
        "SELECT workflow_mode, workflow_note FROM source_videos WHERE id=?", (source_id,)
    ).fetchone()
    if row is None:
        raise NotFound("Source not found")
    return (WorkflowMode(row[0]) if row[0] else None, row[1])


def get_source_workflow_state(
    conn: Connection, source_id: str
) -> tuple[WorkflowMode | None, str | None, str | None]:
    """(workflow_mode, workflow_note, workflow_blocked) in one query."""
    row = conn.execute(
        "SELECT workflow_mode, workflow_note, workflow_blocked FROM source_videos WHERE id=?",
        (source_id,),
    ).fetchone()
    if row is None:
        raise NotFound("Source not found")
    return (WorkflowMode(row[0]) if row[0] else None, row[1], row[2])


def set_source_workflow(
    tx: Transaction, source_id: str, *, mode: WorkflowMode | str | None, note: str | None
) -> None:
    if note is not None and len(note) > NOTE_MAX_CHARS:
        raise ValidationFailed(
            "Note is too long", field_errors={"body.note": [f"At most {NOTE_MAX_CHARS} characters"]}
        )
    value = WorkflowMode(mode).value if mode is not None else None
    old = tx.conn.execute(
        "SELECT workflow_mode FROM source_videos WHERE id=?", (source_id,)
    ).fetchone()
    if old is None:
        raise NotFound("Source not found")
    tx.conn.execute(
        "UPDATE source_videos SET workflow_mode=?, workflow_note=?, updated_at=? WHERE id=?",
        (value, note, tx.now_iso, source_id),
    )
    if old[0] != value:
        # A new mode is a new attempt: a stale "AI config missing" flag no longer applies.
        set_workflow_blocked(tx, source_id, None)


def set_workflow_blocked(tx: Transaction, source_id: str, reason: str | None) -> None:
    """Why the source's AI hand-off could not start (e.g. ``ai_config_missing``); None clears it.

    A change also bumps the source and its batch revision so list and batch views refresh.
    """
    cur = tx.conn.execute(
        "UPDATE source_videos SET workflow_blocked=?, updated_at=? "
        "WHERE id=? AND workflow_blocked IS NOT ?",
        (reason, tx.now_iso, source_id, reason),
    )
    if cur.rowcount == 0:
        return
    row = tx.conn.execute("SELECT batch_id FROM source_videos WHERE id=?", (source_id,)).fetchone()
    if row is not None and row[0]:
        bump_batch_revision(tx, row[0])


def effective_mode(conn: Connection, source_id: str) -> WorkflowMode:
    mode, _ = get_source_workflow(conn, source_id)
    return mode or get_workflow_settings(conn).default_mode


def get_source_voice_engine(conn: Connection, source_id: str) -> VoiceEngine | None:
    row = conn.execute("SELECT voice_engine FROM source_videos WHERE id=?", (source_id,)).fetchone()
    if row is None:
        raise NotFound("Source not found")
    return VoiceEngine(row[0]) if row[0] else None


def set_source_voice_engine(tx: Transaction, source_id: str, engine: VoiceEngine | None) -> None:
    """Per-video override (None follows Settings); a change bumps the source and its batch."""
    value = VoiceEngine(engine).value if engine is not None else None
    row = tx.conn.execute(
        "SELECT voice_engine, batch_id FROM source_videos WHERE id=?", (source_id,)
    ).fetchone()
    if row is None:
        raise NotFound("Source not found")
    if row[0] == value:
        return
    tx.conn.execute(
        "UPDATE source_videos SET voice_engine=?, updated_at=? WHERE id=?",
        (value, tx.now_iso, source_id),
    )
    if row[1]:
        bump_batch_revision(tx, row[1])


def effective_voice_engine(conn: Connection, source_id: str) -> VoiceEngine:
    return get_source_voice_engine(conn, source_id) or get_workflow_settings(conn).voice_engine
