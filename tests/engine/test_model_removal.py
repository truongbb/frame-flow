"""DELETE /models/{model_id}: refusals, file safety and reinstall."""

import dataclasses
import os
import sqlite3

import pytest
from extraction_fixtures import FAKE_CATALOG, install_fake_model
from frameflow.api.routes.tools import get_model_registry
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.errors import ModelNotInstalled
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    configure_local_resources,
)
from frameflow.media.models.catalog import F5_MODEL_ID, VIZIP_MODEL_ID
from frameflow.media.models.registry import ModelRegistry
from frameflow.services.model_removal import _set_aside, clean_staging
from test_source_phase import insert_run


@pytest.fixture
def lease():
    value = HeavyModelLease(release_memory=lambda: None, start_timers=False)
    configure_local_resources(LocalResourcePolicy(value))
    yield value
    configure_local_resources(None)


@pytest.fixture
def registry(app_db, fake_registry, lease):
    voices = [
        dataclasses.replace(FAKE_CATALOG[0], model_id=m, area="tts", default=False)
        for m in (F5_MODEL_ID, VIZIP_MODEL_ID)
    ]
    return ModelRegistry(fake_registry.models_dir, (*FAKE_CATALOG, *voices), db=app_db)


@pytest.fixture
def client(api_client, registry):
    api_client.app.dependency_overrides[get_model_registry] = lambda: registry
    yield api_client
    api_client.app.dependency_overrides.clear()


def refused(client, model_id):
    response = client.delete(f"/models/{model_id}")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "MODEL_IN_USE"
    return response.json()["details"]["reason"]


def give_input(app_db, job, value):
    with app_db.transaction() as tx:
        set_job_input(tx, job.id, value)


def test_remove_then_reinstall(client, registry, app_data_dir):
    for model_id in ("fake-asr-1", "fake-ocr-1"):
        install_fake_model(registry, model_id, app_data_dir=app_data_dir)
    pinned = registry.pin("fake-asr-1")
    response = client.delete("/models/fake-asr-1")
    assert response.status_code == 200, response.text
    assert (response.json()["model_id"], response.json()["status"]) == (
        "fake-asr-1",
        "not_installed",
    )
    assert not (registry.models_dir / "fake-asr-1").exists()
    assert list((registry.models_dir / ".staging").glob("removed-*")) == []
    assert registry.state("fake-ocr-1").status == "installed"
    assert client.delete("/models/fake-asr-1").status_code == 200  # idempotent

    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    assert registry.state("fake-asr-1").status == "installed"
    with pytest.raises(ModelNotInstalled):  # the new generation never stands in for the old one
        registry.require_pinned(pinned)


def test_unknown_model(client):
    assert client.delete("/models/nope").status_code == 404


def test_refused_while_installing(client):
    assert client.post("/models/fake-asr-1/install").status_code == 202
    assert refused(client, "fake-asr-1") == "installing"
    assert client.delete("/models/fake-ocr-1").status_code == 200


@pytest.mark.parametrize("state", ["queued", "running", "waiting_review"])
def test_refused_while_an_unresolved_job_may_use_it(
    client, registry, app_data_dir, make_job, state
):
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    make_job(kind="extract", state=state)
    assert refused(client, "fake-asr-1") == "job"
    assert registry.state("fake-asr-1").status == "installed"
    assert client.delete("/models/fake-sep-1").status_code == 200


def test_frozen_inputs_name_the_model(client, app_db, make_job):
    extract = make_job(kind="extract", state="queued")
    give_input(app_db, extract, {"resolved_input": {"models": {"ocr": {"model_id": "fake-ocr-1"}}}})
    assert refused(client, "fake-ocr-1") == "job"
    assert client.delete("/models/fake-asr-1").status_code == 200

    separate = make_job(kind="separate", state="queued")
    give_input(app_db, separate, {"request": {"model_id": None}})
    assert refused(client, "fake-sep-1") == "job"
    give_input(app_db, separate, {"resolved_input": {"model": None}})
    assert client.delete("/models/fake-sep-1").status_code == 200

    voice = make_job(kind="tts", state="queued")
    assert refused(client, F5_MODEL_ID) == "job"
    give_input(app_db, voice, {"voice_engine": "vizip"})
    assert refused(client, VIZIP_MODEL_ID) == "job"
    assert client.delete(f"/models/{F5_MODEL_ID}").status_code == 200


def test_chain_tail_counts_only_while_the_chain_is_alive(client, make_source_video, make_job):
    source = make_source_video(source_status="downloaded")
    tail = make_job(source_video_id=source.id, kind="tts")
    assert client.delete(f"/models/{F5_MODEL_ID}").status_code == 200
    make_job(source_video_id=source.id, kind="translate", state="queued", next_job_id=tail.id)
    assert refused(client, F5_MODEL_ID) == "job"


def test_refused_during_an_ai_run(client, app_context, make_source_video):
    insert_run(app_context, make_source_video(), "running")
    assert refused(client, "fake-ocr-1") == "ai_run"


def test_resident_voice_model_is_released_or_blocks(client, lease):
    closed = []
    name = f"f5:{F5_MODEL_ID}:{F5_MODEL_ID}/generations/g:cpu"
    with lease.use(name, object, close=closed.append):
        assert refused(client, F5_MODEL_ID) == "loaded"
        assert client.delete(f"/models/{VIZIP_MODEL_ID}").status_code == 200
    assert lease.resident == name and closed == []
    assert client.delete(f"/models/{F5_MODEL_ID}").status_code == 200
    assert lease.resident is None and len(closed) == 1


def test_a_cancelled_job_still_using_a_model_blocks(client, lease):
    with lease.exclusive("extraction"):
        assert refused(client, "fake-ocr-1") == "loaded"
        assert refused(client, "fake-asr-1") == "loaded"
        assert client.delete("/models/fake-sep-1").status_code == 200
    with lease.exclusive("separation"):
        assert refused(client, "fake-sep-1") == "loaded"
        assert client.delete("/models/fake-ocr-1").status_code == 200
    with lease.exclusive("ollama"):
        assert client.delete("/models/fake-asr-1").status_code == 200
    assert client.delete("/models/fake-sep-1").status_code == 200


def test_links_are_not_followed(client, registry, app_data_dir, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    (registry.models_dir / "fake-asr-1" / "link").symlink_to(outside, target_is_directory=True)
    (registry.models_dir / "fake-ocr-1").symlink_to(outside, target_is_directory=True)
    for model_id in ("fake-asr-1", "fake-ocr-1"):
        assert client.delete(f"/models/{model_id}").status_code == 200
        assert not (registry.models_dir / model_id).is_symlink()
        assert not (registry.models_dir / model_id).exists()
    assert (outside / "keep.txt").read_text() == "keep"


def test_files_that_cannot_be_moved_keep_the_model_installed(
    client, registry, app_data_dir, monkeypatch
):
    from frameflow.services import model_removal

    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)

    def locked(*_args, **_kwargs):
        raise PermissionError(13, "locked")

    monkeypatch.setattr(model_removal.os, "replace", locked)
    assert refused(client, "fake-asr-1") == "loaded"
    monkeypatch.undo()
    assert registry.state("fake-asr-1").status == "installed"
    assert client.delete("/models/fake-asr-1").json()["status"] == "not_installed"
    assert not (registry.models_dir / "fake-asr-1").exists()


def test_files_that_cannot_be_deleted_wait_in_staging(client, registry, app_data_dir, monkeypatch):
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)

    def locked(*_args, **_kwargs):
        raise PermissionError(13, "locked")

    monkeypatch.setattr("os.unlink", locked)
    response = client.delete("/models/fake-asr-1")
    monkeypatch.undo()
    assert response.status_code == 200 and response.json()["status"] == "not_installed"
    assert not (registry.models_dir / "fake-asr-1").exists()
    assert list((registry.models_dir / ".staging").glob("removed-*"))
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    assert registry.state("fake-asr-1").status == "installed"


def test_the_files_move_while_no_install_can_be_queued(client, registry, app_data_dir, monkeypatch):
    from frameflow.services import model_removal

    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    move, held = model_removal.os.replace, []

    def watched(source, target):
        held.append(registry.db.connection().in_transaction)
        move(source, target)

    monkeypatch.setattr(model_removal.os, "replace", watched)
    assert client.delete("/models/fake-asr-1").status_code == 200
    assert held == [True]


def test_a_failed_removal_puts_the_files_back(registry, app_data_dir):
    from frameflow.services import model_removal

    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    with registry.db.transaction() as tx:
        tx.conn.execute(
            "CREATE TRIGGER no_removal BEFORE DELETE ON model_activations"
            " BEGIN SELECT RAISE(ABORT, 'no'); END"
        )
    with pytest.raises(sqlite3.Error):
        model_removal.remove_model(registry, "fake-asr-1")
    assert registry.state("fake-asr-1").status == "installed"


def test_a_removal_cut_off_before_its_commit_is_undone_at_startup(
    registry, app_db, app_data_dir, monkeypatch
):
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    # The process dies after the files moved: neither the commit nor the rollback runs.
    _set_aside(registry.models_dir, "fake-asr-1")
    staging = registry.models_dir / ".staging"
    (staging / "half-download").mkdir()
    assert registry.state("fake-asr-1").status != "installed"

    def locked(*_args, **_kwargs):
        raise PermissionError(13, "locked")

    monkeypatch.setattr("os.replace", locked)
    clean_staging(registry.models_dir, app_db)
    monkeypatch.undo()
    assert [entry.name.partition(".")[0] for entry in staging.iterdir()] == ["removed-fake-asr-1"]

    replace, locked_during_move = os.replace, []

    def watched(source, target):
        locked_during_move.append(app_db.connection().in_transaction)
        replace(source, target)

    monkeypatch.setattr("os.replace", watched)
    clean_staging(registry.models_dir, app_db)
    assert locked_during_move == [True]
    assert registry.state("fake-asr-1").status == "installed"
    assert list(staging.iterdir()) == []


@pytest.mark.parametrize("newest_first", [True, False])
def test_only_the_active_generation_is_put_back(
    registry, app_db, app_data_dir, monkeypatch, newest_first
):
    for _removal in range(2):  # the first one's files could not be deleted
        install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
        _set_aside(registry.models_dir, "fake-asr-1")
    staging = registry.models_dir / ".staging"
    active = (
        registry.db.connection()
        .execute("SELECT generation_rel_path FROM model_activations WHERE model_id='fake-asr-1'")
        .fetchone()[0]
        .split("/", 1)[1]
    )
    listed = sorted(
        (entry for entry in staging.iterdir() if entry.name.startswith("removed-")),
        key=lambda entry: (entry / active).exists(),
        reverse=newest_first,
    )
    assert len(listed) == 2
    monkeypatch.setattr(type(staging), "iterdir", lambda _self: iter(listed))
    clean_staging(registry.models_dir, app_db)
    monkeypatch.undo()
    assert registry.state("fake-asr-1").status == "installed"
    assert not any(entry.exists() for entry in listed)


def test_startup_deletes_what_a_finished_or_superseded_removal_left(registry, app_db, app_data_dir):
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    _set_aside(registry.models_dir, "fake-asr-1")
    install_fake_model(registry, "fake-asr-1", app_data_dir=app_data_dir)
    other = registry.models_dir / ".staging" / "removed-fake-ocr-1.0"
    other.mkdir()
    (other / "weights").write_bytes(b"x")
    clean_staging(registry.models_dir, app_db)
    assert list((registry.models_dir / ".staging").iterdir()) == []
    assert registry.state("fake-asr-1").status == "installed"
    assert not (registry.models_dir / "fake-ocr-1").exists()
