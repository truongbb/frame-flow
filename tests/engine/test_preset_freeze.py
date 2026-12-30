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


# --- library slots and library styles (watermark / subtitle style library) -------------------------


def _freeze(app_db, project, app_data_dir, preset):
    with (
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
        app_db.transaction() as tx,
    ):
        batch = create_batch(tx, project=project, input_count=1, prepared=prepared)
    return get_batch(app_db.connection(), batch.id).applied_preset


def test_freeze_expands_mixed_slots_in_order_without_library_ids(
    app_db, project, app_data_dir, make_preset_asset
):
    from test_source_library import (
        inline_slot,
        insert_slot_preset,
        library_slot,
        make_library_style,
        make_library_watermark,
    )

    asset = make_preset_asset(kind="watermark", content=b"synthetic-png", ext=".png")
    lib = make_library_watermark(app_db, app_data_dir, font=b"OTTO" + b"\0" * 8)
    style = make_library_style(app_db, app_data_dir)
    slots = [inline_slot(asset.id), library_slot(lib), inline_slot()]
    preset = insert_slot_preset(app_db, slots=slots, subtitle_style_id=style.id)
    frozen = _freeze(app_db, project, app_data_dir, preset)
    marks = frozen.render_spec_defaults.watermarks
    assert [m.kind for m in marks] == ["image", "image", "text"]
    assert marks[0].id != slots[0].inline.id and marks[2].id != slots[2].inline.id
    assert len({mark.id for mark in marks}) == len(slots)
    assert marks[1].id not in {s.slot_id for s in slots}
    assert frozen.watermark_slots is None and frozen.subtitle_style_id is None
    artifacts = [
        get_artifact_for_project(app_db.connection(), aid, project.id)
        for aid in (
            marks[0].image_artifact_id,
            marks[1].image_artifact_id,
            marks[1].font_artifact_id,
            frozen.render_spec_defaults.subtitle_style.font_artifact_id,
        )
    ]
    assert {a.producer_step for a in artifacts} == {"preset_freeze"}
    assert [a.kind for a in artifacts] == ["watermark", "watermark", "font", "font"]
    assert all((Path(project.root_path) / a.path).is_file() for a in artifacts)
    assert marks[1].placement is not None and marks[1].placement.anchor == "bottom_right"


def test_same_library_item_in_two_slots_gets_distinct_ids(app_db, project, app_data_dir):
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(lib), library_slot(lib)])
    marks = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.watermarks
    assert len(marks) == 2 and marks[0].id != marks[1].id
    assert len({m.id for m in marks}) == 2


def test_disabled_slots_are_kept_at_their_position(app_db, project, app_data_dir):
    from test_source_library import (
        inline_slot,
        insert_slot_preset,
        library_slot,
        make_library_watermark,
    )

    lib = make_library_watermark(app_db, app_data_dir)
    off_inline = inline_slot(mark_enabled=False)
    preset = insert_slot_preset(
        app_db,
        slots=[
            inline_slot(enabled=False),
            library_slot(lib, enabled=False),
            off_inline,  # slot on, watermark off
            library_slot(lib),
        ],
    )
    marks = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.watermarks
    assert [m.enabled for m in marks] == [False, False, False, True]
    assert [m.kind for m in marks] == ["text", "image", "text", "image"]


def test_a_legacy_preset_freezes_as_before(
    app_db, project, app_data_dir, make_preset, make_preset_asset
):
    asset = make_preset_asset(kind="watermark", content=b"synthetic-png", ext=".png")
    preset = make_preset(watermark_asset_id=asset.id)
    marks = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.watermarks
    assert len(marks) == 1 and marks[0].id != preset.render_spec_defaults.watermarks[0].id
    assert marks[0].enabled and marks[0].placement is None


def test_image_placeholder_rect_has_the_images_aspect_at_1080x1920(app_db, project, app_data_dir):
    from conftest import png_bytes
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir, image=png_bytes(size=(60, 20)))
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    (mark,) = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.watermarks
    width_px, height_px = mark.rect.width * 1080, mark.rect.height * 1920
    assert width_px == pytest.approx(0.2 * 1080)
    assert width_px / height_px == pytest.approx(3.0)


def test_free_placement_keeps_its_rect_and_has_no_placement(app_db, project, app_data_dir):
    from frameflow.domain.library import FreePlacement
    from frameflow.domain.types import NormalizedRect
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    rect = NormalizedRect(x=0.3, y=0.4, width=0.2, height=0.1)
    lib = make_library_watermark(app_db, app_data_dir, placement=FreePlacement(rect=rect))
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    (mark,) = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.watermarks
    assert mark.placement is None and mark.rect == rect


def test_library_style_keeps_the_presets_position_fields(app_db, project, app_data_dir):
    from frameflow.domain.render import RenderSpecValue, SubtitleStyle
    from test_source_library import insert_slot_preset, make_library_style

    style = make_library_style(app_db, app_data_dir, font=None)
    preset = insert_slot_preset(
        app_db,
        subtitle_style_id=style.id,
        render_spec_defaults=RenderSpecValue(
            subtitle_style=SubtitleStyle(
                alignment=8, margin_left_px=11, margin_right_px=12, margin_vertical_px=13
            )
        ),
    )
    merged = _freeze(app_db, project, app_data_dir, preset).render_spec_defaults.subtitle_style
    assert merged.font_size_px == 64 and merged.primary_color == "#FFFF00FF"
    assert (merged.alignment, merged.margin_left_px, merged.margin_right_px) == (8, 11, 12)
    assert merged.margin_vertical_px == 13 and merged.font_artifact_id is None


def test_library_revision_bump_between_prepare_and_commit_is_a_conflict(
    app_db, project, app_data_dir
):
    from frameflow.db.repositories.watermark_library import update_watermark_item
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        files = list(prepared.files)
        assert files and prepared.library_reads[0].revision == 1
        with app_db.transaction() as tx:
            update_watermark_item(tx, lib, expected_revision=1)
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)
    assert not any(f.exists() for f in files)


def test_library_style_revision_bump_is_a_conflict(app_db, project, app_data_dir):
    from frameflow.db.repositories.subtitle_style_library import update_style_item
    from test_source_library import insert_slot_preset, make_library_style

    style = make_library_style(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, subtitle_style_id=style.id)
    with (
        pytest.raises(RevisionConflict),
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        ) as prepared,
    ):
        with app_db.transaction() as tx:
            update_style_item(tx, style, expected_revision=1)
        with app_db.transaction() as tx:
            create_batch(tx, project=project, input_count=1, prepared=prepared)


def test_library_row_deleted_mid_copy_is_a_conflict(app_db, project, app_data_dir, monkeypatch):
    from frameflow.db.repositories.watermark_library import delete_watermark_item
    from frameflow.services import presets as presets_module
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    real = presets_module.copy_library_file

    def delete_then_copy(*args, **kwargs):
        with app_db.transaction() as tx:
            delete_watermark_item(tx, lib.id)
        (app_data_dir / lib.image_rel_path).unlink()
        return real(*args, **kwargs)

    monkeypatch.setattr(presets_module, "copy_library_file", delete_then_copy)
    with pytest.raises(RevisionConflict) as caught:
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        )
    assert caught.value.details["current_revision"] == preset.revision
    assert not (Path(project.root_path) / "assets").exists() or not list(
        (Path(project.root_path) / "assets").iterdir()
    )


def test_a_file_error_with_the_same_revision_keeps_the_original_error(
    app_db, project, app_data_dir
):
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    lib = make_library_watermark(app_db, app_data_dir)
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    (app_data_dir / lib.image_rel_path).write_bytes(b"changed on disk")
    with pytest.raises(PresetAssetCorrupt):
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        )


def test_a_library_file_path_outside_the_library_is_corrupt(app_db, project, app_data_dir):
    from frameflow.domain.hashing import sha256_bytes
    from test_source_library import insert_slot_preset, library_slot, make_library_watermark

    content = b"png-bytes"
    outside = app_data_dir / "presets" / "stolen.png"
    outside.write_bytes(content)
    lib = make_library_watermark(
        app_db,
        app_data_dir,
        image_rel_path="presets/stolen.png",
        image_sha256=sha256_bytes(content),
        image_size_bytes=len(content),
    )
    preset = insert_slot_preset(app_db, slots=[library_slot(lib)])
    with pytest.raises(PresetAssetCorrupt):
        prepare_preset_freeze(
            app_db, preset_id=preset.id, project=project, app_data_dir=app_data_dir
        )
