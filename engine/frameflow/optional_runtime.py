"""Install optional local-engine wheels into app data on first launch.

The shipped ``runtime/optional/*.lock.txt`` files are hashed ``uv export`` requirement files.
Only the lock entries missing from ``runtime-packages`` are installed, so an app update that adds
a few wheels never reinstalls the large ones (torch) that are already there.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuntimeInstallState:
    status: Literal["not_needed", "installing", "ready", "failed"] = "not_needed"
    detail: str | None = None


_state = RuntimeInstallState()
_configuration: tuple[Path, Path, Path] | None = None


def installation_state() -> RuntimeInstallState:
    return _state


def retry_installation() -> RuntimeInstallState:
    if _configuration is not None and not _lock.locked():
        resources, app_root, python = _configuration
        activate_runtime(resources, app_root, python_executable=python)
    return installation_state()


def unavailable_reason() -> str | None:
    state = installation_state()
    if state.status == "installing":
        return "Local processing libraries are still installing. Wait for setup to finish."
    if state.status == "failed":
        return f"Local processing libraries could not be installed. Retry in Settings → Models. {state.detail or ''}".strip()
    return None

MARKER_VERSION = 2

_lock = threading.Lock()
_installer: threading.Thread | None = None

_REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;\\]+)")


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_entries(text: str) -> dict[str, str]:
    """Map normalized ``name==version`` to its requirement block (line + hash continuations)."""
    entries: dict[str, str] = {}
    key: str | None = None
    block: list[str] = []
    continued = False
    for line in text.splitlines():
        stripped = line.strip()
        if continued and key is not None and stripped and not stripped.startswith("#"):
            block.append(line)
        elif stripped and not stripped.startswith(("#", "-")) and not line[0].isspace():
            if key is not None:
                entries[key] = "\n".join(block) + "\n"
            match = _REQUIREMENT.match(stripped)
            key = f"{_normalize(match.group(1))}=={match.group(2)}" if match else None
            block = [line]
        else:
            continued = False
            continue
        continued = stripped.endswith("\\")
    if key is not None:
        entries[key] = "\n".join(block) + "\n"
    return entries


def _dist_infos(package_root: Path) -> dict[str, dict[str, Path]]:
    """Normalized name -> version -> ``*.dist-info`` directory."""
    found: dict[str, dict[str, Path]] = {}
    if not package_root.is_dir():
        return found
    for info in package_root.glob("*.dist-info"):
        name, sep, version = info.name.removesuffix(".dist-info").rpartition("-")
        if info.is_dir() and sep and name:
            found.setdefault(_normalize(name), {})[version] = info
    return found


def installed_distributions(package_root: Path) -> set[str]:
    """Normalized ``name==version`` of every ``*.dist-info`` directory in ``package_root``."""
    return {
        f"{name}=={version}"
        for name, versions in _dist_infos(package_root).items()
        for version in versions
    }


def _is_installed(key: str, dist_infos: dict[str, dict[str, Path]]) -> bool:
    """True only when the locked version is the sole ``dist-info`` for that name.

    ``pip --target --upgrade`` replaces top-level folders by name, so an older install can leave
    ``foo-A.dist-info`` beside ``foo-B.dist-info``; such a name must be reinstalled and cleaned.
    """
    name, _, version = key.partition("==")
    versions = dist_infos.get(name, {})
    if set(versions) != {version}:
        return False
    if sys.platform == "win32" and name == "onnxruntime-directml":
        # Downgrading the app can replace the shared import package while leaving
        # DirectML metadata behind. Validate the package files as well.
        return _has_directml(versions[version].parent)
    return True


def _remove_stale_dist_infos(package_root: Path, keys: Iterable[str]) -> None:
    dist_infos = _dist_infos(package_root)
    for key in keys:
        name, _, version = key.partition("==")
        for other, info in dist_infos.get(name, {}).items():
            if other != version:
                shutil.rmtree(info)


# A distribution that provides another's import package: once it is installed, the other's
# leftover dist-info (from an older lock) only misreports what is there. On Windows the DirectML
# build of ONNX Runtime replaces the plain one (pip --target swaps the shared ``onnxruntime`` folder).
SUPERSEDES = {"onnxruntime-directml": ("onnxruntime",)}


def _has_directml(package_root: Path) -> bool:
    return (package_root / "onnxruntime/capi/DirectML.dll").is_file()


def _remove_superseded_dist_infos(package_root: Path) -> None:
    dist_infos = _dist_infos(package_root)
    for replacement, superseded in SUPERSEDES.items():
        if replacement not in dist_infos or not _has_directml(package_root):
            continue
        for name in superseded:
            for info in dist_infos.get(name, {}).values():
                shutil.rmtree(info)
                log.info("Removed %s, superseded by %s", info.name, replacement)


def pip_install_locked(
    python: Path,
    requirements: Path,
    target: Path,
    *,
    run: Callable[[list[str]], None],
    upgrade: bool,
) -> None:
    run(
        [
            str(python),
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
            str(requirements),
        ]
    )


def _run_pip(argv: list[str], *, temporary_dir: Path | None = None) -> None:
    env = {**os.environ, "PIP_CONFIG_FILE": os.devnull}
    if temporary_dir is not None:
        env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary_dir)))
    subprocess.run(
        # Never the sidecar's own stdin: on Windows pip would hang on the pipe the watchdog reads.
        argv, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
        env=env,
    )


def _marker_payload(locks: list[Path]) -> dict[str, object]:
    return {
        "version": MARKER_VERSION,
        "locks": {lock.stem: hashlib.sha256(lock.read_bytes()).hexdigest() for lock in locks},
    }


def _read_marker(marker: Path) -> object:
    try:
        return json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _add_to_path(package_root: Path) -> None:
    if str(package_root) not in sys.path:
        sys.path.insert(0, str(package_root))


def activate_runtime(resources_root: Path, app_root: Path, *, python_executable: Path) -> None:
    global _installer, _state, _configuration
    optional = resources_root / "runtime/optional"
    locks = sorted(optional.glob("*.lock.txt"))
    if not locks:
        return
    _configuration = (resources_root, app_root, python_executable)
    package_root = app_root / "runtime-packages"
    marker = package_root / ".installed.json"
    payload = _marker_payload(locks)
    directml_required = sys.platform == "win32" and any(
        any(key.startswith("onnxruntime-directml==") for key in lock_entries(lock.read_text(encoding="utf-8")))
        for lock in locks
    )
    if marker.is_file() and _read_marker(marker) == payload and (
        not directml_required or _has_directml(package_root)
    ):
        _add_to_path(package_root)
        _state = RuntimeInstallState("ready")
        return
    if package_root.is_dir():
        _add_to_path(package_root)
    if not _lock.acquire(blocking=False):
        return
    _state = RuntimeInstallState("installing")

    def install() -> None:
        global _state
        try:
            package_root.mkdir(parents=True, exist_ok=True)
            dist_infos = _dist_infos(package_root)
            missing: dict[str, str] = {}
            for lock in locks:
                for key, block in lock_entries(lock.read_text(encoding="utf-8")).items():
                    if not _is_installed(key, dist_infos):
                        missing.setdefault(key, block)
            if missing:
                with tempfile.TemporaryDirectory(dir=app_root) as tmp:
                    requirements = Path(tmp) / "missing.lock.txt"
                    requirements.write_text("".join(missing.values()), encoding="utf-8")
                    pip_install_locked(
                        python_executable, requirements, package_root, run=_run_pip, upgrade=True
                    )
                _remove_stale_dist_infos(package_root, missing)
            if directml_required:
                if not _has_directml(package_root):
                    raise OSError("ONNX Runtime is missing DirectML.dll after installation")
                _remove_superseded_dist_infos(package_root)
            marker_tmp = marker.with_suffix(".tmp")
            marker_tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            marker_tmp.replace(marker)
            _add_to_path(package_root)
            importlib.invalidate_caches()
            _state = RuntimeInstallState("ready")
        except Exception as exc:  # noqa: BLE001 - preserve the install error for the UI
            try:
                marker.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove the incomplete runtime marker")
            from frameflow.logging.redaction import redact

            raw = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or exc)
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            errors = [line for line in lines if line.startswith("ERROR:")]
            detail = redact((errors or lines or [type(exc).__name__])[-1])[:500]
            _state = RuntimeInstallState("failed", detail)
            log.error("Local processing library installation failed: %s", detail)
        finally:
            _lock.release()

    _installer = threading.Thread(target=install, name="frameflow-optional-engines", daemon=True)
    _installer.start()
