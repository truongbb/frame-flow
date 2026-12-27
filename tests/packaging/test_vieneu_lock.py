"""The VieNeu lock is hashed, isolated from runtime/optional, and shipped in runtime/isolated."""

from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from build_runtime import BuildConfig, TargetConfig, check_requirements_hashed

REPO = Path(__file__).resolve().parents[2]
LOCK = REPO / "packaging/isolated/vieneu.lock.txt"
WINDOWS_LOCK = REPO / "packaging/isolated/vieneu-windows.lock.txt"
MAC, WINDOWS = "aarch64-apple-darwin", "x86_64-pc-windows-msvc"


@pytest.mark.parametrize("lock", [LOCK, WINDOWS_LOCK])
def test_vieneu_lock_is_hashed_and_isolated(lock):
    text = lock.read_text()
    assert not check_requirements_hashed(text)
    assert "vieneu==3.9.0" in text and re.search(
        r"^tokenizers==0\.(1\d|2[01])\.", text, re.MULTILINE
    )
    # Pinned wheel from the global constraints.
    assert "5ba67ff2f0cb4b98d722b8d9bee34483b73f73a8ba1cc32043f95bf1c6a71d21" in text
    assert not re.search(r"^(torch|gradio)==", text, re.MULTILINE)
    assert not (REPO / "apps/desktop/src-tauri/resources/runtime/optional/vieneu.lock.txt").exists()


def test_vieneu_lock_inputs_match_the_recorded_command():
    assert (REPO / "packaging/isolated/vieneu.in").read_text().split() == [
        "vieneu==3.9.0",
        "tokenizers<0.22",
    ]
    overrides = (REPO / "packaging/isolated/vieneu-overrides.txt").read_text().splitlines()
    assert overrides == ["gradio; python_version < '3'", "torch; python_version < '3'"]
    for lock, target in ((LOCK, MAC), (WINDOWS_LOCK, WINDOWS)):
        command = lock.read_text().splitlines()[1]
        assert "--no-config" in command and f"--python-platform {target} " in command
        assert command.endswith(f"-o packaging/isolated/{lock.name}")


def test_windows_lock_uses_the_onnxruntime_the_app_already_runs_on_windows():
    pinned = re.search(r"^onnxruntime==(\S+)", WINDOWS_LOCK.read_text(), re.MULTILINE)
    app = re.search(r'name = "onnxruntime"\nversion = "([^"]+)"', (REPO / "uv.lock").read_text())
    assert pinned and app and pinned[1] == app[1]


def fake_repo(tmp_path: Path, lock_text: str | None, name: str = "vieneu.lock.txt") -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    resources = repo / "resources"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/phase-1-feasibility-results.md").write_text("Packaging mechanism: pbs-uv\n")
    (repo / "pyproject.toml").write_text('[project]\nversion="0.1.0"\n')
    (repo / "packaging/pyinstaller").mkdir(parents=True)
    (repo / "packaging/pyinstaller/requirements-pyinstaller.txt").write_text("")
    (repo / "engine/frameflow/db/migrations").mkdir(parents=True)
    (repo / "engine/frameflow/db/migrations/0001_core.sql").write_text("SELECT 1;")
    (resources / "ffmpeg").mkdir(parents=True)
    (resources / "ffmpeg/ffmpeg").write_text("fake ffmpeg")
    if lock_text is not None:
        (repo / "packaging/isolated").mkdir(parents=True)
        (repo / "packaging/isolated" / name).write_text(lock_text)
    return repo, resources


def run_build(monkeypatch, repo: Path, resources: Path, lazy: tuple[str, ...], target: str = MAC, *, lazy_text=None, commands=None):
    import build_runtime as module

    monkeypatch.setattr(module, "host_target", lambda: target)
    pins = [
        SimpleNamespace(name=n, version="1", license="t", source_url="https://example/s")
        for n in ("ffmpeg", "yt-dlp", "python-runtime")
    ]
    monkeypatch.setattr(module, "load_pins", lambda *a, **kw: pins)

    def stage(artifact, *, cache_dir, resources_dir):
        name = "python.exe" if target == WINDOWS else "bin/python3"
        python = resources_dir / "runtime/python" / name
        python.parent.mkdir(parents=True)
        python.write_text("fake python")
        (resources_dir / "runtime/python" / ("Lib" if target == WINDOWS else "lib/python3.12")).mkdir(parents=True)

    monkeypatch.setattr(module, "stage_artifact", stage)
    monkeypatch.setattr(module, "collect_package_notices", lambda python: [])
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a, 0, stdout="ffmpeg version 1\nconfiguration: --enable-gpl\n"
        ),
    )

    def run(args, repo_root, *, env=None):
        if commands is not None:
            commands.append(args)
        if args[:2] == ["uv", "export"]:
            text = lazy_text if lazy_text is not None and "--extra" in args else "fastapi==1 --hash=sha256:" + "a" * 64
            Path(args[args.index("-o") + 1]).write_text(text)
        elif args[:2] == ["uv", "build"]:
            dist = Path(args[args.index("--out-dir") + 1])
            dist.mkdir()
            with zipfile.ZipFile(dist / "frameflow-0.1.0-py3-none-any.whl", "w") as archive:
                for name in (
                    "frameflow/db/migrations/0001_core.sql",
                    "frameflow/media/render/fonts/NotoSans-Regular.ttf",
                    "frameflow/media/render/fonts/OFL.txt",
                ):
                    archive.writestr(name, b"test resource")

    monkeypatch.setattr(module, "_run", run)
    config = BuildConfig(
        "pbs-uv",
        "Packaging mechanism: pbs-uv",
        (),
        {t: TargetConfig() for t in ("aarch64-apple-darwin", "x86_64-pc-windows-msvc")},
        lazy,
    )
    return module.build_runtime(
        config,
        target,
        repo_root=repo,
        resources_dir=resources,
        build_dir=repo / "build",
    )


def test_build_copies_vieneu_lock_to_runtime_isolated(tmp_path, monkeypatch):
    lock_text = "vieneu==3.9.0 --hash=sha256:" + "c" * 64 + "\n"
    repo, resources = fake_repo(tmp_path, lock_text)
    run_build(monkeypatch, repo, resources, ("tts-local",))
    assert (resources / "runtime/isolated/vieneu.lock.txt").read_text() == lock_text
    assert not (resources / "runtime/optional/vieneu.lock.txt").exists()


def test_windows_build_ships_the_windows_lock_under_the_same_name(tmp_path, monkeypatch):
    lock_text = "vieneu==3.9.0 --hash=sha256:" + "d" * 64 + "\n"
    repo, resources = fake_repo(tmp_path, lock_text, "vieneu-windows.lock.txt")
    (resources / "ffmpeg/ffmpeg.exe").write_text("fake ffmpeg")
    run_build(monkeypatch, repo, resources, ("tts-local",), WINDOWS)
    assert (resources / "runtime/isolated/vieneu.lock.txt").read_text() == lock_text


def test_lazy_voice_build_installs_source_only_dependencies_before_shipping(tmp_path, monkeypatch):
    repo, resources = fake_repo(tmp_path, "vieneu==3.9.0 --hash=sha256:" + "d" * 64)
    text = "\n".join(f"{name}=={version} --hash=sha256:" + "a" * 64 for name, version in (
        ("f5-tts", "1.2.0"), ("antlr4-python3-runtime", "4.9.3"), ("encodec", "0.1.1"),
    ))
    commands = []
    run_build(monkeypatch, repo, resources, ("tts-local",), lazy_text=text, commands=commands)
    shipped = (resources / "runtime/optional/tts-local.lock.txt").read_text()
    assert "f5-tts==1.2.0" in shipped
    assert "antlr4-python3-runtime==" not in shipped and "encodec==" not in shipped
    source_install = next(c for c in commands if "--no-binary" in c)
    assert "--require-hashes" in source_install and "--no-deps" in source_install
    assert (resources / "runtime/python/bin/python3") == Path(source_install[source_install.index("--python") + 1])
    source_text = Path(source_install[source_install.index("-r") + 1]).read_text()
    assert "antlr4-python3-runtime==4.9.3" in source_text and "encodec==0.1.1" in source_text


def test_build_refuses_unhashed_vieneu_lock(tmp_path, monkeypatch):
    repo, resources = fake_repo(tmp_path, "vieneu==3.9.0\n")
    with pytest.raises(ValueError, match="Unhashed VieNeu"):
        run_build(monkeypatch, repo, resources, ("tts-local",))
    assert not (resources / "runtime/isolated/vieneu.lock.txt").exists()


def test_build_refuses_missing_vieneu_lock(tmp_path, monkeypatch):
    repo, resources = fake_repo(tmp_path, None)
    with pytest.raises(ValueError, match="VieNeu lock"):
        run_build(monkeypatch, repo, resources, ("tts-local",))


def test_bundle_env_points_settings_at_runtime_isolated(tmp_path, monkeypatch):
    from frameflow.bundle_env import configure_bundle_environment

    root = tmp_path / "resources"
    (root / "runtime/python/bin").mkdir(parents=True)
    (root / "ffmpeg").mkdir()
    (root / "tools").mkdir()
    (root / "runtime/python/bin/python3").write_bytes(b"python")
    argv = ["runtime/python/bin/python3", "-I", "-B", "-X", "utf8", "-m", "frameflow.sidecar"]
    (root / "runtime/manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mechanism": "pbs-uv",
                "target": "aarch64-apple-darwin",
                "app_version": "1",
                "sidecar_argv": argv,
                "cli_argv": [*argv[:-1], "frameflow"],
                "ffmpeg_dir": "ffmpeg",
                "bundled_tools_dir": "tools",
                "env": {"FRAMEFLOW_RUNTIME_MECHANISM": "pbs-uv"},
            }
        )
    )
    for key in (
        "FRAMEFLOW_APP_DATA",
        "FRAMEFLOW_MODELS_DIR",
        "FRAMEFLOW_FFMPEG_DIR",
        "FRAMEFLOW_BUNDLED_TOOLS_DIR",
        "FRAMEFLOW_RUNTIME_MECHANISM",
        "FRAMEFLOW_ISOLATED_RUNTIME_DIR",
    ):
        monkeypatch.setenv(key, "")
    monkeypatch.setattr("frameflow.bundle_env._target", lambda: "aarch64-apple-darwin")
    monkeypatch.setattr("frameflow.optional_runtime.activate_runtime", lambda *a, **kw: None)
    configure_bundle_environment(resources=root, app_data=tmp_path / "app")
    assert os.environ["FRAMEFLOW_ISOLATED_RUNTIME_DIR"] == str(root.resolve() / "runtime/isolated")
