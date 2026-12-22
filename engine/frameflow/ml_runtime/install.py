"""The ML runtime install transaction: download, sign, prove, record, then switch the pointer.

Nothing is activated until the new generation passed the smoke test; any failure removes
the half-built generation and leaves the previous pointer (if any) untouched.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from frameflow.errors import RuntimeInstallFailed
from frameflow.jobs.handlers import JobCancelled
from frameflow.ml_runtime.layout import (
    SITE_PACKAGES,
    ActivePointer,
    BundledMl,
    RuntimeStore,
    StoreBusy,
    sha256_path,
)

Runner = Callable[[list[str], dict[str, str]], subprocess.CompletedProcess[bytes]]
SPACE_MARGIN = 1.2
UV_HTTP_TIMEOUT_S = "300"


def install_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """The caller's environment without uv configuration that could redirect the install."""
    env = {k: v for k, v in (os.environ if base is None else base).items() if not k.startswith("UV_")}
    env.update({"UV_PYTHON_DOWNLOADS": "never", "UV_HTTP_TIMEOUT": UV_HTTP_TIMEOUT_S})
    return env


def _tail(result: subprocess.CompletedProcess[bytes]) -> str:
    text = (result.stderr or b"").decode("utf-8", "replace").strip()
    return text[-600:] or f"exit code {result.returncode}"


def installed_packages(site_packages: Path) -> dict[str, str]:
    packages: dict[str, str] = {}
    for metadata in sorted(site_packages.glob("*.dist-info/METADATA")):
        fields: dict[str, str] = {}
        for line in metadata.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                break
            key, _, value = line.partition(":")
            fields.setdefault(key.strip(), value.strip())
        if fields.get("Name") and fields.get("Version"):
            packages[fields["Name"]] = fields["Version"]
    return packages


def _install_locked(
    bundle: BundledMl,
    store: RuntimeStore,
    *,
    python: Path,
    uv: Path,
    run: Runner,
    progress: Callable[[float, str], None],
    sign: Callable[[Path], list[Path]] | None,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    clock: Callable[[], str],
) -> ActivePointer:
    progress(0.02, "Checking disk space")
    store.root.mkdir(parents=True, exist_ok=True)
    needed = int((bundle.installed_bytes + bundle.download_bytes) * SPACE_MARGIN)
    if free_bytes(store.root) < needed:
        raise RuntimeInstallFailed(
            f"Not enough disk space: about {needed // 2**20} MiB is needed in {store.root}"
        )
    generation = store.new_generation(bundle.lock_id)
    site = generation / SITE_PACKAGES
    env = install_env()
    common = [str(uv), "pip", "install", "--python", str(python), "--target", str(site)]
    try:
        progress(0.05, "Downloading libraries")
        for argv in (
            [*common, "--require-hashes", "--no-deps", "--only-binary", ":all:", "--no-cache",
             "--no-config", "-r", str(bundle.lock_path)],
            [*common, "--no-index", "--no-deps", "--no-cache", "--no-config",
             *map(str, bundle.wheel_paths)],
        ):
            result = run(argv, env)
            if result.returncode != 0:
                raise RuntimeInstallFailed(f"Installing libraries failed: {_tail(result)}")
        # Wheels such as setuptools ship start-up hooks (.pth). The loader never processes
        # them (sys.path.append, not site.addsitedir), so they are dropped here and any .pth
        # found later counts as tampering.
        for hook in site.glob("*.pth"):
            hook.unlink()
        progress(0.80, "Installing libraries")
        if sign is not None:
            progress(0.85, "Signing libraries")
            try:
                sign(generation)
            except (OSError, subprocess.CalledProcessError) as exc:
                raise RuntimeInstallFailed(f"Could not sign the libraries: {exc}") from exc
        progress(0.90, "Verifying libraries")
        smoke = [str(python), "-I", "-B", "-X", "utf8", "-m", "frameflow.ml_runtime.smoke",
                 str(site), json.dumps(bundle.imports)]
        result = run(smoke, env)
        if result.returncode != 0:
            raise RuntimeInstallFailed(f"The installed libraries failed to load: {_tail(result)}")
        progress(0.95, "Finishing")
        digest = store.write_inventory(generation)
        pointer = ActivePointer(
            schema_version=1,
            lock_id=bundle.lock_id,
            generation=generation.name,
            inventory_sha256=digest,
            packages=installed_packages(site),
            installed_at=clock(),
        )
        store.activate(pointer)
    except (JobCancelled, RuntimeInstallFailed):
        shutil.rmtree(generation, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(generation, ignore_errors=True)
        raise RuntimeInstallFailed(f"Installing libraries failed: {type(exc).__name__}: {exc}") from exc
    progress(0.98, "Restart to finish")
    return pointer


def install_runtime(
    bundle: BundledMl,
    store: RuntimeStore,
    *,
    python: Path,
    uv: Path,
    run: Runner,
    progress: Callable[[float, str], None],
    sign: Callable[[Path], list[Path]] | None,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    clock: Callable[[], str],
) -> ActivePointer:
    """Install under the store's exclusive lock; refuse while another process installs."""
    for path in bundle.wheel_paths:
        try:
            digest = sha256_path(path)
        except OSError as exc:
            raise RuntimeInstallFailed(f"Bundled wheel {path.name} is missing") from exc
        if digest != bundle.wheels[path.name]:
            raise RuntimeInstallFailed(f"Bundled wheel {path.name} is damaged; reinstall FrameFlow")
    try:
        with store.install_lock():
            return _install_locked(
                bundle, store, python=python, uv=uv, run=run, progress=progress, sign=sign,
                free_bytes=free_bytes, clock=clock,
            )
    except StoreBusy as exc:
        raise RuntimeInstallFailed("Another install of the local processing libraries is already running") from exc
