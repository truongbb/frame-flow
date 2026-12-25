"""The app-wide voice library: reference voices that presets and videos choose from."""

from sqlite3 import Connection

from frameflow.db.connection import Transaction
from frameflow.db.repositories.presets import list_presets, require
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.preset import Preset
from frameflow.domain.voice import Voice


def insert_voice(tx: Transaction, voice: Voice) -> Voice:
    return insert(tx, "voices", voice)


def get_voice(conn: Connection, voice_id: str) -> Voice | None:
    return get(conn, "voices", Voice, "id", voice_id)


def list_voices(conn: Connection) -> list[Voice]:
    return select(conn, "voices", Voice, order="name, created_at, rowid")


def update_voice(
    tx: Transaction, voice_id: str, *, name: str | None = None, transcript: str | None = None
) -> Voice:
    old = require(get_voice(tx.conn, voice_id))
    changes: dict[str, str] = {"updated_at": tx.now_iso}
    if name is not None:
        changes["name"] = name
    if transcript is not None:
        changes["transcript"] = transcript
    result = Voice.model_validate({**old.model_dump(), **changes})
    return update(tx, "voices", result)


def presets_using_voice(conn: Connection, voice_id: str) -> list[Preset]:
    return [p for p in list_presets(conn) if p.voice.reference_asset_id == voice_id]


def delete_voice(tx: Transaction, voice_id: str) -> Voice:
    """Delete a voice and detach it from every preset that uses it.

    Returns the deleted row so the caller can unlink its file after the commit.
    """
    voice = require(get_voice(tx.conn, voice_id))
    for preset in presets_using_voice(tx.conn, voice_id):
        update(
            tx,
            "presets",
            preset.model_copy(
                update={
                    "voice": preset.voice.model_copy(update={"reference_asset_id": None}),
                    "revision": preset.revision + 1,
                    "updated_at": tx.now_iso,
                }
            ),
        )
    tx.conn.execute("DELETE FROM voices WHERE id=?", (voice_id,))
    return voice
