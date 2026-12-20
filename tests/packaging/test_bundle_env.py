import json
import os
from pathlib import Path

import pytest
from frameflow.bundle_env import configure_bundle_environment


def manifest_tree(tmp_path: Path):
    root = tmp_path / "resources"
    (root / "runtime/python/bin").mkdir(parents=True)
    (root / "ffmpeg").mkdir()
    (root / "tools").mkdir()
    executable = root / "runtime/python/bin/python3"
    executable.write_bytes(b"python")
    executable.chmod(0o755)
    (root / "runtime/manifest.json").write_text(json.dumps({"schema_version": 1, "mechanism": "pbs-uv", "target": "aarch64-apple-darwin", "app_version": "1", "sidecar_argv": ["runtime/python/bin/python3", "-I", "-B", "-X", "utf8", "-m", "frameflow.sidecar"], "cli_argv": ["runtime/python/bin/python3", "-I", "-B", "-X", "utf8", "-m", "frameflow"], "ffmpeg_dir": "ffmpeg", "bundled_tools_dir": "tools", "env": {"FRAMEFLOW_RUNTIME_MECHANISM": "pbs-uv"}}))
    return root


def test_bundle_env_sets_resources_and_unicode_app_data(tmp_path, monkeypatch):
    root = manifest_tree(tmp_path)
    app = tmp_path / "Dự án thử" / "app"
    app.mkdir(parents=True)
    (app / "desktop-settings.json").write_text(json.dumps({"schema_version": 1, "models_dir": str(tmp_path / "models") }))
    (tmp_path / "models").mkdir()
    for key in ("FRAMEFLOW_APP_DATA", "FRAMEFLOW_MODELS_DIR", "FRAMEFLOW_FFMPEG_DIR", "FRAMEFLOW_BUNDLED_TOOLS_DIR", "FRAMEFLOW_RUNTIME_MECHANISM"):
        monkeypatch.setenv(key, "")
    configure_bundle_environment(resources=root, app_data=app)
    assert os.environ["FRAMEFLOW_FFMPEG_DIR"] == str(root / "ffmpeg")
    assert os.environ["FRAMEFLOW_MODELS_DIR"] == str(tmp_path / "models")


def test_bundle_env_rejects_bad_manifest_resource(tmp_path):
    root = manifest_tree(tmp_path)
    data = json.loads((root / "runtime/manifest.json").read_text())
    data["ffmpeg_dir"] = "../outside"
    (root / "runtime/manifest.json").write_text(json.dumps(data))
    with pytest.raises(ValueError):
        configure_bundle_environment(resources=root)


@pytest.mark.parametrize("target", ["aarch64-apple-darwin", "x86_64-pc-windows-msvc"])
def test_bundle_env_starts_optional_install_into_app_data(tmp_path, monkeypatch, target):
    root = manifest_tree(tmp_path)
    executable = "runtime/python/python.exe" if target.endswith("msvc") else "runtime/python/bin/python3"
    manifest = root / "runtime/manifest.json"
    data = json.loads(manifest.read_text())
    data["target"] = target
    data["sidecar_argv"][0] = data["cli_argv"][0] = executable
    manifest.write_text(json.dumps(data))
    (root / executable).write_bytes(b"python")
    monkeypatch.setattr("frameflow.bundle_env._target", lambda: target)
    optional = root / "runtime/optional"
    optional.mkdir()
    (optional / "tts-local.lock.txt").write_text("f5-tts==1.2.0 --hash=sha256:" + "a" * 64)
    app = tmp_path / "app"
    app.mkdir()
    calls = []
    monkeypatch.setattr("frameflow.optional_runtime.subprocess.run", lambda argv, **kwargs: calls.append(argv))
    configure_bundle_environment(resources=root, app_data=app)
    import time
    for _ in range(20):
        if (app / "runtime-packages/.installed.json").is_file():
            break
        time.sleep(0.01)
    assert calls and str(app / "runtime-packages") in calls[0]
    assert calls[0][:5] == [
        str(root / executable), "-I", "-m", "pip", "install"
    ]


def test_frozen_bundle_does_not_run_sidecar_as_pip(tmp_path, monkeypatch):
    root = manifest_tree(tmp_path)
    executable = "runtime/sidecar/frameflow-sidecar"
    (root / executable).parent.mkdir()
    (root / executable).write_bytes(b"sidecar")
    manifest = root / "runtime/manifest.json"
    data = json.loads(manifest.read_text())
    data.update(mechanism="pyinstaller", sidecar_argv=[executable], cli_argv=[executable],
                env={"FRAMEFLOW_RUNTIME_MECHANISM": "pyinstaller"})
    manifest.write_text(json.dumps(data))
    calls = []
    monkeypatch.setattr("frameflow.optional_runtime.activate_runtime", lambda *a, **kw: calls.append(kw))
    configure_bundle_environment(resources=root, app_data=tmp_path / "app")
    assert calls == []
