"""Isolated VieNeu runtime: package dir, marker, install, and the Models install hook."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from extraction_fixtures import FAKE_CATALOG, FakeDownloader, make_handler_ctx
from frameflow.config import SidecarSettings
from frameflow.domain.hashing import sha256_file
from frameflow.errors import ConfigInvalid, ModelDiskSpaceLow, ModelDownloadFailed
from frameflow.jobs.handlers import CancelToken, HandlerOutcome, JobCancelled
from frameflow.jobs.service import cancel_job
from frameflow.media.models import install as install_module
from frameflow.media.models.handler import ModelInstallHandler, enqueue_model_install
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.tts_local import vieneu_runtime
from frameflow.media.tts_local.vieneu_runtime import (
    VIENEU_LOCK_NAME,
    ensure_vieneu_runtime,
    install_vieneu_runtime,
    vieneu_lock_path,
    vieneu_packages_dir,
    vieneu_runtime_installed,
)

PY = Path("/opt/fake/python3")
FAILED = "VieNeu-TTS libraries could not be installed. Retry from Models."
UNSUPPORTED = "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows"


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    monkeypatch.setattr(install_module, "free_disk_bytes", lambda p: 1 << 40)


def write_lock(tmp_path: Path, body: str = "vieneu==3.9.0 --hash=sha256:" + "a" * 64) -> Path:
    lock = tmp_path / "isolated" / VIENEU_LOCK_NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(body + "\n")
    return lock


def target_of(argv: list[str]) -> Path:
    return Path(argv[argv.index("--target") + 1])


def fake_pip(payload: str, seen: list[list[str]] | None = None):
    def run(argv: list[str]) -> None:
        if seen is not None:
            seen.append(argv)
        target = target_of(argv)
        # The marker is written only after pip succeeded.
        assert not (target / ".installed.json").exists()
        (target / "vieneu").mkdir(parents=True)
        (target / "vieneu" / "__init__.py").write_text(payload)

    return run


def install_ok(app_data: Path, lock: Path, payload: str = "old") -> None:
    install_vieneu_runtime(app_data, lock, PY, run=fake_pip(payload))


def test_runtime_install_writes_marker_last_and_swaps(tmp_path):
    app_data = tmp_path / "app"
    lock = write_lock(tmp_path)
    seen: list[list[str]] = []
    install_vieneu_runtime(app_data, lock, PY, run=fake_pip("first", seen))

    final = vieneu_packages_dir(app_data)
    assert final == app_data / "runtimes" / "vieneu"
    assert (final / "vieneu" / "__init__.py").read_text() == "first"
    marker = json.loads((final / ".installed.json").read_text())
    assert marker == {"version": 1, "lock_sha256": sha256_file(lock)}
    assert vieneu_runtime_installed(app_data, lock)
    argv = seen[0]
    assert argv[0] == str(PY) and "--require-hashes" in argv and "--no-deps" in argv
    assert "--upgrade" not in argv
    assert target_of(argv) == app_data / "runtimes" / ".vieneu-staging"
    assert argv[argv.index("-r") + 1] == str(lock)
    assert not (app_data / "runtimes" / ".vieneu-staging").exists()

    # A reinstall replaces the whole folder; nothing of the old install or the aside copy remains.
    (final / "stale.py").write_text("x")
    install_vieneu_runtime(app_data, lock, PY, run=fake_pip("second"))
    assert (final / "vieneu" / "__init__.py").read_text() == "second"
    assert not (final / "stale.py").exists()
    assert sorted(p.name for p in (app_data / "runtimes").iterdir()) == ["vieneu"]


def test_failed_runtime_install_removes_staging_and_keeps_previous(tmp_path):
    lock = write_lock(tmp_path)
    install_ok(tmp_path, lock)  # previous complete install

    def boom(argv: list[str]) -> None:
        (target_of(argv) / "half").mkdir(parents=True)
        raise RuntimeError("pip exited 1")

    with pytest.raises(ModelDownloadFailed) as e:
        install_vieneu_runtime(tmp_path, lock, PY, run=boom)
    assert str(e.value) == f"{FAILED} pip exited 1"
    assert e.value.retryable is True
    assert not (tmp_path / "runtimes/.vieneu-staging").exists()
    assert vieneu_runtime_installed(tmp_path, lock)
    assert (vieneu_packages_dir(tmp_path) / "vieneu" / "__init__.py").read_text() == "old"


def test_failed_first_install_leaves_no_folder(tmp_path):
    lock = write_lock(tmp_path)

    def boom(argv: list[str]) -> None:
        (target_of(argv) / "partial.py").write_text("x")
        raise OSError("disk full")

    with pytest.raises(ModelDownloadFailed):
        install_vieneu_runtime(tmp_path, lock, PY, run=boom)
    assert sorted(p.name for p in (tmp_path / "runtimes").iterdir()) == []
    assert not vieneu_runtime_installed(tmp_path, lock)
    # Retry works from the same state.
    install_ok(tmp_path, lock, "retry")
    assert vieneu_runtime_installed(tmp_path, lock)


def test_leftover_staging_from_a_crash_is_removed_first(tmp_path):
    lock = write_lock(tmp_path)
    staging = tmp_path / "runtimes" / ".vieneu-staging"
    (staging / "junk").mkdir(parents=True)
    install_ok(tmp_path, lock, "fresh")
    assert not staging.exists()
    assert not (vieneu_packages_dir(tmp_path) / "junk").exists()


def test_cancelled_install_propagates_cancel_and_cleans_staging(tmp_path):
    lock = write_lock(tmp_path)
    install_ok(tmp_path, lock)

    def cancelled(argv: list[str]) -> None:
        (target_of(argv) / "half").mkdir(parents=True)
        raise JobCancelled()

    with pytest.raises(JobCancelled):
        install_vieneu_runtime(tmp_path, lock, PY, run=cancelled)
    assert not (tmp_path / "runtimes/.vieneu-staging").exists()
    assert vieneu_runtime_installed(tmp_path, lock)


def test_changed_lock_marks_runtime_not_installed(tmp_path):
    lock = write_lock(tmp_path)
    assert not vieneu_runtime_installed(tmp_path, lock)  # nothing installed yet
    install_ok(tmp_path, lock)
    assert vieneu_runtime_installed(tmp_path, lock)
    write_lock(tmp_path, "vieneu==3.9.1 --hash=sha256:" + "b" * 64)
    assert not vieneu_runtime_installed(tmp_path, lock)
    assert not vieneu_runtime_installed(tmp_path, None)
    (vieneu_packages_dir(tmp_path) / ".installed.json").write_text("{not json")
    assert not vieneu_runtime_installed(tmp_path, lock)


def test_settings_isolated_runtime_dir_from_env_and_lock_path(tmp_path, monkeypatch):
    app = tmp_path / "app"
    base = SidecarSettings(app_data_dir=app, api_token="t" * 43, allowed_origins=())
    assert base.isolated_runtime_dir is None
    assert vieneu_lock_path(base) is None
    with pytest.raises(ConfigInvalid):
        SidecarSettings(
            app_data_dir=app,
            api_token="t" * 43,
            allowed_origins=(),
            isolated_runtime_dir=Path("relative/isolated"),
        )
    isolated = tmp_path / "isolated"
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", "t" * 43)
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(app))
    monkeypatch.setenv("FRAMEFLOW_ISOLATED_RUNTIME_DIR", str(isolated))
    settings = SidecarSettings.from_env()
    assert settings.isolated_runtime_dir == isolated
    assert vieneu_lock_path(settings) is None  # folder exists in no bundle yet
    lock = write_lock(tmp_path)
    assert vieneu_lock_path(settings) == lock


def settings_with_lock(tmp_path: Path) -> tuple[SidecarSettings, Path]:
    lock = write_lock(tmp_path)
    settings = SidecarSettings(
        app_data_dir=tmp_path / "app",
        api_token="t" * 43,
        allowed_origins=(),
        isolated_runtime_dir=lock.parent,
    )
    return settings, lock


def test_ensure_refuses_unsupported_platform_or_missing_lock(tmp_path, monkeypatch):
    settings, lock = settings_with_lock(tmp_path)
    spawned = []
    monkeypatch.setattr(
        vieneu_runtime, "run_cancellable_subprocess", lambda *a, **kw: spawned.append(a)
    )
    monkeypatch.setattr(vieneu_runtime, "platform_supported", lambda: False)
    with pytest.raises(ModelDownloadFailed) as e:
        ensure_vieneu_runtime(settings, CancelToken())
    assert str(e.value) == UNSUPPORTED
    monkeypatch.setattr(vieneu_runtime, "platform_supported", lambda: True)
    lock.unlink()
    with pytest.raises(ModelDownloadFailed) as e:
        ensure_vieneu_runtime(settings, CancelToken())
    assert str(e.value) == vieneu_runtime.MISSING_LOCK
    assert spawned == []


def test_ensure_installs_with_sys_executable_then_skips(tmp_path, monkeypatch):
    settings, lock = settings_with_lock(tmp_path)
    monkeypatch.setattr(vieneu_runtime, "platform_supported", lambda: True)
    monkeypatch.setattr(sys, "executable", "/opt/app/python3")
    calls = []
    token = CancelToken()

    def fake_run(argv, *, cancel, **kwargs):
        calls.append(argv)
        assert cancel is token
        assert kwargs["env"]["PIP_CONFIG_FILE"] == "/dev/null"
        (target_of(argv) / "vieneu").mkdir(parents=True)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(vieneu_runtime, "run_cancellable_subprocess", fake_run)
    ensure_vieneu_runtime(settings, token)
    assert calls[0][:3] == ["/opt/app/python3", "-I", "-m"]
    assert vieneu_runtime_installed(settings.app_data_dir, lock)
    ensure_vieneu_runtime(settings, token)
    assert len(calls) == 1  # already installed: no second pip run


def test_ensure_reports_pip_failure_as_retryable_install_error(tmp_path, monkeypatch):
    settings, lock = settings_with_lock(tmp_path)
    monkeypatch.setattr(vieneu_runtime, "platform_supported", lambda: True)
    monkeypatch.setattr(
        vieneu_runtime,
        "run_cancellable_subprocess",
        lambda argv, **kw: subprocess.CompletedProcess(
            argv, 1, b"", b"Collecting vieneu\r\nERROR: hash mismatch\r\n[notice] upgrade pip\r\n"
        ),
    )
    with pytest.raises(ModelDownloadFailed) as e:
        ensure_vieneu_runtime(settings, CancelToken())
    assert str(e.value) == f"{FAILED} ERROR: hash mismatch"
    assert "hash mismatch" in str(e.value.__cause__)
    assert not vieneu_runtime_installed(settings.app_data_dir, lock)
    assert not (settings.app_data_dir / "runtimes" / ".vieneu-staging").exists()


def test_install_waits_for_antivirus_to_release_the_new_folder(tmp_path, monkeypatch):
    lock = write_lock(tmp_path)
    install_ok(tmp_path, lock)
    rename, slept, refusals = Path.rename, [], [2]

    def busy_rename(self, target):
        if self.name == ".vieneu-staging" and refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "Access is denied")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", busy_rename)
    monkeypatch.setattr(vieneu_runtime.time, "sleep", slept.append)
    install_ok(tmp_path, lock, "new")
    assert len(slept) == 2
    assert (vieneu_packages_dir(tmp_path) / "vieneu" / "__init__.py").read_text() == "new"


def test_install_gives_up_on_a_locked_folder_and_keeps_the_previous_one(tmp_path, monkeypatch):
    lock = write_lock(tmp_path)
    install_ok(tmp_path, lock)
    rename = Path.rename

    def locked_rename(self, target):
        if self.name == ".vieneu-staging":
            raise PermissionError(13, "Access is denied")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", locked_rename)
    monkeypatch.setattr(vieneu_runtime.time, "sleep", lambda s: None)
    with pytest.raises(ModelDownloadFailed, match="Access is denied"):
        install_ok(tmp_path, lock, "new")
    assert vieneu_runtime_installed(tmp_path, lock)
    assert (vieneu_packages_dir(tmp_path) / "vieneu" / "__init__.py").read_text() == "old"


def test_platform_supported_on_macos_arm64_and_windows_x64(monkeypatch):
    for system, machine, expected in (
        ("Darwin", "arm64", True),
        ("Darwin", "x86_64", False),
        ("Windows", "AMD64", True),
        ("Windows", "ARM64", False),
        ("Windows", "x86", False),
        ("Linux", "aarch64", False),
    ):
        monkeypatch.setattr(vieneu_runtime.platform, "system", lambda s=system: s)
        monkeypatch.setattr(vieneu_runtime.platform, "machine", lambda m=machine: m)
        assert vieneu_runtime.platform_supported() is expected


# --- Models install hook -------------------------------------------------------------------


@pytest.fixture
def runtime_registry(app_db, sidecar_settings):
    base = next(s for s in FAKE_CATALOG if s.model_id == "fake-sep-1")
    spec = replace(base, runtime="vieneu", extra_disk_bytes=700 * 1024**2)
    other = replace(next(s for s in FAKE_CATALOG if s.model_id == "fake-asr-1"), runtime="mystery")
    return ModelRegistry(sidecar_settings.models_path, (spec, other), db=app_db)


def start_job(app_db, registry, model_id, app_data_dir):
    with app_db.transaction() as tx:
        job = enqueue_model_install(tx, model_id, registry=registry)
    return make_handler_ctx(app_db, job, app_data_dir=app_data_dir)


def test_model_install_runs_runtime_installer_before_activation(
    app_db, runtime_registry, app_data_dir
):
    events: list[str] = []
    downloader = FakeDownloader.for_catalog(FAKE_CATALOG)
    downloader.before_fetch = lambda url: events.append("download")

    def failing(cancel: CancelToken) -> None:
        events.append("runtime")
        raise ModelDownloadFailed(FAILED)

    ctx = start_job(app_db, runtime_registry, "fake-sep-1", app_data_dir)
    handler = ModelInstallHandler(
        runtime_registry, downloader, runtime_installers={"vieneu": failing}
    )
    with pytest.raises(ModelDownloadFailed):
        handler(ctx)
    assert events == ["runtime"]  # nothing downloaded after the library install failed
    assert runtime_registry.state("fake-sep-1").status == "not_installed"
    with app_db.transaction() as tx:  # end the failed job so a new install can be enqueued
        cancel_job(tx, ctx.job.id)

    events.clear()
    tokens: list[CancelToken] = []

    def ok(cancel: CancelToken) -> None:
        tokens.append(cancel)
        events.append("runtime")

    ctx = start_job(app_db, runtime_registry, "fake-sep-1", app_data_dir)
    handler = ModelInstallHandler(runtime_registry, downloader, runtime_installers={"vieneu": ok})
    assert handler(ctx) == HandlerOutcome(state="completed")
    assert events[0] == "runtime" and "download" in events[1:]
    assert tokens == [ctx.cancel]
    assert runtime_registry.state("fake-sep-1").status == "installed"


def test_low_disk_runtime_install_refuses_before_installer(app_db, runtime_registry, app_data_dir):
    spec = runtime_registry.get_spec("fake-sep-1")
    calls: list[CancelToken] = []
    downloader = FakeDownloader.for_catalog(FAKE_CATALOG)
    # Enough for the model + 1 GiB but not for the libraries' allowance: refused up front.
    free = spec.size_bytes + 1024**3 + spec.extra_disk_bytes - 1
    ctx = start_job(app_db, runtime_registry, "fake-sep-1", app_data_dir)
    handler = ModelInstallHandler(
        runtime_registry,
        downloader,
        free_bytes=lambda p: free,
        runtime_installers={"vieneu": calls.append},
    )
    with pytest.raises(ModelDiskSpaceLow):
        handler(ctx)
    assert calls == []
    assert downloader.urls == []


def test_unknown_runtime_fails_install_without_download(app_db, runtime_registry, app_data_dir):
    downloader = FakeDownloader.for_catalog(FAKE_CATALOG)
    ctx = start_job(app_db, runtime_registry, "fake-asr-1", app_data_dir)
    handler = ModelInstallHandler(runtime_registry, downloader, runtime_installers={})
    with pytest.raises(ModelDownloadFailed):
        handler(ctx)
    assert downloader.urls == []
    assert runtime_registry.state("fake-asr-1").status == "not_installed"


def test_startup_restores_previous_runtime_after_interrupted_swap(tmp_path):
    from types import SimpleNamespace
    aside = tmp_path / "runtimes/.vieneu-old"
    aside.mkdir(parents=True)
    (aside / "complete").touch()
    staging = tmp_path / "runtimes/.vieneu-staging"
    staging.mkdir()
    vieneu_runtime.clean_vieneu_staging(SimpleNamespace(settings=SimpleNamespace(app_data_dir=tmp_path)))
    assert (vieneu_packages_dir(tmp_path) / "complete").is_file()
    assert not staging.exists() and not aside.exists()


def test_stale_runtime_changes_model_to_reinstallable_state(tmp_path, runtime_registry):
    from types import SimpleNamespace

    from frameflow.api.routes.tools import _runtime_state
    state = runtime_registry.state("fake-sep-1").model_copy(update={"status": "installed"})
    ctx = SimpleNamespace(settings=SimpleNamespace(app_data_dir=tmp_path, isolated_runtime_dir=None))
    assert _runtime_state(runtime_registry, state, ctx).status == "corrupt"
