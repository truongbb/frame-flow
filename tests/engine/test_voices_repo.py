"""Voice library repository and the copy of a library voice into a project."""

from pathlib import Path

import pytest
from frameflow.db.repositories.presets import delete_preset, get_preset
from frameflow.db.repositories.voices import (
    delete_voice,
    get_voice,
    insert_voice,
    list_voices,
    presets_using_voice,
    update_voice,
)
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.types import new_id
from frameflow.domain.voice import Voice
from frameflow.errors import NotFound, PresetAssetCorrupt
from frameflow.services.voices import copy_library_voice, safe_voice_file

WAV = b"RIFF-voice-bytes"


def _voice(tx, *, name="Giọng A", content=WAV, vid=None):
    vid = vid or new_id()
    return insert_voice(
        tx,
        Voice(
            id=vid,
            name=name,
            rel_path=f"voices/{vid}.wav",
            sha256=sha256_bytes(content),
            size_bytes=len(content),
            transcript="Xin chào",
            created_at=tx.now_iso,
            updated_at=tx.now_iso,
        ),
    )


def _use(app_db, preset, voice):
    from frameflow.db.repositories.presets import update_preset
    from frameflow.domain.preset import PresetValue

    value = PresetValue(
        **{
            **preset.model_dump(include=set(PresetValue.model_fields)),
            "voice": preset.voice.model_copy(update={"reference_asset_id": voice.id}),
        }
    )
    with app_db.transaction() as tx:
        return update_preset(tx, preset.id, expected_revision=preset.revision, value=value)


def test_insert_get_list_orders_by_name_then_created(app_db, frozen_clock):
    with app_db.transaction() as tx:
        b = _voice(tx, name="B")
    frozen_clock.advance(1000)
    with app_db.transaction() as tx:
        a2 = _voice(tx, name="A")
    frozen_clock.advance(1000)
    with app_db.transaction() as tx:
        a3 = _voice(tx, name="A")
    with app_db.read() as conn:
        assert get_voice(conn, b.id) == b
        assert get_voice(conn, new_id()) is None
        assert [v.id for v in list_voices(conn)] == [a2.id, a3.id, b.id]


def test_update_voice_name_and_transcript(app_db, frozen_clock):
    with app_db.transaction() as tx:
        voice = _voice(tx)
    frozen_clock.advance(5000)
    with app_db.transaction() as tx:
        renamed = update_voice(tx, voice.id, name="Tên mới")
    assert renamed.name == "Tên mới"
    assert renamed.transcript == voice.transcript
    assert renamed.updated_at > voice.updated_at
    assert renamed.created_at == voice.created_at
    with app_db.transaction() as tx:
        both = update_voice(tx, voice.id, transcript="Lời mới", name="Khác")
    with app_db.read() as conn:
        stored = get_voice(conn, voice.id)
    assert stored == both
    assert (stored.name, stored.transcript) == ("Khác", "Lời mới")
    assert (stored.rel_path, stored.sha256, stored.size_bytes) == (
        voice.rel_path,
        voice.sha256,
        voice.size_bytes,
    )
    with pytest.raises(NotFound), app_db.transaction() as tx:
        update_voice(tx, new_id(), name="x")


def test_delete_voice_nulls_preset_refs_and_bumps_revision(app_db, frozen_clock, make_preset):
    with app_db.transaction() as tx:
        voice = _voice(tx)
        other = _voice(tx, name="Other")
    p1 = _use(app_db, make_preset(), voice)
    p2 = _use(app_db, make_preset(), voice)
    p3 = _use(app_db, make_preset(), other)
    untouched = make_preset()
    with app_db.read() as conn:
        assert {p.id for p in presets_using_voice(conn, voice.id)} == {p1.id, p2.id}
    frozen_clock.advance(5000)
    with app_db.transaction() as tx:
        deleted = delete_voice(tx, voice.id)
    assert deleted == voice
    with app_db.read() as conn:
        assert get_voice(conn, voice.id) is None
        assert get_voice(conn, other.id) == other
        for before in (p1, p2):
            after = get_preset(conn, before.id)
            assert after.voice.reference_asset_id is None
            assert after.revision == before.revision + 1
            assert after.updated_at > before.updated_at
            assert after.name == before.name
        assert get_preset(conn, p3.id) == p3
        assert get_preset(conn, untouched.id) == untouched
        assert presets_using_voice(conn, voice.id) == []
    with pytest.raises(NotFound), app_db.transaction() as tx:
        delete_voice(tx, voice.id)


def test_delete_preset_keeps_library_voice(app_db, make_preset):
    with app_db.transaction() as tx:
        voice = _voice(tx)
    preset = _use(app_db, make_preset(), voice)
    with app_db.transaction() as tx:
        delete_preset(tx, preset.id)
    with app_db.read() as conn:
        assert get_preset(conn, preset.id) is None
        assert get_voice(conn, voice.id) == voice


def test_safe_voice_file_resolves_under_app_data(app_data_dir, app_db):
    with app_db.transaction() as tx:
        voice = _voice(tx)
    assert safe_voice_file(app_data_dir, voice) == (app_data_dir / f"voices/{voice.id}.wav").resolve()


def _stage(app_db, app_data_dir, content=WAV):
    with app_db.transaction() as tx:
        voice = _voice(tx)
    path = app_data_dir / voice.rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return voice


def test_copy_library_voice_copies_into_project_assets(app_db, app_data_dir, project):
    voice = _stage(app_db, app_data_dir)
    aid, rel, dest = copy_library_voice(app_data_dir, project, voice)
    assert rel == f"assets/{aid}.wav"
    assert dest.read_bytes() == WAV
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]


def test_copy_library_voice_hash_mismatch_leaves_no_file(app_db, app_data_dir, project):
    voice = _stage(app_db, app_data_dir, content=b"RIFF-voice-BYTES")
    with pytest.raises(PresetAssetCorrupt):
        copy_library_voice(app_data_dir, project, voice)
    assets = Path(project.root_path) / "assets"
    assert not assets.exists() or list(assets.iterdir()) == []


def test_copy_library_voice_refuses_a_file_outside_the_voice_roots(app_db, app_data_dir, project):
    with app_db.transaction() as tx:
        voice = _voice(tx)
    outside = app_data_dir / "logs" / "x.wav"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(WAV)
    row = voice.model_copy(update={"rel_path": "logs/x.wav"})
    with pytest.raises(PresetAssetCorrupt):
        copy_library_voice(app_data_dir, project, row)
    assets = Path(project.root_path) / "assets"
    assert not assets.exists() or list(assets.iterdir()) == []
