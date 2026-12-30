"""The Windows NVIDIA GPU pack and the cuBLAS lookup, with Windows faked on any host."""

import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.media import gpu_runtime

CUBLAS = ("cublasLt64_12.dll", "cublas64_12.dll")


@pytest.fixture
def win(monkeypatch, tmp_path):
    """Windows with an NVIDIA GPU, a Windows bundle (with the pack lock) and no CUDA toolkit."""
    resources, app = tmp_path / "resources", tmp_path / "app"
    lock = resources / gpu_runtime.PACK_LOCK
    lock.parent.mkdir(parents=True)
    lock.write_text("nvidia-cublas-cu12==12.9.1.4 ; sys_platform == 'win32' --hash=sha256:" + "a" * 64 + "\n")
    app.mkdir()
    monkeypatch.setattr(gpu_runtime.sys, "platform", "win32")
    monkeypatch.setattr(gpu_runtime, "_configuration", (resources, app, tmp_path / "python.exe"))
    monkeypatch.setattr(gpu_runtime, "_found", None)
    monkeypatch.setattr(gpu_runtime, "_install_error", None)
    monkeypatch.setattr(gpu_runtime, "_dll_dirs", {})
    monkeypatch.setattr(gpu_runtime, "_handles", [])
    monkeypatch.setattr(gpu_runtime, "_dml_checked", False)
    monkeypatch.setattr(gpu_runtime, "_dml_previous_failure", None)
    monkeypatch.setattr(gpu_runtime, "_dml_clean", False)
    monkeypatch.setattr(gpu_runtime, "_dml_attempts", 0)
    monkeypatch.setattr(gpu_runtime, "_dml_stopping", False)
    monkeypatch.setattr(gpu_runtime.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**10))
    monkeypatch.delenv(gpu_runtime.FORCE_CPU_OCR_ENV, raising=False)
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: "NVIDIA GeForce RTX 3060, 6 GB")
    added: list[str] = []
    monkeypatch.setattr(os, "add_dll_directory", lambda path: added.append(path) or object(), raising=False)
    loaded: list[str] = []
    monkeypatch.setattr(gpu_runtime, "_load_library", loaded.append)
    for name in list(os.environ):
        if name.upper().startswith("CUDA_PATH"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    class Win:
        pass

    w = Win()
    w.resources, w.app, w.lock, w.added, w.loaded, w.tmp = resources, app, lock, added, loaded, tmp_path
    return w


def _install_pack_files(win) -> Path:
    folder = win.app / gpu_runtime.PACK_FOLDER
    bin_dir = _write_cublas(folder)
    (folder / ".installed.json").write_text(json.dumps(gpu_runtime._marker_payload(win.lock)), encoding="utf-8")
    return bin_dir


def _write_cublas(folder: Path) -> Path:
    bin_dir = folder / "nvidia/cublas/bin"
    bin_dir.mkdir(parents=True)
    for name in CUBLAS:
        (bin_dir / name).write_bytes(b"MZ")
    return bin_dir


def test_the_pack_dlls_are_loaded_by_full_path_and_put_on_the_dll_search_path(win):
    bin_dir = _install_pack_files(win)
    found = gpu_runtime.find_cuda_libraries()
    assert found.ok and found.source == f"GPU pack: {bin_dir}"
    # cublasLt first: cublas64_12.dll imports it.
    assert win.loaded == [str(bin_dir / name) for name in CUBLAS]
    assert win.added == [str(bin_dir)]
    assert os.environ["PATH"].split(os.pathsep)[0] == str(bin_dir)
    # A success is kept: CTranslate2 finds the already-loaded module by name.
    assert gpu_runtime.find_cuda_libraries() is found and len(win.loaded) == 2


def test_startup_adds_an_installed_packs_dll_folder(win, monkeypatch):
    bin_dir = _install_pack_files(win)
    gpu_runtime.configure(win.resources, win.app, python_executable=win.tmp / "python.exe")
    assert win.added == [str(bin_dir)]
    assert win.loaded == []  # the DLLs themselves load only when Whisper wants the GPU


def test_a_cuda_12_toolkit_is_used_when_there_is_no_pack(win, monkeypatch):
    old, new = win.tmp / "v11.8/bin", win.tmp / "v12.4/bin"
    for folder in (old, new):
        folder.mkdir(parents=True)
    for name in CUBLAS:
        (new / name).write_bytes(b"MZ")
    (old / "cublas64_11.dll").write_bytes(b"MZ")
    # CUDA_PATH points at the CUDA 11 toolkit; CUDA_PATH_V12_4 at the CUDA 12 one.
    monkeypatch.setenv("CUDA_PATH", str(old.parent))
    monkeypatch.setenv("CUDA_PATH_V12_4", str(new.parent))
    found = gpu_runtime.find_cuda_libraries()
    assert found.ok and found.source == f"CUDA toolkit: {new}"
    assert win.loaded == [str(new / name) for name in CUBLAS]


def test_missing_cublas_names_the_dll_and_the_pack_and_is_looked_up_again(win, monkeypatch):
    def fail(path):
        raise OSError(f"could not find {path}")

    monkeypatch.setattr(gpu_runtime, "_load_library", fail)
    found = gpu_runtime.find_cuda_libraries()
    assert not found.ok
    assert found.reason == "cublas64_12.dll not found; install the NVIDIA GPU pack"
    # Installed meanwhile: the next Whisper load finds it.
    monkeypatch.setattr(gpu_runtime, "_load_library", win.loaded.append)
    _install_pack_files(win)
    assert gpu_runtime.find_cuda_libraries().ok


def test_a_pack_dll_that_cannot_load_is_reported(win, monkeypatch):
    _install_pack_files(win)

    def fail(path):
        raise OSError("[WinError 193] %1 is not a valid Win32 application")

    monkeypatch.setattr(gpu_runtime, "_load_library", fail)
    found = gpu_runtime.find_cuda_libraries()
    assert not found.ok and "could not be loaded" in (found.reason or "") and "WinError 193" in (found.reason or "")


def test_path_is_the_last_resort_as_ctranslate2_does(win):
    found = gpu_runtime.find_cuda_libraries()
    assert found.ok and found.source == "PATH" and win.loaded == ["cublas64_12.dll"]


def test_other_platforms_never_touch_dlls(win, monkeypatch):
    monkeypatch.setattr(gpu_runtime.sys, "platform", "darwin")
    assert gpu_runtime.find_cuda_libraries().ok
    assert gpu_runtime.locate_cublas() is None
    assert gpu_runtime.add_pack_dll_dirs() == []
    assert (win.loaded, win.added) == ([], [])
    assert not gpu_runtime.pack_offered()
    assert gpu_runtime.pack_state().status == "unsupported"


def test_the_pack_is_offered_only_on_windows_with_an_nvidia_gpu_and_a_bundled_lock(win, monkeypatch):
    assert gpu_runtime.pack_offered() and gpu_runtime.pack_state().status == "not_installed"
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: None)
    assert not gpu_runtime.pack_offered()
    assert gpu_runtime.pack_state().status == "unsupported"
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: "NVIDIA GeForce GTX 1060, 6 GB")
    win.lock.unlink()  # a development run or a macOS build ships no pack lock
    assert not gpu_runtime.pack_offered()
    assert gpu_runtime.pack_state().detail == "This build does not include the NVIDIA GPU pack."


def test_nvidia_gpu_name_reads_nvidia_smi(monkeypatch):
    import subprocess

    monkeypatch.setattr(gpu_runtime, "_nvidia", None)
    monkeypatch.setattr(gpu_runtime.sys, "platform", "win32")
    executable = None
    now = 100
    monkeypatch.setattr(gpu_runtime, "_nvidia_smi", lambda: executable)
    monkeypatch.setattr(gpu_runtime.time, "monotonic", lambda: now)
    monkeypatch.setattr(
        gpu_runtime.subprocess, "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout="NVIDIA GeForce RTX 3060 Laptop GPU, 6144\n"),
    )
    assert gpu_runtime.nvidia_gpu_name() is None
    executable = "nvidia-smi.exe"
    now += 61
    assert gpu_runtime.nvidia_gpu_name() == "NVIDIA GeForce RTX 3060 Laptop GPU, 6 GB"


def _wait_for_install() -> None:
    for thread in threading.enumerate():
        if thread.name == "frameflow-gpu-pack":
            thread.join(10)
            assert not thread.is_alive()


def test_installing_the_pack_runs_the_hashed_lock_into_its_own_folder(win, monkeypatch):
    from frameflow import optional_runtime

    calls = []
    folder = win.app / gpu_runtime.PACK_FOLDER

    def pip(python, requirements, target, *, run, upgrade):
        calls.append((python, requirements.read_text(), target, upgrade))
        assert not folder.exists()
        _write_cublas(target)

    monkeypatch.setattr(optional_runtime, "pip_install_locked", pip)
    assert gpu_runtime.install_pack().status == "installing"
    _wait_for_install()
    [(python, requirements, staging, upgrade)] = calls
    assert (python, requirements, upgrade) == (win.tmp / "python.exe", win.lock.read_text(), True)
    assert staging.parent == folder.parent and staging.name.startswith(f"{folder.name}.staging-")
    assert not staging.exists()
    assert gpu_runtime.pack_state().status == "ready"
    assert win.added == [str(folder / "nvidia/cublas/bin")]
    assert gpu_runtime.install_pack().status == "ready"  # nothing to do once installed


def test_a_failed_pack_install_reports_pips_error_and_can_be_retried(win, monkeypatch):
    import subprocess

    from frameflow import optional_runtime

    def pip(python, requirements, target, *, run, upgrade):
        _write_cublas(target)
        raise subprocess.CalledProcessError(1, ["pip"], stderr=b"Collecting x\nERROR: THESE PACKAGES DO NOT MATCH THE HASHES\n")

    monkeypatch.setattr(optional_runtime, "pip_install_locked", pip)
    gpu_runtime.install_pack()
    _wait_for_install()
    state = gpu_runtime.pack_state()
    assert state.status == "failed" and state.detail == "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES"
    assert not list(win.app.glob("gpu-runtime*"))
    monkeypatch.setattr(optional_runtime, "pip_install_locked", lambda _python, _lock, target, **kw: _write_cublas(target))
    assert gpu_runtime.install_pack().status == "installing"
    _wait_for_install()
    assert gpu_runtime.pack_state().status == "ready"


def test_install_pack_rejects_low_disk_space_before_running_pip(win, monkeypatch):
    from frameflow import optional_runtime

    monkeypatch.setattr(gpu_runtime.shutil, "disk_usage", lambda _: SimpleNamespace(free=10**9))
    calls = []
    monkeypatch.setattr(optional_runtime, "pip_install_locked", lambda *a, **kw: calls.append(a))
    gpu_runtime.install_pack()
    _wait_for_install()
    state = gpu_runtime.pack_state()
    assert state.status == "failed" and "1.5 GB" in (state.detail or "")
    assert not calls and not list(win.app.glob("gpu-runtime*"))


def test_an_outdated_pack_counts_as_not_installed(win):
    _install_pack_files(win)
    win.lock.write_text("nvidia-cublas-cu12==12.9.9 --hash=sha256:" + "b" * 64 + "\n")
    assert gpu_runtime.pack_state().status == "not_installed"


def test_device_reports_name_the_reason_for_the_cpu(win, monkeypatch):
    from frameflow import optional_runtime
    from frameflow.media.extraction.backends import faster_whisper, rapidocr

    monkeypatch.setattr(optional_runtime, "_state", optional_runtime.RuntimeInstallState("ready"))
    monkeypatch.setattr(rapidocr, "_gpu_failed", {})
    package = win.tmp / "onnxruntime"
    monkeypatch.setattr(gpu_runtime.importlib.util, "find_spec", lambda _: SimpleNamespace(origin=str(package / "__init__.py")))
    assert gpu_runtime.ocr_device_report().device == "cpu"
    (package / "capi").mkdir(parents=True)
    (package / "capi/DirectML.dll").touch()
    assert gpu_runtime.ocr_device_report() == gpu_runtime.DeviceReport("directml", "DirectML (high-performance adapter)")

    monkeypatch.setattr(faster_whisper, "_gpu_failed", False)
    monkeypatch.setattr(faster_whisper, "_cuda_device_count", lambda: pytest.fail("device report imported CTranslate2"))
    report = gpu_runtime.asr_device_report()
    assert report == gpu_runtime.DeviceReport("cpu", "cublas64_12.dll not found; install the NVIDIA GPU pack")
    bin_dir = _install_pack_files(win)
    assert gpu_runtime.asr_device_report() == gpu_runtime.DeviceReport("cuda", f"cuBLAS from GPU pack: {bin_dir}")
    assert win.loaded == []  # the report never loads cuBLAS
    monkeypatch.setattr(gpu_runtime, "nvidia_gpu_name", lambda: None)
    assert "no NVIDIA GPU" in (gpu_runtime.asr_device_report().detail or "")


def test_gpu_device_reports_leave_native_libraries_unloaded_during_an_upgrade(win, monkeypatch):
    from frameflow import optional_runtime

    monkeypatch.setattr(optional_runtime, "_state", optional_runtime.RuntimeInstallState("installing"))
    monkeypatch.setattr(gpu_runtime.importlib.util, "find_spec", lambda _: pytest.fail("probed during upgrade"))
    expected = gpu_runtime.DeviceReport("cpu", "local processing libraries are still installing")
    assert gpu_runtime.ocr_device_report() == expected
    assert gpu_runtime.asr_device_report() == expected
    assert not win.loaded


def test_an_interrupted_pack_install_is_not_used(win):
    bin_dir = _install_pack_files(win)
    (bin_dir.parents[2] / ".installed.json").unlink()  # pip stopped before the marker
    found = gpu_runtime.find_cuda_libraries()
    assert found.source == "PATH" and str(bin_dir) not in win.added


def test_a_forced_engine_stop_during_directml_ocr_is_not_taken_for_a_crash(win, monkeypatch):
    monkeypatch.setattr(gpu_runtime, "_dml_attempts", 0)
    monkeypatch.setattr(gpu_runtime, "_dml_stopping", False)
    marker = win.app / gpu_runtime.DML_INFLIGHT
    with gpu_runtime.directml_attempt():
        assert marker.is_file()  # a native crash here would leave it for the next launch
        gpu_runtime.directml_engine_stopping()  # the desktop app asks the engine to quit
        assert not marker.exists()
    with gpu_runtime.directml_attempt():  # an OCR call that starts while shutting down
        assert not marker.exists()
    # The next launch keeps DirectML on.
    monkeypatch.setattr(gpu_runtime, "_dml_checked", False)
    assert gpu_runtime.directml_disabled_reason() is None


def test_two_startups_in_a_row_with_a_leftover_marker_turn_directml_off_until_re_enabled(win, monkeypatch):
    inflight, strikes = win.app / gpu_runtime.DML_INFLIGHT, win.app / gpu_runtime.DML_STRIKES
    inflight.write_text("pid 41, 2026-12-30 19:00:00\n")
    assert gpu_runtime.directml_disabled_reason() is None  # one stop may be a power cut
    assert strikes.read_text().strip() == "1" and not inflight.exists()
    # The next launch finds a marker again.
    monkeypatch.setattr(gpu_runtime, "_dml_checked", False)
    inflight.write_text("pid 42, 2026-12-30 20:00:00\n")
    reason = gpu_runtime.directml_disabled_reason()
    assert reason is not None and "pid 42" in reason and "twice" in reason
    assert (win.app / gpu_runtime.DML_DISABLED).is_file() and not inflight.exists()
    assert gpu_runtime.ocr_device_report().device == "cpu"
    # Re-enable from Diagnostics.
    gpu_runtime.reset_directml()
    assert gpu_runtime.directml_disabled_reason() is None
    assert not any((win.app / n).exists() for n in (gpu_runtime.DML_DISABLED, gpu_runtime.DML_STRIKES, gpu_runtime.DML_INFLIGHT))


def test_pack_renames_are_retried_then_ask_for_a_restart(win, monkeypatch):
    calls = []
    monkeypatch.setattr(gpu_runtime, "RENAME_DELAY_S", 0)

    def busy(self, target):
        calls.append(target)
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(Path, "rename", busy)
    with pytest.raises(OSError, match="restart the app and retry"):
        gpu_runtime._rename(win.tmp / "a", win.tmp / "b")
    assert len(calls) == gpu_runtime.RENAME_ATTEMPTS


def test_an_interrupted_installs_pip_temp_folder_is_cleaned_up(win, monkeypatch):
    from frameflow import optional_runtime

    leftover = win.app / f"{gpu_runtime.PACK_FOLDER}.tmp-abc123"
    leftover.mkdir()
    seen = []

    def pip(python, requirements, target, *, run, upgrade):
        seen.append(leftover.exists())
        _write_cublas(target)

    monkeypatch.setattr(optional_runtime, "pip_install_locked", pip)
    gpu_runtime.install_pack()
    _wait_for_install()
    assert seen == [False] and gpu_runtime.pack_state().status == "ready"
