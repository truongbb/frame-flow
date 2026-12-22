"""Bootstrap bundled runtime resources for frozen and PBS/uv entrypoints."""
from __future__ import annotations

import json
import os
import platform
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA_VERSION = 1


def _target() -> str:
    system, machine = platform.system(), platform.machine().lower()
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        return "aarch64-apple-darwin"
    if system == "Windows" and machine in {"amd64", "x86_64", "x64"}:
        return "x86_64-pc-windows-msvc"
    return ""


def _manifest_path(resources: Path | None) -> Path | None:
    explicit = resources or (Path(os.environ["FRAMEFLOW_RESOURCES"]) if os.environ.get("FRAMEFLOW_RESOURCES") else None)
    if explicit:
        candidate = explicit / "runtime/manifest.json"
        if not candidate.is_file():
            raise ValueError("Explicit resources folder has no runtime manifest")
        return candidate
    paths = [Path(sys.executable).resolve(), Path(__file__).resolve()]
    for start in paths:
        for parent in (start.parent, *start.parents):
            candidate = parent / "runtime/manifest.json"
            if candidate.is_file():
                return candidate
    return None


def _relative(resources: Path, value: object, *, label: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or "\0" in value or Path(value).is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError(f"Invalid manifest {label}")
    path = (resources / value).resolve()
    if not path.is_relative_to(resources.resolve()):
        raise ValueError(f"Manifest {label} escapes resources")
    return path


def configure_bundle_environment(*, resources: Path | None = None, app_data: Path | None = None, models_dir: Path | None = None) -> Path | None:
    manifest_path = _manifest_path(resources)
    if manifest_path is None:
        return None
    root = manifest_path.parent.parent.resolve()
    try:
        data: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid runtime manifest: {exc}") from exc
    if data.get("schema_version") != MANIFEST_SCHEMA_VERSION or data.get("target") != _target():
        raise ValueError("Runtime manifest schema or target does not match this host")
    mechanism = data.get("mechanism")
    if mechanism not in {"pyinstaller", "pbs-uv"}:
        raise ValueError("Runtime manifest mechanism is invalid")
    windows = data["target"] == "x86_64-pc-windows-msvc"
    executable = "runtime/sidecar/frameflow-sidecar" + (".exe" if windows else "") if mechanism == "pyinstaller" else "runtime/python/python.exe" if windows else "runtime/python/bin/python3"
    expected_sidecar = [executable] if mechanism == "pyinstaller" else [executable, "-I", "-B", "-X", "utf8", "-m", "frameflow.sidecar"]
    expected_cli = expected_sidecar if mechanism == "pyinstaller" else [*expected_sidecar[:-1], "frameflow"]
    if data.get("sidecar_argv") != expected_sidecar or data.get("cli_argv") != expected_cli or data.get("env") != {"FRAMEFLOW_RUNTIME_MECHANISM": mechanism}:
        raise ValueError("Runtime manifest argv or environment is invalid")
    if not _relative(root, executable, label="executable").is_file():
        raise ValueError("Runtime manifest executable is missing")
    if data.get("ffmpeg_dir") != "ffmpeg" or data.get("bundled_tools_dir") != "tools":
        raise ValueError("Runtime manifest resource directories are invalid")
    ffmpeg = _relative(root, data.get("ffmpeg_dir"), label="ffmpeg_dir")
    tools = _relative(root, data.get("bundled_tools_dir"), label="bundled_tools_dir")
    app_value = app_data or os.environ.get("FRAMEFLOW_APP_DATA")
    if app_value:
        app_root = Path(app_value).expanduser()
    else:
        if platform.system() == "Darwin":
            app_root = Path.home() / "Library/Application Support/app.frameflow.desktop"
        elif platform.system() == "Windows":
            app_root = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "app.frameflow.desktop"
        else:
            app_root = Path.home() / ".local/share/app.frameflow.desktop"
    app_root = app_root.resolve()
    settings_path = app_root / "desktop-settings.json"
    configured = None
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if settings.get("schema_version") == 1 and isinstance(settings.get("models_dir"), str):
            candidate = Path(settings["models_dir"])
            if candidate.is_absolute() and candidate.is_dir():
                configured = candidate
    except (OSError, ValueError, TypeError):
        configured = None
    default_models = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "app.frameflow.desktop/models") if platform.system() == "Windows" else app_root / "models"
    explicit_models = models_dir or os.environ.get("FRAMEFLOW_MODELS_DIR")
    effective_models = Path(explicit_models).resolve() if explicit_models else configured.resolve() if configured else default_models
    ml_root = ml_runtime_root(app_root)
    os.environ.update({"FRAMEFLOW_RUNTIME_MECHANISM": mechanism, "FRAMEFLOW_FFMPEG_DIR": str(ffmpeg), "FRAMEFLOW_BUNDLED_TOOLS_DIR": str(tools), "FRAMEFLOW_APP_DATA": str(app_root), "FRAMEFLOW_MODELS_DIR": str(effective_models), "FRAMEFLOW_ML_RUNTIME_DIR": str(ml_root)})
    # Before any ML import: verifies the installed libraries and appends them to sys.path.
    from frameflow.ml_runtime.loader import load_ml_runtime

    load_ml_runtime(root / "runtime/ml", ml_root)
    return root


def ml_runtime_root(app_root: Path, *, system: str | None = None, env: Mapping[str, str] | None = None) -> Path:
    """Local (non-roaming) app data on Windows, like the default models folder."""
    system = system or platform.system()
    env = os.environ if env is None else env
    if system == "Windows":
        return Path(env.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "app.frameflow.desktop/ml-runtime"
    return app_root / "ml-runtime"
