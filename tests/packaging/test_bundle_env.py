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


def test_ml_runtime_root_is_local_on_windows_and_app_data_on_macos(tmp_path):
    from frameflow.bundle_env import ml_runtime_root

    app = tmp_path / "Roaming/app.frameflow.desktop"
    local = tmp_path / "Local"
    assert ml_runtime_root(app, system="Windows", env={"LOCALAPPDATA": str(local)}) == local / "app.frameflow.desktop/ml-runtime"
    assert ml_runtime_root(app, system="Darwin", env={}) == app / "ml-runtime"


def test_bundle_env_exports_ml_runtime_dir_and_loads(tmp_path, monkeypatch):
    from frameflow.ml_runtime import loader

    root = manifest_tree(tmp_path)
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setenv("FRAMEFLOW_ML_RUNTIME_DIR", "")
    monkeypatch.setattr(loader, "LOAD_RESULT", loader.LOAD_RESULT)
    configure_bundle_environment(resources=root, app_data=app)
    assert os.environ["FRAMEFLOW_ML_RUNTIME_DIR"] == str(app.resolve() / "ml-runtime")
    assert loader.LOAD_RESULT.state == "not_needed"  # no runtime/ml in this tree
