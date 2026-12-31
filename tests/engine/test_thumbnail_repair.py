from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event

import pytest
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.jobs.handlers import CancelToken
from frameflow.media.sources import thumbnail_repair
from frameflow.services import project_folder
from PIL import Image


def _image(width, height, quality=75):
    data = BytesIO()
    Image.new("RGB", (width, height), "red").save(data, format="JPEG", quality=quality)
    return data.getvalue()


@pytest.fixture
def old_thumbnail_source(app_db, make_source_video, make_artifact, synthetic_media):
    def make(width=32, height=24, quality=75, current_profile=False):
        source = make_source_video(source_status="downloaded", width=640, height=480, duration_ms=2000)
        original = make_artifact(
            kind="source", rel_path=f"sources/{source.id}/original.mkv",
            content=synthetic_media["mpeg4_mkv"].read_bytes(), source_video_id=source.id,
        )
        thumbnail = make_artifact(
            kind="thumbnail", rel_path=f"sources/{source.id}/thumbnail.jpg",
            content=_image(width, height, quality), source_video_id=source.id,
        )
        if current_profile:
            from frameflow.domain.hashing import sha256_json
            from frameflow.media.sources.download_job import THUMBNAIL_PROFILE

            with app_db.transaction() as tx:
                tx.conn.execute(
                    "UPDATE artifacts SET producer_config_hash=? WHERE id=?",
                    (sha256_json(THUMBNAIL_PROFILE), thumbnail.id),
                )
        with app_db.transaction() as tx:
            return update_source_video(
                tx, source.id, source_path=original.path, source_hash=original.sha256,
                thumbnail_path=thumbnail.path,
            )
    return make


@pytest.mark.requires_ffmpeg
def test_repairs_old_tiny_thumbnail_as_new_artifact_only(
    app_context, app_db, project_root, old_thumbnail_source,
):
    source = old_thumbnail_source()
    old_bytes = (project_root / source.thumbnail_path).read_bytes()
    assert thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())
    repaired = get_source_video(app_db.connection(), source.id)
    assert repaired.thumbnail_path != source.thumbnail_path
    assert repaired.source_path == source.source_path and repaired.source_hash == source.source_hash
    assert repaired.editor_revision == source.editor_revision
    assert (project_root / source.thumbnail_path).read_bytes() == old_bytes
    with Image.open(project_root / repaired.thumbnail_path) as image:
        assert image.size == (640, 480)
    assert len(list_artifacts(app_db.connection(), source.project_id, kind="thumbnail")) == 2
    assert not thumbnail_repair.repair_thumbnail(app_context, repaired, CancelToken())


@pytest.mark.requires_ffmpeg
def test_does_not_replace_a_larger_existing_cover(app_context, old_thumbnail_source):
    source = old_thumbnail_source(1280, 960)
    assert not thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())


@pytest.mark.requires_ffmpeg
def test_repair_is_fenced_against_new_thumbnail_pointer(
    app_context, app_db, old_thumbnail_source, monkeypatch,
):
    source = old_thumbnail_source()
    real_run = thumbnail_repair.run_cancellable_subprocess
    def run(argv, **kwargs):
        result = real_run(argv, **kwargs)
        if "-frames:v" in argv:
            with app_db.transaction() as tx:
                update_source_video(tx, source.id, thumbnail_path="sources/newer.jpg")
        return result
    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", run)
    assert not thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())
    assert get_source_video(app_db.connection(), source.id).thumbnail_path == "sources/newer.jpg"
    assert len(list_artifacts(app_db.connection(), source.project_id, kind="thumbnail")) == 1


def test_background_queue_deduplicates_repeated_list_polls(app_context, make_source_video, monkeypatch):
    entered, release = Event(), Event()
    calls = []
    def repair(ctx, source, cancel):
        calls.append(source.id)
        entered.set()
        release.wait(3)
    monkeypatch.setattr(thumbnail_repair, "repair_thumbnail", repair)
    source = make_source_video(source_status="downloaded", thumbnail_path="sources/old.jpg")
    worker = thumbnail_repair.ThumbnailRepairs(app_context)
    try:
        for _ in range(5):
            worker.enqueue(source)
        assert entered.wait(3)
        assert worker.queue.qsize() == 0 and calls == [source.id]
    finally:
        worker.cancel.cancel()
        release.set()
        worker.thread.join(timeout=3)


@pytest.mark.requires_ffmpeg
def test_repair_leaves_no_scratch_files(app_context, project_root, old_thumbnail_source):
    source = old_thumbnail_source()
    assert thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())
    folder = project_root / "sources" / source.id / "thumbnails"
    assert [p.suffix for p in folder.iterdir()] == [".jpg"]
    assert not (project_root / "work" / "thumbnail-repairs").exists()
    assert list(thumbnail_repair._scratch_root(app_context).iterdir()) == []


def _no_subprocess(*args, **kwargs):
    raise AssertionError("FFmpeg must not run")


def test_a_cover_larger_on_one_side_is_kept_without_running_ffmpeg(
    app_context, old_thumbnail_source, monkeypatch
):
    source = old_thumbnail_source(300, 900)
    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", _no_subprocess)
    assert not thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())


@pytest.mark.parametrize("state", ["moving", "missing"])
def test_unavailable_project_folder_is_untouched_and_tried_again_later(
    app_context, project_root, old_thumbnail_source, monkeypatch, state
):
    source = old_thumbnail_source()
    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", _no_subprocess)
    if state == "moving":
        monkeypatch.setattr(thumbnail_repair, "is_moving", lambda project_id: True)
    else:
        monkeypatch.setattr(thumbnail_repair, "root_available", lambda project: False)
    calls = []
    real = thumbnail_repair.repair_thumbnail

    def repair(*args):
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(thumbnail_repair, "repair_thumbnail", repair)
    before = sorted(project_root.rglob("*"))
    repairs = thumbnail_repair.ThumbnailRepairs(app_context)
    try:
        for expected in (1, 2):  # the next poll looks again
            repairs.enqueue(source)
            repairs.queue.join()
            assert len(calls) == expected
    finally:
        repairs.cancel.cancel()
        repairs.thread.join(timeout=3)
    assert sorted(project_root.rglob("*")) == before


@pytest.mark.requires_ffmpeg
def test_a_move_that_starts_during_the_repair_wins(app_context, app_db, old_thumbnail_source, monkeypatch):
    source = old_thumbnail_source()
    real_run = thumbnail_repair.run_cancellable_subprocess

    def run(argv, **kwargs):
        monkeypatch.setattr(thumbnail_repair, "is_moving", lambda project_id: True)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", run)
    with pytest.raises(thumbnail_repair.ProjectFolderUnavailable):
        thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())
    assert get_source_video(app_db.connection(), source.id).thumbnail_path == source.thumbnail_path




@pytest.mark.requires_ffmpeg
def test_move_waits_until_repair_closes_the_source(
    app_context, app_db, project_root, old_thumbnail_source, tmp_path, monkeypatch,
):
    source = old_thumbnail_source()
    destination = tmp_path / "destination"
    destination.mkdir()
    opened, moving, closed = Event(), Event(), Event()
    same_device = project_folder._same_device
    rename = project_folder.os.rename

    def move_started(*args):
        moving.set()
        return same_device(*args)

    def rename_after_close(source_path, target_path):
        if source_path == project_root:
            assert closed.is_set()
        return rename(source_path, target_path)

    def probe(argv, *, cancel, **kwargs):
        try:
            with (project_root / source.source_path).open("rb"):
                opened.set()
                assert moving.wait(3)
                cancel.raise_if_cancelled()
                pytest.fail("The repair must stop for the move")
        finally:
            closed.set()

    monkeypatch.setattr(project_folder, "_same_device", move_started)
    monkeypatch.setattr(project_folder.os, "rename", rename_after_close)
    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", probe)
    with ThreadPoolExecutor() as pool:
        repair = pool.submit(thumbnail_repair.repair_thumbnail, app_context, source, CancelToken())
        assert opened.wait(3)
        result = project_folder.move_project_folder(
            app_db, project_id=source.project_id, destination=destination,
            app_data_dir=app_context.settings.app_data_dir,
        )
        with pytest.raises(thumbnail_repair.ProjectFolderUnavailable):
            repair.result(timeout=3)
    root = destination / project_root.name
    assert result.project.root_path == str(root)
    assert (root / source.source_path).is_file()
    assert (root / source.thumbnail_path).is_file()


def test_a_request_after_shutdown_starts_no_new_thread(app_context, make_source_video, monkeypatch):
    calls = []
    monkeypatch.setattr(thumbnail_repair, "repair_thumbnail", lambda *a: calls.append(1))
    monkeypatch.setattr(app_context, "worker_lock", object())
    first = make_source_video(source_status="downloaded", thumbnail_path="sources/a.jpg")
    late = make_source_video(source_status="downloaded", thumbnail_path="sources/b.jpg")
    thumbnail_repair.enqueue_thumbnail_repair(app_context, first)
    repairs = app_context.thumbnail_repairs
    repairs.queue.join()
    thumbnail_repair.stop_thumbnail_repairs(app_context)
    assert not repairs.thread.is_alive()
    thumbnail_repair.enqueue_thumbnail_repair(app_context, late)
    assert app_context.thumbnail_repairs is repairs and calls == [1]


@pytest.mark.requires_ffmpeg
def test_a_blocky_full_size_cover_is_replaced_even_with_the_current_profile(
    app_context, app_db, project_root, old_thumbnail_source,
):
    source = old_thumbnail_source(1280, 960, quality=1, current_profile=True)
    assert thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())
    repaired = get_source_video(app_db.connection(), source.id)
    with Image.open(project_root / repaired.thumbnail_path) as image:
        assert image.size == (640, 480)
    assert not thumbnail_repair.repair_thumbnail(app_context, repaired, CancelToken())


def test_a_good_cover_with_the_current_profile_is_left_without_ffmpeg(
    app_context, old_thumbnail_source, monkeypatch,
):
    source = old_thumbnail_source(1280, 960, current_profile=True)
    monkeypatch.setattr(thumbnail_repair, "run_cancellable_subprocess", _no_subprocess)
    assert not thumbnail_repair.repair_thumbnail(app_context, source, CancelToken())


@pytest.mark.requires_ffmpeg
def test_forced_regeneration_replaces_a_good_larger_cover(
    app_context, app_db, project_root, old_thumbnail_source,
):
    source = old_thumbnail_source(1280, 960, current_profile=True)
    assert thumbnail_repair.repair_thumbnail(app_context, source, CancelToken(), force=True)
    repaired = get_source_video(app_db.connection(), source.id)
    assert repaired.thumbnail_path != source.thumbnail_path


@pytest.mark.requires_ffmpeg
def test_regenerate_thumbnail_route(api_client, app_db, old_thumbnail_source):
    source = old_thumbnail_source(1280, 960, current_profile=True)
    headers = {"X-FrameFlow-Project": source.project_id}
    r = api_client.post(f"/sources/{source.id}/thumbnail/regenerate", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["thumbnail_artifact_id"]
    assert get_source_video(app_db.connection(), source.id).thumbnail_path != source.thumbnail_path
    missing = api_client.post(
        "/sources/00000000-0000-4000-8000-000000000000/thumbnail/regenerate", headers=headers
    )
    assert missing.status_code == 404


def test_regenerate_retries_once_when_the_background_repair_wins(
    app_context, app_db, old_thumbnail_source, monkeypatch,
):
    source = old_thumbnail_source(1280, 960, current_profile=True)
    calls = []

    def repair(ctx, expected, cancel, *, force=False):
        calls.append(expected.thumbnail_path)
        if len(calls) == 1:  # the background repair publishes first: the pointer fence rejects us
            with app_db.transaction() as tx:
                update_source_video(tx, source.id, thumbnail_path=f"sources/{source.id}/bg.jpg")
            return False
        return True

    monkeypatch.setattr(thumbnail_repair, "repair_thumbnail", repair)
    assert thumbnail_repair.regenerate_thumbnail(app_context, source.id, source.project_id)
    assert calls == [source.thumbnail_path, f"sources/{source.id}/bg.jpg"]


def test_regenerate_route_reports_a_timeout_as_a_media_failure(
    api_client, old_thumbnail_source, monkeypatch,
):
    import subprocess

    source = old_thumbnail_source(1280, 960, current_profile=True)

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired("ffmpeg", 120)

    monkeypatch.setattr(thumbnail_repair, "repair_thumbnail", slow)
    r = api_client.post(
        f"/sources/{source.id}/thumbnail/regenerate", headers={"X-FrameFlow-Project": source.project_id}
    )
    assert r.status_code == 500 and r.json()["code"] == "MEDIA_TRANSCODE_FAILED"


def test_regenerate_route_refuses_without_the_worker_lock(api_client, app_context, old_thumbnail_source):
    source = old_thumbnail_source(1280, 960, current_profile=True)
    app_context.worker_lock = None
    r = api_client.post(
        f"/sources/{source.id}/thumbnail/regenerate", headers={"X-FrameFlow-Project": source.project_id}
    )
    assert r.status_code == 409 and r.json()["code"] == "PROJECT_BUSY"
