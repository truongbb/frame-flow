from pathlib import Path

import pytest
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.batches import get_batch
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.presets import delete_preset, update_preset
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.voices import insert_voice, update_voice
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.preset import PresetValue, VoiceSettings
from frameflow.domain.types import new_id
from frameflow.domain.voice import Voice
from frameflow.errors import PathOutsideProject, PresetAssetCorrupt, RevisionConflict
from frameflow.services.presets import create_batch, prepare_preset_freeze, seed_source_from_batch


def test_freeze_value_survives_edit_delete_and_seeds_source(
    app_db, project, make_preset, make_source_video, app_data_dir
):
    p = make_preset(name="Douyin")
    with (
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
        app_db.transaction() as tx,
    ):
        b = create_batch(tx, project=project, input_count=1, prepared=prepared)
    value = PresetValue(
        **{k: v for k, v in p.model_dump().items() if k in PresetValue.model_fields}
    )
    value = value.model_copy(
        update={"name": "Edited", "fitting": value.fitting.model_copy(update={"max_speed": 1.5})}
    )
    with app_db.transaction() as tx:
        update_preset(tx, p.id, expected_revision=1, value=value)
        delete_preset(tx, p.id)
    b = get_batch(app_db.connection(), b.id)
    assert b.applied_preset.name == "Douyin" and b.applied_preset.fitting.max_speed == 1.2
    src = make_source_video(batch_id=b.id)
    with app_db.transaction() as tx:
        seeded = seed_source_from_batch(tx, source=src, batch=b)
    assert seeded.localization_settings.fitting.max_speed == 1.2
    assert get_extraction_config(app_db.connection(), src.id).revision == 1
    assert (
        get_render_spec(app_db.connection(), src.id).value == b.applied_preset.render_spec_defaults
    )


def test_image_remapped_per_project_and_cleanup_on_rollback(
    app_db, project, make_project, make_preset, make_preset_asset, app_data_dir
):
    asset = make_preset_asset(kind="watermark", content=b"synthetic-png", ext=".png")
    p = make_preset(watermark_asset_id=asset.id)
    ids = []
    for proj in (project, make_project()):
        with prepare_preset_freeze(
            app_db, preset_id=p.id, project=proj, app_data_dir=app_data_dir
        ) as prepared:
            assert len(prepared.artifacts) == 1
            with app_db.transaction() as tx:
                b = create_batch(tx, project=proj, input_count=1, prepared=prepared)
        aid = b.applied_preset.render_spec_defaults.watermarks[0].image_artifact_id
        ids.append(aid)
        art = get_artifact_for_project(app_db.connection(), aid, proj.id)
        assert (
            art.sha256 == asset.sha256
            and (Path(proj.root_path) / art.path).read_bytes() == b"synthetic-png"
        )
    assert len({asset.id, *ids}) == 3
    with (
        pytest.raises(RuntimeError),
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        files = list(prepared.files)
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)
            raise RuntimeError()
    assert not any(f.exists() for f in files)


def test_corrupt_asset_and_symlink_assets_fail_without_copy(
    app_db, project, make_preset, make_preset_asset, app_data_dir, tmp_path
):
    asset = make_preset_asset(kind="watermark", content=b"original", ext=".png")
    p = make_preset(watermark_asset_id=asset.id)
    (app_data_dir / asset.rel_path).write_bytes(b"bad")
    with pytest.raises(PresetAssetCorrupt):
        prepare_preset_freeze(app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir)
    assert not (Path(project.root_path) / "assets").exists()
    (app_data_dir / asset.rel_path).write_bytes(b"original")
    outside = tmp_path / "outside"
    outside.mkdir()
    (Path(project.root_path) / "assets").symlink_to(outside, target_is_directory=True)
    with pytest.raises(PathOutsideProject):
        prepare_preset_freeze(app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir)
    assert list(outside.iterdir()) == []


def test_revision_conflict_removes_copies(
    app_db, project, make_preset, make_preset_asset, app_data_dir
):
    asset = make_preset_asset(kind="watermark", content=b"original", ext=".png")
    p = make_preset(watermark_asset_id=asset.id)
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        files = list(prepared.files)
        value = PresetValue(
            **{k: v for k, v in p.model_dump().items() if k in PresetValue.model_fields}
        )
        with app_db.transaction() as tx:
            update_preset(tx, p.id, expected_revision=1, value=value)
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)
    assert not any(f.exists() for f in files)


def test_duplicate_asset_references_copy_once_without_write_lock(
    app_db, project, make_preset, make_preset_asset, app_data_dir, monkeypatch
):
    import sqlite3

    from frameflow.domain.render import RenderSpecValue, Watermark
    from frameflow.domain.types import NormalizedRect, new_id
    from frameflow.services import presets as service

    asset = make_preset_asset(kind="watermark", content=b"original", ext=".png")
    rect = NormalizedRect(x=0, y=0, width=0.2, height=0.2)
    marks = [
        Watermark(id=new_id(), kind="image", image_artifact_id=asset.id, rect=rect)
        for _ in range(2)
    ]
    preset = make_preset(render_spec_defaults=RenderSpecValue(watermarks=marks))
    real = service.sha256_file
    calls = []

    def probe(path):
        # Copy/hash preparation must permit an independent writer throughout.
        writer = sqlite3.connect(app_db.path, timeout=0.01, isolation_level=None)
        writer.execute("BEGIN IMMEDIATE")
        writer.rollback()
        writer.close()
        calls.append(path)
        return real(path)

    monkeypatch.setattr(service, "sha256_file", probe)
    with service.prepare_preset_freeze(
        app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
    ) as prepared:
        assert len(prepared.artifacts) == 1 and len(prepared.files) == 1
        assert (
            len({w.image_artifact_id for w in prepared.frozen.render_spec_defaults.watermarks}) == 1
        )
    assert len(calls) == 2


@pytest.mark.parametrize("failure", ["insert", "busy"])
def test_failed_commit_or_begin_cleans_prepared_files(
    app_db, project, make_preset, make_preset_asset, app_data_dir, failure
):
    import sqlite3

    from frameflow.db.connection import Database
    from frameflow.db.repositories.artifacts import insert_artifact
    from frameflow.errors import DatabaseBusy

    asset = make_preset_asset(kind="watermark", content=b"original", ext=".png")
    preset = make_preset(watermark_asset_id=asset.id)
    db = Database(app_db.path, busy_timeout_ms=20)
    other = None
    try:
        with (
            pytest.raises(sqlite3.IntegrityError if failure == "insert" else DatabaseBusy),
            prepare_preset_freeze(
                db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
            ) as prepared,
        ):
            files = list(prepared.files)
            if failure == "insert":
                with app_db.transaction() as tx:
                    # Existing registration collides; the attempted batch must not commit.
                    insert_artifact(tx, prepared.artifacts[0])
            else:
                other = sqlite3.connect(app_db.path, isolation_level=None)
                other.execute("BEGIN IMMEDIATE")
            with db.transaction() as tx:
                create_batch(tx, project=project, input_count=1, prepared=prepared)
        assert not any(file.exists() for file in files)
    finally:
        if other is not None:
            other.rollback()
            other.close()
        db.close()


@pytest.fixture
def make_library_voice(app_db, app_data_dir):
    def make(*, name="Warm", transcript="một hai ba", content=b"RIFF-voice-bytes"):
        vid = new_id()
        rel = f"voices/{vid}.wav"
        path = app_data_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        with app_db.transaction() as tx:
            return insert_voice(
                tx,
                Voice(
                    id=vid,
                    name=name,
                    rel_path=rel,
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    transcript=transcript,
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )

    return make


def test_freeze_copies_library_voice(
    app_db, project, make_preset, make_library_voice, app_data_dir
):
    voice = make_library_voice(transcript="giọng trong kho")
    p = make_preset(voice=VoiceSettings(reference_asset_id=voice.id))
    with (
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
        app_db.transaction() as tx,
    ):
        assert prepared.voice_id == voice.id and prepared.voice_sha256 == voice.sha256
        b = create_batch(tx, project=project, input_count=1, prepared=prepared)
    frozen = b.applied_preset.voice
    assert frozen.reference_asset_id is None
    assert frozen.reference_sha256 == voice.sha256
    assert frozen.reference_text == "giọng trong kho"
    art = get_artifact_for_project(app_db.connection(), frozen.reference_artifact_id, project.id)
    assert art.kind == "voice_reference" and art.sha256 == voice.sha256
    assert (Path(project.root_path) / art.path).read_bytes() == b"RIFF-voice-bytes"


def test_commit_conflict_when_voice_changed(
    app_db, project, make_preset, make_library_voice, app_data_dir, frozen_clock
):
    voice = make_library_voice()
    p = make_preset(voice=VoiceSettings(reference_asset_id=voice.id))
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        files = list(prepared.files)
        frozen_clock.advance(1000)  # a real edit happens later than the freeze started
        with app_db.transaction() as tx:
            update_voice(tx, voice.id, transcript="đã sửa lời thoại")
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)
    assert files and not any(f.exists() for f in files)


def test_commit_conflict_when_voice_deleted(
    app_db, project, make_preset, make_library_voice, app_data_dir
):
    from frameflow.db.repositories.voices import delete_voice

    voice = make_library_voice()
    p = make_preset(voice=VoiceSettings(reference_asset_id=voice.id))
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        with app_db.transaction() as tx:
            delete_voice(tx, voice.id)
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)


def test_commit_conflict_when_an_override_voice_is_deleted(
    app_db, project, make_preset, make_library_voice, app_data_dir
):
    """The preset does not use the voice, so its revision stays: only the voice check can notice."""
    from frameflow.api.schemas.batches import VoiceOverride
    from frameflow.db.repositories.presets import get_preset
    from frameflow.db.repositories.voices import delete_voice

    voice = make_library_voice()
    p = make_preset()
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db,
            preset_id=p.id,
            project=project,
            app_data_dir=app_data_dir,
            voice_override=VoiceOverride(voice_id=voice.id),
        ) as prepared,
    ):
        with app_db.transaction() as tx:
            delete_voice(tx, voice.id)
        assert get_preset(app_db.connection(), p.id).revision == p.revision
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)


def test_voice_deleted_during_copy_is_a_conflict_not_a_server_error(
    app_db, project, make_preset, make_library_voice, app_data_dir, monkeypatch
):
    from frameflow.db.repositories.voices import delete_voice
    from frameflow.services import voices as voices_service

    voice = make_library_voice()
    p = make_preset(voice=VoiceSettings(reference_asset_id=voice.id))

    def vanish(*_args, **_kwargs):
        with app_db.transaction() as tx:
            delete_voice(tx, voice.id)
        raise FileNotFoundError("voice file unlinked between resolve and open")

    monkeypatch.setattr(voices_service, "copy_library_voice", vanish)
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir),
    ):
        pass


def test_freeze_override_none_drops_and_override_id_swaps_the_voice(
    app_db, project, make_preset, make_library_voice, app_data_dir
):
    from frameflow.api.schemas.batches import VoiceOverride

    mine = make_library_voice(transcript="của preset")
    other = make_library_voice(transcript="giọng khác", content=b"other-bytes")
    p = make_preset(voice=VoiceSettings(reference_asset_id=mine.id))

    def frozen(override):
        with prepare_preset_freeze(
            app_db,
            preset_id=p.id,
            project=project,
            app_data_dir=app_data_dir,
            voice_override=override,
        ) as prepared:
            return prepared.frozen.voice

    assert frozen(VoiceOverride(voice_id=None)).reference_artifact_id is None
    assert frozen(VoiceOverride(voice_id=None)).reference_asset_id is None
    assert frozen(VoiceOverride(voice_id=other.id)).reference_text == "giọng khác"
    assert frozen(None).reference_text == "của preset"
