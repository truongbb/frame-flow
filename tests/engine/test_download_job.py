import shutil
import sys
import threading
import time

import psutil
import pytest
from frameflow.db.repositories.artifacts import get_artifact, list_artifacts
from frameflow.db.repositories.extractions import get_extraction_config, upsert_extraction_config
from frameflow.db.repositories.source_credentials import get_source_credential
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobKind, Platform
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_file
from frameflow.errors import AttemptFenceRejected, DatabaseBusy
from frameflow.jobs.handlers import JobCancelled
from frameflow.jobs.service import cancel_job, create_job
from frameflow.media.sources.base import SourceInput, parse_source_input
from frameflow.media.sources.download_job import (
    _thumbnail_meets_quality,
    handle_download,
    jpeg_heavily_compressed,
    mark_interrupted_downloads,
)
from frameflow.media.sources.services import (
    register_source_handlers,
    scrub_credentials_hook,
    source_job_input_hash,
)
from PIL import Image

DOUYIN_COOKIES = b".douyin.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\tsess-value-abc123\n"


@pytest.fixture
def url_source(make_source_video):
    def make(value, **kw):
        ref = parse_source_input(SourceInput(kind="url", value=value))
        return make_source_video(
            platform=ref.platform,
            source_ref=ref.source_ref,
            platform_source_id=ref.platform_source_id,
            **kw,
        )

    return make


@pytest.fixture
def local_source(make_source_video, tmp_path):
    def make(path, copy_as=None, **kw):
        if copy_as is not None:
            dest = tmp_path / copy_as
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, dest)
            path = dest
        ref = parse_source_input(SourceInput(kind="file", value=str(path)))
        return make_source_video(platform="local", source_ref=ref.source_ref, **kw)

    return make


@pytest.fixture
def download_job(app_db):
    def make(source):
        with app_db.transaction() as tx:
            return create_job(
                tx,
                kind=JobKind.download,
                project_id=source.project_id,
                source_video_id=source.id,
                input_snapshot_hash=source_job_input_hash(JobKind.download, source),
            )

    return make


def test_source_job_input_hash_is_stable_and_kind_specific(make_source_video):
    s = make_source_video()
    assert source_job_input_hash(JobKind.download, s) == source_job_input_hash("download", s)
    assert source_job_input_hash(JobKind.download, s) != source_job_input_hash(JobKind.proxy, s)


def test_thumbnail_quality_gate_rejects_small_cover_without_upscaling(tmp_path):
    tiny = tmp_path / "cover.jpg"
    Image.new("RGB", (160, 90), "red").save(tiny)
    assert not _thumbnail_meets_quality(tiny, source_width=1920, source_height=1080)

    adequate = tmp_path / "adequate.jpg"
    Image.new("RGB", (1280, 720), "blue").save(adequate)
    assert _thumbnail_meets_quality(adequate, source_width=1920, source_height=1080)

    low_resolution_video = tmp_path / "small-video-cover.jpg"
    Image.new("RGB", (320, 240), "green").save(low_resolution_video)
    assert _thumbnail_meets_quality(low_resolution_video, source_width=320, source_height=240)

    truncated = tmp_path / "truncated.jpg"
    truncated.write_bytes(adequate.read_bytes()[:1024])
    assert not _thumbnail_meets_quality(truncated, source_width=1920, source_height=1080)


@pytest.mark.requires_ffmpeg
def test_local_download_registers_source_and_thumbnail_and_updates_facts(
    app_db, synthetic_media, source_services, job_context, local_source, download_job
):
    src = local_source(synthetic_media["h264_mp4"])
    with app_db.transaction() as tx:
        upsert_extraction_config(
            tx,
            ExtractionConfig(
                source_video_id=src.id, revision=1, source_hash=None, updated_at=tx.now_iso
            ),
            expected_revision=None,
        )
    ctx = job_context(download_job(src))
    out = handle_download(ctx, services=source_services)
    conn = app_db.connection()
    s = get_source_video(conn, src.id)
    gen = f"sources/{src.id}/generations/{ctx.attempt.id}"
    assert out.state == "completed" and s.source_status == "downloaded"
    assert s.source_path == f"{gen}/original.mp4" and s.thumbnail_path == f"{gen}/thumbnail.jpg"
    assert s.source_hash == sha256_file(synthetic_media["h264_mp4"])
    assert (s.width, s.height) == (320, 240) and abs(s.duration_ms - 2000) <= 50
    assert s.title == "clip" and s.frame_rate == pytest.approx(25.0)
    art = get_artifact(conn, out.output_artifact_id)
    assert art.kind == "source" and art.sha256 == s.source_hash
    assert get_extraction_config(conn, src.id).source_hash == s.source_hash
    thumbs = list_artifacts(conn, src.project_id, kind="thumbnail", source_video_id=src.id)
    assert len(thumbs) == 1 and thumbs[0].path == s.thumbnail_path


@pytest.mark.requires_ffmpeg
def test_already_downloaded_source_is_idempotent(
    app_db, synthetic_media, source_services, job_context, local_source, download_job
):
    src = local_source(synthetic_media["h264_mp4"])
    first = handle_download(job_context(download_job(src)), services=source_services)
    ctx = job_context(download_job(get_source_video(app_db.connection(), src.id)))
    second = handle_download(ctx, services=source_services)
    assert second.state == "completed" and second.output_artifact_id == first.output_artifact_id
    assert ctx.subprocess_calls == []
    assert len(list_artifacts(app_db.connection(), src.project_id, kind="source")) == 1


@pytest.mark.requires_ffmpeg
def test_missing_or_stale_download_retry_creates_new_immutable_generation(
    app_db, synthetic_media, source_services, job_context, local_source, download_job, project_root
):
    src = local_source(synthetic_media["h264_mp4"])
    handle_download(job_context(download_job(src)), services=source_services)
    s1 = get_source_video(app_db.connection(), src.id)
    (project_root / s1.source_path).unlink()
    ctx = job_context(download_job(s1))
    out = handle_download(ctx, services=source_services)
    s2 = get_source_video(app_db.connection(), src.id)
    assert out.state == "completed" and s2.source_path != s1.source_path
    assert ctx.attempt.id in s2.source_path and ctx.attempt.id in s2.thumbnail_path
    sources = list_artifacts(app_db.connection(), src.project_id, kind="source")
    assert {a.path for a in sources} == {s1.source_path, s2.source_path}


@pytest.mark.requires_ffmpeg
def test_bilibili_download_with_fake_ytdlp_sets_platform_id_and_title(
    app_db, synthetic_media, source_services, job_context, url_source, download_job, fake_ytdlp
):
    src = url_source("https://b23.tv/xYz123")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7", "title": "标题", "duration": 2}},
        download={"media": str(synthetic_media["mpeg4_mkv"])},
    )
    out = handle_download(job_context(download_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert out.state == "completed" and s.platform_source_id == "BV1GJ411x7h7"
    assert s.title == "标题" and s.source_path.endswith("/original.mkv")
    assert (s.width, s.height) == (640, 480)


@pytest.mark.requires_ffmpeg
def test_low_resolution_remote_cover_is_replaced_by_original_video_frame(
    app_db, synthetic_media, source_services, job_context, url_source, download_job,
    fake_ytdlp, tmp_path, project_root,
):
    cover = tmp_path / "tiny-cover.jpg"
    Image.new("RGB", (32, 24), "red").save(cover)
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7", "title": "Video", "duration": 2}},
        download={"media": str(synthetic_media["mpeg4_mkv"]), "thumbnail": str(cover)},
    )
    ctx = job_context(download_job(src))
    assert handle_download(ctx, services=source_services).state == "completed"
    source = get_source_video(app_db.connection(), src.id)
    with Image.open(project_root / source.thumbnail_path) as thumbnail:
        assert thumbnail.size == (640, 480)
    assert any("-frames:v" in argv for argv in ctx.subprocess_calls)


@pytest.mark.requires_ffmpeg
def test_a_local_check_timeout_is_not_a_network_error(
    app_db, synthetic_media, source_services, job_context, url_source, download_job, fake_ytdlp, monkeypatch
):
    import subprocess

    from frameflow.media.sources import download_job as module

    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7", "title": "Video", "duration": 2}},
        download={"media": str(synthetic_media["mpeg4_mkv"])},
    )

    def slow_probe(*args, **kwargs):
        raise subprocess.TimeoutExpired("ffprobe", 60)

    monkeypatch.setattr(module, "probe_media", slow_probe)
    outcome = handle_download(job_context(download_job(src)), services=source_services)
    assert (outcome.state, outcome.error_code) == ("failed", "MEDIA_PROBE_FAILED")


def test_source_title_is_saved_before_network_transfer_starts(
    app_db, fake_ytdlp, source_services, job_context, url_source, download_job
):
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7", "title": "Video title", "duration": 2}},
        download={"exit_code": 1, "stderr": "ERROR: connection timed out"},
    )
    ctx = job_context(download_job(src))
    observed = []

    def before(argv):
        if "-o" in argv:
            observed.append(get_source_video(app_db.connection(), src.id).title)

    ctx.before_subprocess = before
    out = handle_download(ctx, services=source_services)
    assert observed == ["Video title"]
    assert out.error_code == "SOURCE_NETWORK_ERROR"
    assert get_source_video(app_db.connection(), src.id).title == "Video title"


@pytest.mark.requires_ffmpeg
def test_cancel_between_inspect_and_download_downloads_nothing(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    url_source,
    download_job,
    fake_ytdlp,
    project_root,
):
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7"}},
        download={"media": str(synthetic_media["h264_mp4"])},
    )
    ctx = job_context(download_job(src))
    ctx.before_subprocess = lambda argv: ctx.cancel.cancel() if "-o" in argv else None
    with pytest.raises(JobCancelled):
        handle_download(ctx, services=source_services)
    assert get_source_video(app_db.connection(), src.id).source_status == "queued"
    assert not (project_root / "sources" / src.id).exists()
    assert all("-o" not in c["argv"] for c in fake_ytdlp.calls())


@pytest.mark.requires_ffmpeg
def test_cookie_file_deleted_when_job_cancelled_mid_download(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    url_source,
    download_job,
    fake_ytdlp,
    app_data_dir,
):
    source_services.credentials.import_cookies(Platform.douyin, DOUYIN_COOKIES)
    src = url_source("https://www.douyin.com/video/7301234567890123456")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "7301234567890123456"}},
        download={"media": str(synthetic_media["h264_mp4"]), "sleep_s": 30},
    )
    ctx = job_context(download_job(src))
    ctx.before_subprocess = lambda argv: (
        threading.Timer(1.0, ctx.cancel.cancel).start() if "-o" in argv else None
    )
    started = time.monotonic()
    with pytest.raises(JobCancelled):
        handle_download(ctx, services=source_services)
    assert time.monotonic() - started < 10
    assert list((app_data_dir / "tmp" / "credentials").iterdir()) == []
    script = str(fake_ytdlp.script)
    alive = [
        p for p in psutil.process_iter(["cmdline"]) if script in " ".join(p.info["cmdline"] or [])
    ]
    assert alive == []


@pytest.mark.requires_ffmpeg
def test_cookie_values_absent_from_logs_and_error_detail(
    app_db, source_services, job_context, url_source, download_job, fake_ytdlp, caplog
):
    source_services.credentials.import_cookies(Platform.douyin, DOUYIN_COOKIES)
    src = url_source("https://www.douyin.com/video/7301234567890123456")
    fake_ytdlp.scenario(
        src.source_ref,
        exit_code=1,
        echo_cookies_to_stderr=True,
        stderr="ERROR: [Douyin] 7301234567890123456: sess-value-abc123 Fresh cookies "
        "(not necessarily logged in) are needed",
    )
    out = handle_download(job_context(download_job(src)), services=source_services)
    assert out.state == "failed" and out.error_code == "SOURCE_AUTH_REQUIRED"
    assert "sess-value-abc123" not in caplog.text and "sess-value-abc123" not in (
        out.error_detail or ""
    )
    conn = app_db.connection()
    assert get_source_credential(conn, Platform.douyin).status == "failing"
    s = get_source_video(conn, src.id)
    assert s.source_status == "failed" and s.error_code == "SOURCE_AUTH_REQUIRED"


def test_short_link_duplicate_detected_after_inspect_without_downloading(
    app_db, source_services, job_context, url_source, download_job, fake_ytdlp
):
    existing = url_source("https://www.douyin.com/video/7301234567890123456")
    short = url_source("https://v.douyin.com/iRNBho6/")
    fake_ytdlp.scenario(short.source_ref, info={"id": "7301234567890123456"})
    out = handle_download(job_context(download_job(short)), services=source_services)
    s = get_source_video(app_db.connection(), short.id)
    assert out.error_code == "DUPLICATE_SOURCE" and s.source_status == "failed"
    assert s.duplicate_of_source_id == existing.id
    assert [("-o" in c["argv"]) for c in fake_ytdlp.calls()] == [False]


@pytest.mark.requires_ffmpeg
def test_duplicate_file_hash_detected_after_download(
    app_db, synthetic_media, source_services, job_context, local_source, download_job, project_root
):
    first = local_source(synthetic_media["h264_mp4"])
    handle_download(job_context(download_job(first)), services=source_services)
    second = local_source(synthetic_media["h264_mp4"], copy_as="other/copy.mp4")
    out = handle_download(job_context(download_job(second)), services=source_services)
    s = get_source_video(app_db.connection(), second.id)
    assert out.error_code == "DUPLICATE_SOURCE" and s.duplicate_of_source_id == first.id
    assert not (project_root / "sources" / second.id).exists()


@pytest.mark.requires_ffmpeg
def test_late_result_after_cancel_registers_nothing(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    local_source,
    download_job,
    project_root,
    monkeypatch,
):
    from frameflow.media.sources import download_job as module

    src = local_source(synthetic_media["h264_mp4"])
    ctx = job_context(download_job(src))
    real = module.place_project_file
    calls = {"n": 0}

    def place_then_cancel(*args, **kwargs):
        dest = real(*args, **kwargs)
        calls["n"] += 1
        if calls["n"] == 2:
            (ctx.work_dir / "download" / "leftover.part").write_bytes(b"leftover")
            with app_db.transaction() as tx:
                cancel_job(tx, ctx.job.id)
        return dest

    monkeypatch.setattr(module, "place_project_file", place_then_cancel)
    with pytest.raises(AttemptFenceRejected):
        handle_download(ctx, services=source_services)
    conn = app_db.connection()
    assert list_artifacts(conn, src.project_id, source_video_id=src.id) == []
    gen = project_root / "sources" / src.id / "generations" / ctx.attempt.id
    assert not (gen / "original.mp4").exists() and not (gen / "thumbnail.jpg").exists()
    assert not (ctx.work_dir / "download").exists()


@pytest.mark.requires_ffmpeg
def test_retry_after_unregistered_partial_file_replaces_it(
    app_db, synthetic_media, source_services, job_context, local_source, download_job, project_root
):
    src = local_source(synthetic_media["h264_mp4"])
    ctx = job_context(download_job(src))
    gen = project_root / "sources" / src.id / "generations" / ctx.attempt.id
    gen.mkdir(parents=True)
    (gen / "original.mp4").write_bytes(b"garbage from a crashed attempt")
    out = handle_download(ctx, services=source_services)
    assert out.state == "completed"
    assert sha256_file(gen / "original.mp4") == sha256_file(synthetic_media["h264_mp4"])


def test_unavailable_source_marks_source_failed_with_code(
    app_db, source_services, job_context, url_source, download_job, fake_ytdlp
):
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(src.source_ref, exit_code=1, stderr="ERROR: [BiliBili] BV1: 视频不见了")
    out = handle_download(job_context(download_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert out.state == "failed" and out.error_code == "SOURCE_UNAVAILABLE"
    assert s.source_status == "failed" and s.error_code == "SOURCE_UNAVAILABLE"


@pytest.mark.requires_ffmpeg
def test_failed_source_does_not_affect_sibling_in_same_batch(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    url_source,
    local_source,
    download_job,
    make_batch,
    fake_ytdlp,
):
    batch = make_batch(input_count=2)
    bad = url_source("https://www.bilibili.com/video/BV1GJ411x7h7", batch_id=batch.id)
    good = local_source(synthetic_media["h264_mp4"], batch_id=batch.id)
    fake_ytdlp.scenario(bad.source_ref, exit_code=1, stderr="ERROR: HTTP Error 404: Not Found")
    out_bad = handle_download(job_context(download_job(bad)), services=source_services)
    out_good = handle_download(job_context(download_job(good)), services=source_services)
    assert out_bad.state == "failed" and out_good.state == "completed"
    from frameflow.db.repositories.batches import get_batch

    b = get_batch(app_db.connection(), batch.id)
    assert (b.completed_count, b.failed_count, b.status, b.revision) == (0, 0, "created", 1)


def test_recovery_hook_marks_interrupted_downloads_failed(app_db, make_source_video):
    from types import SimpleNamespace

    a = make_source_video(source_status="downloading")
    b = make_source_video(source_status="downloaded")
    mark_interrupted_downloads(SimpleNamespace(db=app_db))  # type: ignore[arg-type]
    conn = app_db.connection()
    assert get_source_video(conn, a.id).source_status == "failed"
    assert get_source_video(conn, a.id).error_code == "SIDECAR_INTERRUPTED"
    assert get_source_video(conn, b.id).source_status == "downloaded"


def test_mark_interrupted_downloads_in_recovery_hooks_not_startup_hooks():
    from frameflow.api.app import STARTUP_HOOKS
    from frameflow.jobs.handlers import RECOVERY_HOOKS

    assert mark_interrupted_downloads in RECOVERY_HOOKS
    assert mark_interrupted_downloads not in STARTUP_HOOKS
    assert scrub_credentials_hook in RECOVERY_HOOKS and scrub_credentials_hook not in STARTUP_HOOKS
    assert RECOVERY_HOOKS.index(scrub_credentials_hook) < RECOVERY_HOOKS.index(
        mark_interrupted_downloads
    )


def test_second_start_does_not_scrub_live_cookie_file(sidecar_settings, app_data_dir):
    """Startup hooks of a second process (e.g. the CLI) leave a live cookie file alone."""
    from fastapi.testclient import TestClient
    from frameflow.api.app import create_app

    live = app_data_dir / "tmp" / "credentials" / "live-invocation.txt"
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("live cookie for a running download")
    # M5 now installs recovery: model the first live worker's OS lease.
    from frameflow.jobs.lock import WorkerLock

    held = WorkerLock(app_data_dir)
    held.acquire()
    try:
        with TestClient(create_app(sidecar_settings), client=("127.0.0.1", 50000)):
            pass
        assert live.read_text() == "live cookie for a running download"
    finally:
        held.release()


def test_startup_hooks_register_source_handlers(sidecar_settings):
    from fastapi.testclient import TestClient
    from frameflow.api.app import create_app
    from frameflow.jobs.handlers import clear_handlers, get_handler

    clear_handlers()
    with TestClient(create_app(sidecar_settings), client=("127.0.0.1", 50000)):
        for kind in (JobKind.download, JobKind.proxy, JobKind.tool_update):
            assert callable(get_handler(kind))


def test_register_source_handlers_binds_services(source_services):
    from frameflow.jobs.handlers import clear_handlers, get_handler

    clear_handlers()
    register_source_handlers(source_services)
    assert callable(get_handler(JobKind.download))


@pytest.mark.parametrize("damage", ["no_tool", "unreadable_cookies"])
def test_prerequisite_failures_persist_source_failure(
    app_db,
    source_services,
    job_context,
    url_source,
    download_job,
    fake_ytdlp,
    app_data_dir,
    keystore,
    damage,
):
    """Review r1: errors outside the source-failure family must not leave 'downloading'."""
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    if damage == "no_tool":
        app_db.connection().execute("UPDATE tool_installs SET is_active=0")
        expected = "TOOL_NOT_INSTALLED"
    else:
        source_services.credentials.import_cookies(
            Platform.bilibili,
            b".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess-value-abc123\n",
        )
        keystore.delete("source-cookies-key")
        expected = "CREDENTIAL_UNREADABLE"
    out = handle_download(job_context(download_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert out.state == "failed" and out.error_code == expected
    assert (s.source_status, s.error_code) == ("failed", expected)


def test_tool_timeout_persists_network_failure(
    app_db, source_services, job_context, url_source, download_job, fake_ytdlp, monkeypatch
):
    from frameflow.media.sources import ytdlp_adapter

    monkeypatch.setattr(ytdlp_adapter, "INSPECT_TIMEOUT_S", 0.5)
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(src.source_ref, sleep_s=10, info={"id": "BV1GJ411x7h7"})
    out = handle_download(job_context(download_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert out.error_code == "SOURCE_NETWORK_ERROR" and s.source_status == "failed"


def test_unexpected_error_marks_source_failed_and_reraises(
    app_db, source_services, job_context, url_source, download_job, monkeypatch
):
    from frameflow.media.sources import services as services_module

    def boom(platform, services):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(services_module, "adapter_for", boom)
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    with pytest.raises(RuntimeError):
        handle_download(job_context(download_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert (s.source_status, s.error_code) == ("failed", "INTERNAL_ERROR")


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("error", [JobCancelled, DatabaseBusy])
def test_failure_after_promotion_commit_keeps_registered_files(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    local_source,
    download_job,
    project_root,
    error,
):
    src = local_source(synthetic_media["h264_mp4"])
    ctx = job_context(download_job(src))
    real_progress = ctx.progress

    def fail_on_final_checkpoint(fraction, message):
        if message == "Source ready":
            raise error()
        return real_progress(fraction, message)

    ctx.progress = fail_on_final_checkpoint
    with pytest.raises(error):
        handle_download(ctx, services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert s.source_status == "downloaded"
    assert (project_root / s.source_path).is_file()
    assert (project_root / s.thumbnail_path).is_file()


@pytest.mark.requires_ffmpeg
def test_stale_cancelled_attempt_does_not_reset_a_newer_attempts_source_status(
    app_db,
    synthetic_media,
    source_services,
    job_context,
    url_source,
    download_job,
    fake_ytdlp,
):
    from frameflow.db.repositories.sources import update_source_video
    from frameflow.jobs.service import retry_job, start_attempt

    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7"}},
        download={"media": str(synthetic_media["h264_mp4"])},
    )
    ctx = job_context(download_job(src))

    def cancel_and_restart(argv):
        if "-o" not in argv:
            return
        with app_db.transaction() as tx:
            cancel_job(tx, ctx.job.id)
        with app_db.transaction() as tx:
            retry_job(tx, ctx.job.id, acknowledge_possible_charge=False)
            start_attempt(tx, ctx.job.id)
            update_source_video(tx, src.id, source_status="downloading", error_code=None)
        ctx.cancel.cancel()

    ctx.before_subprocess = cancel_and_restart
    with pytest.raises(JobCancelled):
        handle_download(ctx, services=source_services)
    assert get_source_video(app_db.connection(), src.id).source_status == "downloading"


@pytest.mark.requires_ffmpeg
def test_small_cover_is_kept_when_the_video_gives_no_frame(
    app_db, synthetic_media, source_services, job_context, url_source, download_job,
    fake_ytdlp, tmp_path, project_root, monkeypatch,
):
    cover = tmp_path / "tiny-cover.jpg"
    Image.new("RGB", (32, 24), "red").save(cover)
    src = url_source("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        src.source_ref,
        inspect={"info": {"id": "BV1GJ411x7h7", "title": "Video", "duration": 2}},
        download={"media": str(synthetic_media["mpeg4_mkv"]), "thumbnail": str(cover)},
    )
    # As FFmpeg does when the video stream ends before the frame's time.
    monkeypatch.setattr(
        "frameflow.media.sources.download_job._thumbnail_argv",
        lambda *a, **k: [sys.executable, "-c", ""],
    )
    ctx = job_context(download_job(src))
    assert handle_download(ctx, services=source_services).state == "completed"
    source = get_source_video(app_db.connection(), src.id)
    with Image.open(project_root / source.thumbnail_path) as thumbnail:
        assert thumbnail.size == (32, 24)


def test_thumbnail_quality_gate_rejects_full_size_but_blocky_cover(tmp_path):
    from PIL import Image

    blocky, fine, png = tmp_path / "blocky.jpg", tmp_path / "fine.jpg", tmp_path / "c.png"
    Image.new("RGB", (1080, 1440), "gray").save(blocky, quality=1)
    Image.new("RGB", (1080, 1440), "gray").save(fine, quality=75)
    Image.new("RGB", (1080, 1440), "gray").save(png)
    assert jpeg_heavily_compressed(blocky) and not jpeg_heavily_compressed(fine)
    assert not jpeg_heavily_compressed(png) and not jpeg_heavily_compressed(tmp_path / "none.jpg")
    assert not _thumbnail_meets_quality(blocky, source_width=720, source_height=1280)
    assert _thumbnail_meets_quality(fine, source_width=720, source_height=1280)
