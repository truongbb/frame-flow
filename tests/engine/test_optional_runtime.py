import hashlib
import json
import sys
from pathlib import Path

import pytest
from frameflow import optional_runtime
from frameflow.optional_runtime import (
    activate_runtime,
    installed_distributions,
    lock_entries,
    pip_install_locked,
)

LOCK = (
    "torch==2.15.0 \\\n"
    "    --hash=sha256:aa\n"
    "    # via frameflow\n"
    "numpy==2.5.5 ; python_full_version >= '3.12' \\\n"
    "    --hash=sha256:bb\n"
    "lhotse==2.0.1 \\\n"
    "    --hash=sha256:cc \\\n"
    "    --hash=sha256:dd\n"
    "    # via frameflow\n"
)


@pytest.fixture
def runtime_tree(tmp_path, monkeypatch):
    resources = tmp_path / "resources"
    optional = resources / "runtime/optional"
    optional.mkdir(parents=True)
    lock = optional / "tts-local.lock.txt"
    lock.write_text(LOCK)
    app_root = tmp_path / "app"
    package_root = app_root / "runtime-packages"
    (package_root / "torch-2.15.0.dist-info").mkdir(parents=True)
    (package_root / "numpy-2.5.5.dist-info").mkdir()
    py = tmp_path / "python3"
    monkeypatch.setattr(sys, "path", list(sys.path))
    calls: list[tuple[list[str], str]] = []

    def fake_pip(argv):
        requirements = Path(argv[argv.index("-r") + 1])
        calls.append((argv, requirements.read_text()))

    monkeypatch.setattr(optional_runtime, "_run_pip", fake_pip)
    return resources, app_root, package_root, lock, py, calls


def wait_for_installer():
    thread = optional_runtime._installer
    if thread is not None:
        thread.join(timeout=10)
        assert not thread.is_alive()


def test_activate_runtime_installs_only_missing_lock_entries(runtime_tree):
    resources, app_root, package_root, lock, py, calls = runtime_tree
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert len(calls) == 1
    argv, req = calls[0]
    assert "lhotse==2.0.1" in req and "--hash=sha256:dd" in req
    assert "torch==" not in req and "numpy==" not in req
    assert argv[argv.index("--target") + 1] == str(package_root)
    assert "--upgrade" in argv
    marker = json.loads((package_root / ".installed.json").read_text())
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    assert marker == {"version": 2, "locks": {lock.stem: digest}}
    assert str(package_root) in sys.path


def test_activate_runtime_invalidates_import_caches_after_marker(runtime_tree, monkeypatch):
    resources, app_root, package_root, _lock, py, _calls = runtime_tree
    seen = []
    monkeypatch.setattr(
        optional_runtime.importlib,
        "invalidate_caches",
        lambda: seen.append((package_root / ".installed.json").is_file()),
    )
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert seen == [True]


def test_activate_runtime_with_matching_marker_spawns_nothing(runtime_tree):
    resources, app_root, package_root, lock, py, calls = runtime_tree
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    (package_root / ".installed.json").write_text(
        json.dumps({"version": 2, "locks": {lock.stem: digest}})
    )
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert calls == []
    assert str(package_root) in sys.path


def test_activate_runtime_with_version_1_marker_installs_delta(runtime_tree):
    resources, app_root, package_root, lock, py, calls = runtime_tree
    (package_root / ".installed.json").write_text(json.dumps({"version": 1, "extras": [lock.stem]}))
    activate_runtime(resources, app_root, python_executable=py)
    # The existing packages stay importable while the delta installs.
    assert str(package_root) in sys.path
    wait_for_installer()
    assert len(calls) == 1 and "lhotse==2.0.1" in calls[0][1] and "torch==" not in calls[0][1]
    assert json.loads((package_root / ".installed.json").read_text())["version"] == 2


def test_activate_runtime_with_everything_installed_writes_marker_without_pip(runtime_tree):
    resources, app_root, package_root, _lock, py, calls = runtime_tree
    (package_root / "lhotse-2.0.1.dist-info").mkdir()
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert calls == []
    assert json.loads((package_root / ".installed.json").read_text())["version"] == 2


def test_failed_install_leaves_no_marker(runtime_tree, monkeypatch):
    import subprocess

    resources, app_root, package_root, _lock, py, _calls = runtime_tree

    def failing_pip(argv):
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(optional_runtime, "_run_pip", failing_pip)
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert not (package_root / ".installed.json").exists()


def test_lock_entries_keep_hash_lines():
    text = "torch==2.15.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n    # via foo\n"
    assert lock_entries(text) == {
        "torch==2.15.0": "torch==2.15.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n"
    }


def test_lock_entries_parse_inline_hash_markers_and_normalize_names():
    text = (
        "# generated by uv\n"
        "F5_TTS==1.2.0 --hash=sha256:aaa\n"
        "huggingface-hub==1.33.0 ; sys_platform == 'darwin' \\\n"
        "    --hash=sha256:bbb\n"
    )
    assert lock_entries(text) == {
        "f5-tts==1.2.0": "F5_TTS==1.2.0 --hash=sha256:aaa\n",
        "huggingface-hub==1.33.0": (
            "huggingface-hub==1.33.0 ; sys_platform == 'darwin' \\\n    --hash=sha256:bbb\n"
        ),
    }


def test_installed_distributions_reads_dist_info_names(tmp_path):
    (tmp_path / "huggingface_hub-1.33.0.dist-info").mkdir()
    (tmp_path / "Torch-2.15.0.dist-info").mkdir()
    (tmp_path / "torch").mkdir()
    (tmp_path / "stray-1.0.dist-info").write_text("not a directory")
    assert installed_distributions(tmp_path) == {"huggingface-hub==1.33.0", "torch==2.15.0"}
    assert installed_distributions(tmp_path / "missing") == set()


@pytest.mark.parametrize("upgrade", [True, False])
def test_pip_install_locked_argv(tmp_path, upgrade):
    calls = []
    py, req, target = tmp_path / "py", tmp_path / "r.txt", tmp_path / "t"
    pip_install_locked(py, req, target, run=calls.append, upgrade=upgrade)
    assert calls == [
        [
            str(py),
            "-I",
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            "--no-deps",
            "--require-hashes",
            "--only-binary",
            ":all:",
            *(["--upgrade"] if upgrade else []),
            "--target",
            str(target),
            "-r",
            str(req),
        ]
    ]


def _pip_that_installs_requirements(package_root, calls):
    def fake_pip(argv):
        requirements = Path(argv[argv.index("-r") + 1]).read_text()
        calls.append((argv, requirements))
        for key in lock_entries(requirements):
            name, _, version = key.partition("==")
            (package_root / f"{name.replace('-', '_')}-{version}.dist-info").mkdir(exist_ok=True)

    return fake_pip


def test_upgrade_removes_stale_dist_info_of_reinstalled_package(runtime_tree, monkeypatch):
    resources, app_root, package_root, _lock, py, _calls = runtime_tree
    (package_root / "lhotse-1.9.0.dist-info").mkdir()
    calls = []
    monkeypatch.setattr(
        optional_runtime, "_run_pip", _pip_that_installs_requirements(package_root, calls)
    )
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert len(calls) == 1 and "lhotse==2.0.1" in calls[0][1]
    assert not (package_root / "lhotse-1.9.0.dist-info").exists()
    assert (package_root / "lhotse-2.0.1.dist-info").is_dir()
    assert installed_distributions(package_root) == {
        "torch==2.15.0",
        "numpy==2.5.5",
        "lhotse==2.0.1",
    }


def test_locked_version_beside_stale_dist_info_is_reinstalled(runtime_tree, monkeypatch):
    # A rollback 2.16 -> 2.15 left both dist-infos: torch must not count as installed.
    resources, app_root, package_root, _lock, py, _calls = runtime_tree
    (package_root / "torch-2.16.0.dist-info").mkdir()
    (package_root / "lhotse-2.0.1.dist-info").mkdir()
    calls = []
    monkeypatch.setattr(
        optional_runtime, "_run_pip", _pip_that_installs_requirements(package_root, calls)
    )
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert len(calls) == 1
    req = calls[0][1]
    assert "torch==2.15.0" in req and "lhotse==" not in req and "numpy==" not in req
    assert not (package_root / "torch-2.16.0.dist-info").exists()
    assert (package_root / "torch-2.15.0.dist-info").is_dir()


@pytest.mark.parametrize("stale_directml_metadata", [False, True])
def test_windows_update_to_the_directml_onnxruntime_drops_the_plain_ones_dist_info(
    runtime_tree, monkeypatch, stale_directml_metadata
):
    # The lock exported for every platform: Windows installs only the DirectML line (pip skips
    # the other by its marker), into the same ``onnxruntime`` folder the plain wheel had.
    resources, app_root, package_root, lock, py, _calls = runtime_tree
    lock.write_text(
        "onnxruntime==1.32.0 ; sys_platform != 'win32' \\\n    --hash=sha256:ee\n"
        "onnxruntime-directml==1.24.4 ; sys_platform == 'win32' \\\n    --hash=sha256:ff\n"
    )
    (package_root / "onnxruntime-1.32.0.dist-info").mkdir()  # from the previous app version
    directml_info = package_root / "onnxruntime_directml-1.24.4.dist-info"
    if stale_directml_metadata:
        directml_info.mkdir()
        (package_root / ".installed.json").write_text(json.dumps(optional_runtime._marker_payload([lock])))
    monkeypatch.setattr(optional_runtime.sys, "platform", "win32")
    calls = []

    def windows_pip(argv):
        requirements = Path(argv[argv.index("-r") + 1]).read_text()
        calls.append(requirements)
        directml_info.mkdir(exist_ok=True)
        dll = package_root / "onnxruntime/capi/DirectML.dll"
        dll.parent.mkdir(parents=True, exist_ok=True)
        dll.touch()

    monkeypatch.setattr(optional_runtime, "_run_pip", windows_pip)
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert "onnxruntime-directml==1.24.4" in calls[0]
    assert installed_distributions(package_root) >= {"onnxruntime-directml==1.24.4"}
    assert "onnxruntime==1.32.0" not in installed_distributions(package_root)


def test_macos_keeps_the_plain_onnxruntime(runtime_tree, monkeypatch):
    resources, app_root, package_root, lock, py, _calls = runtime_tree
    lock.write_text(
        "onnxruntime==1.32.0 ; sys_platform != 'win32' \\\n    --hash=sha256:ee\n"
        "onnxruntime-directml==1.24.4 ; sys_platform == 'win32' \\\n    --hash=sha256:ff\n"
    )
    (package_root / "onnxruntime-1.32.0.dist-info").mkdir()
    monkeypatch.setattr(optional_runtime, "_run_pip", lambda argv: None)  # pip skips the Windows line
    activate_runtime(resources, app_root, python_executable=py)
    wait_for_installer()
    assert "onnxruntime==1.32.0" in installed_distributions(package_root)
