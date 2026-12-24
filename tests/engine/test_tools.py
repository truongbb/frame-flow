import shutil
import threading

import httpx
import pytest
from conftest import fake_script_bytes
from frameflow.db.repositories.tool_installs import get_active_tool_install, list_tool_installs
from frameflow.errors import (
    ToolChecksumMismatch,
    ToolRollbackUnavailable,
    ToolSmokeTestFailed,
    ToolUpdateFailed,
    ToolUpdateInProgress,
)
from frameflow.jobs.handlers import CancelToken
from frameflow.tools.releases import GitHubReleaseSource, parse_sha256sums
from frameflow.tools.update import handle_tool_update, rollback_ytdlp, tool_operation_lock
from frameflow.tools.ytdlp import install_baseline_ytdlp, ytdlp_asset_name
from media_helpers import plain_run


def run_argv(argv):
    return plain_run(argv, timeout_s=30)


def update_ctx(job_context, make_job):
    return job_context(
        make_job(kind="tool_update", project_id=None, source_video_id=None, state="queued")
    )


def test_baseline_installed_on_first_launch_and_not_reinstalled(
    app_db, ytdlp_tool, tmp_path, fake_ytdlp
):
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    shutil.copy(fake_ytdlp.script, bundled / ytdlp_asset_name())
    first = install_baseline_ytdlp(app_db, ytdlp_tool, bundled, run=run_argv)
    assert first.version == "2026.11.01" and first.is_active
    assert first.path == f"tools/yt-dlp/2026.11.01/{ytdlp_asset_name()}"
    assert ytdlp_tool.absolute_path(first).is_file()
    assert install_baseline_ytdlp(app_db, ytdlp_tool, bundled, run=run_argv) is None
    assert len(list_tool_installs(app_db.connection(), "yt-dlp")) == 1


def test_baseline_missing_or_broken_leaves_no_install(app_db, ytdlp_tool, tmp_path):
    assert install_baseline_ytdlp(app_db, ytdlp_tool, None, run=run_argv) is None
    empty = tmp_path / "empty"
    empty.mkdir()
    assert install_baseline_ytdlp(app_db, ytdlp_tool, empty, run=run_argv) is None
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / ytdlp_asset_name()).write_bytes(fake_script_bytes("x", version_output="garbage"))
    assert install_baseline_ytdlp(app_db, ytdlp_tool, broken, run=run_argv) is None
    assert list_tool_installs(app_db.connection(), "yt-dlp") == []


def test_update_installs_verified_release_and_keeps_previous(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    old = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    fake_release_source.publish(version="2026.12.01", binary=fake_script_bytes("2026.12.01"))
    out = handle_tool_update(
        update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
    )
    conn = app_db.connection()
    assert out.state == "completed"
    assert get_active_tool_install(conn, "yt-dlp").version == "2026.12.01"
    assert ytdlp_tool.absolute_path(old).exists()
    assert {i.version for i in list_tool_installs(conn, "yt-dlp")} == {"2026.11.01", "2026.12.01"}


def test_checksum_mismatch_keeps_active_version_and_installs_nothing(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    fake_release_source.publish(
        version="2026.12.01", binary=fake_script_bytes("2026.12.01"), sums="f" * 64
    )
    with pytest.raises(ToolChecksumMismatch):
        handle_tool_update(
            update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
        )
    conn = app_db.connection()
    assert get_active_tool_install(conn, "yt-dlp").version == "2026.11.01"
    assert not (ytdlp_tool.root / "2026.12.01").exists()
    assert len(list_tool_installs(conn, "yt-dlp")) == 1


def test_missing_checksum_entry_is_checksum_mismatch(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    fake_release_source.publish(
        version="2026.12.01", binary=fake_script_bytes("2026.12.01"), omit_sum=True
    )
    with pytest.raises(ToolChecksumMismatch):
        handle_tool_update(
            update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
        )


def test_smoke_test_failure_keeps_old_version(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    fake_release_source.publish(
        version="2026.12.01",
        binary=fake_script_bytes("2026.12.01", version_output="garbage"),
    )
    with pytest.raises(ToolSmokeTestFailed):
        handle_tool_update(
            update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
        )
    conn = app_db.connection()
    assert get_active_tool_install(conn, "yt-dlp").version == "2026.11.01"
    assert not (ytdlp_tool.root / "2026.12.01").exists()


def test_update_noop_when_already_latest(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    fake_release_source.publish(version="2026.11.01", binary=fake_script_bytes("2026.11.01"))
    out = handle_tool_update(
        update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
    )
    assert out.state == "completed" and fake_release_source.fetches == []
    assert len(list_tool_installs(app_db.connection(), "yt-dlp")) == 1


def test_update_rejects_path_like_version_tag(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job, app_data_dir
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    fake_release_source.publish(version="../../evil", binary=b"x")
    with pytest.raises(ToolUpdateFailed):
        handle_tool_update(
            update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
        )
    assert not (app_data_dir.parent / "evil").exists() and fake_release_source.fetches == []


def test_late_update_after_cancel_does_not_activate(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    from frameflow.errors import AttemptFenceRejected
    from frameflow.jobs.service import cancel_job

    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    fake_release_source.publish(version="2026.12.01", binary=fake_script_bytes("2026.12.01"))
    ctx = update_ctx(job_context, make_job)

    def cancel_before_smoke(argv):
        with app_db.transaction() as tx:
            cancel_job(tx, ctx.job.id)

    ctx.before_subprocess = cancel_before_smoke
    with pytest.raises(AttemptFenceRejected):
        handle_tool_update(ctx, tool=ytdlp_tool, releases=fake_release_source)
    assert get_active_tool_install(app_db.connection(), "yt-dlp").version == "2026.11.01"
    assert not (ytdlp_tool.root / "2026.12.01").exists()


def test_rollback_switches_to_previous_and_back(app_db, ytdlp_tool, fake_ytdlp, frozen_clock):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    frozen_clock.advance(1000)
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    assert rollback_ytdlp(app_db, ytdlp_tool, run=run_argv).version == "2026.11.01"
    assert get_active_tool_install(app_db.connection(), "yt-dlp").version == "2026.11.01"
    assert rollback_ytdlp(app_db, ytdlp_tool, run=run_argv).version == "2026.12.01"


def test_rollback_unavailable_without_previous(app_db, ytdlp_tool, fake_ytdlp):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir)
    with pytest.raises(ToolRollbackUnavailable):
        rollback_ytdlp(app_db, ytdlp_tool, run=run_argv)


def test_rollback_skips_previous_with_missing_or_modified_file(
    app_db, ytdlp_tool, fake_ytdlp, frozen_clock
):
    oldest = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.10.01")
    frozen_clock.advance(1000)
    modified = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    frozen_clock.advance(1000)
    newest = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    ytdlp_tool.absolute_path(modified).write_text("tampered")
    assert rollback_ytdlp(app_db, ytdlp_tool, run=run_argv).id == oldest.id
    # Now active is the oldest; the only other candidates are tampered or missing.
    ytdlp_tool.absolute_path(newest).unlink()
    with pytest.raises(ToolRollbackUnavailable):
        rollback_ytdlp(app_db, ytdlp_tool, run=run_argv)


def test_rollback_refused_while_update_job_queued(app_db, ytdlp_tool, fake_ytdlp, make_job):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    job = make_job(kind="tool_update", project_id=None, source_video_id=None, state="queued")
    with pytest.raises(ToolUpdateInProgress) as e:
        rollback_ytdlp(app_db, ytdlp_tool, run=run_argv)
    assert e.value.details == {"job_id": job.id}


def test_operation_lock_times_out_as_in_progress(app_data_dir):
    held = threading.Event()
    release = threading.Event()

    def hold():
        with tool_operation_lock(app_data_dir):
            held.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    try:
        with (
            pytest.raises(ToolUpdateInProgress),
            tool_operation_lock(app_data_dir, timeout_s=0.2),
        ):
            pass
    finally:
        release.set()
        t.join()


def _api(transport_handler):
    return GitHubReleaseSource(transport=httpx.MockTransport(transport_handler))


def test_github_release_source_parses_latest_and_follows_allowed_redirect(tmp_path):
    def handler(request):
        if request.url.host == "api.github.com":
            assert request.headers["user-agent"].startswith("FrameFlow/")
            return httpx.Response(
                200,
                json={
                    "tag_name": "2026.12.01",
                    "assets": [
                        {"name": "yt-dlp_macos", "browser_download_url": "https://github.com/a/b"}
                    ],
                },
            )
        if request.url.host == "github.com":
            return httpx.Response(
                302, headers={"location": "https://objects.githubusercontent.com/x"}
            )
        return httpx.Response(200, content=b"binary")

    src = _api(handler)
    rel = src.latest()
    assert rel.version == "2026.12.01" and rel.assets["yt-dlp_macos"] == "https://github.com/a/b"
    src.fetch("https://github.com/a/b", tmp_path / "out", cancel=CancelToken(), max_bytes=100)
    assert (tmp_path / "out").read_bytes() == b"binary"
    with pytest.raises(ToolUpdateFailed):
        src.fetch("https://github.com/a/b", tmp_path / "small", cancel=CancelToken(), max_bytes=3)
    assert not (tmp_path / "small").exists()


def test_github_release_source_rejects_foreign_redirect_and_http(tmp_path):
    def handler(request):
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    with pytest.raises(ToolUpdateFailed):
        _api(handler).fetch(
            "https://github.com/a/b", tmp_path / "o", cancel=CancelToken(), max_bytes=100
        )
    with pytest.raises(ToolUpdateFailed):
        _api(handler).fetch(
            "http://github.com/a/b", tmp_path / "o", cancel=CancelToken(), max_bytes=100
        )
    assert not (tmp_path / "o").exists()


def test_parse_sha256sums():
    text = f"{'a' * 64}  yt-dlp_macos\n{'B' * 64} *yt-dlp.exe\ngarbage line\n{'c' * 10}  short\n"
    assert parse_sha256sums(text) == {"yt-dlp_macos": "a" * 64, "yt-dlp.exe": "b" * 64}


def test_update_repairs_damaged_install_of_same_published_build(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    """Review r1: a missing/corrupted copy of the latest version is restored, not rejected."""
    binary = fake_script_bytes("2026.12.01")
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    damaged = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    ytdlp_tool.absolute_path(damaged).write_text("corrupted")
    fake_release_source.publish(version="2026.12.01", binary=binary)
    out = handle_tool_update(
        update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
    )
    conn = app_db.connection()
    assert out.state == "completed"
    assert ytdlp_tool.absolute_path(damaged).read_bytes() == binary
    assert get_active_tool_install(conn, "yt-dlp").id == damaged.id
    assert len(list_tool_installs(conn, "yt-dlp")) == 2


def test_update_rejects_conflicting_build_of_recorded_version(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    recorded = fake_ytdlp.install(
        app_db, ytdlp_tool.app_data_dir, version="2026.12.01", active=False
    )
    ytdlp_tool.absolute_path(recorded).write_text("corrupted")
    fake_release_source.publish(
        version="2026.12.01", binary=fake_script_bytes("2026.12.01") + b"\n# different build\n"
    )
    with pytest.raises(ToolUpdateFailed):
        handle_tool_update(
            update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
        )
    assert get_active_tool_install(app_db.connection(), "yt-dlp").version == "2026.11.01"


def test_tool_install_version_is_unique(app_db, ytdlp_tool, fake_ytdlp):
    """Review r2: the database rejects a second record for the same tool version."""
    import sqlite3

    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    with pytest.raises(sqlite3.IntegrityError):
        fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01", active=False)


def test_update_rechecks_same_version_record_under_the_lock(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job, monkeypatch
):
    """Review r2: a record registered concurrently (after the pre-lock lookup) is reused,
    and a conflicting concurrent build is rejected instead of duplicated."""
    from frameflow.tools import update as module

    binary = fake_script_bytes("2026.12.01")
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    fake_release_source.publish(version="2026.12.01", binary=binary)
    real_smoke = module._smoke

    def register_during_smoke(run, argv, expected):
        real_smoke(run, argv, expected)
        fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01", active=False)

    monkeypatch.setattr(module, "_smoke", register_during_smoke)
    out = handle_tool_update(
        update_ctx(job_context, make_job), tool=ytdlp_tool, releases=fake_release_source
    )
    conn = app_db.connection()
    assert out.state == "completed"
    assert [i.version for i in list_tool_installs(conn, "yt-dlp")].count("2026.12.01") == 1
    assert get_active_tool_install(conn, "yt-dlp").version == "2026.12.01"


def _version_job(app_db, job_context, make_job, version):
    from frameflow.db.repositories.job_inputs import set_job_input

    ctx = update_ctx(job_context, make_job)
    with app_db.transaction() as tx:
        set_job_input(tx, ctx.job.id, {"version": version})
    return ctx


def test_switching_to_an_installed_version_needs_no_network(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.10.01")
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    ctx = _version_job(app_db, job_context, make_job, "2026.10.01")
    out = handle_tool_update(ctx, tool=ytdlp_tool, releases=fake_release_source)
    assert out.state == "completed" and fake_release_source.fetches == []
    assert get_active_tool_install(app_db.connection(), "yt-dlp").version == "2026.10.01"


def test_switching_to_another_published_version_downloads_it(
    app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job
):
    fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.12.01")
    fake_release_source.publish(version="2026.09.05", binary=fake_script_bytes("2026.09.05"))
    ctx = _version_job(app_db, job_context, make_job, "2026.09.05")
    handle_tool_update(ctx, tool=ytdlp_tool, releases=fake_release_source)
    assert get_active_tool_install(app_db.connection(), "yt-dlp").version == "2026.09.05"


def test_github_release_source_lists_stable_releases_and_finds_one_by_tag():
    def item(tag, **extra):
        return {"tag_name": tag, "published_at": "2026-12-01T00:00:00Z", "assets": [], **extra}

    def handler(request):
        if request.url.path.endswith("/releases/tags/2026.09.05"):
            return httpx.Response(200, json=item("2026.09.05"))
        assert request.url.path.endswith("/releases")
        return httpx.Response(
            200, json=[item("2026.12.01"), item("2026.12.02", prerelease=True), {"x": 1}]
        )

    api = _api(handler)
    assert [r.version for r in api.recent()] == ["2026.12.01"]
    assert api.by_version("2026.09.05").published_at == "2026-12-01T00:00:00Z"
