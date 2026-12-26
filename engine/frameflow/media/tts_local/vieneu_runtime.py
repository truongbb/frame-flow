"""Isolated VieNeu-TTS package folder: paths, install marker, and the locked install.

VieNeu's libraries never enter `runtime-packages` (they would pull a second onnxruntime and
an older tokenizers next to the bundled stack). They are installed, only when the user installs
VieNeu-TTS from Models, into `<app-data>/runtimes/vieneu` from the hashed lock shipped in
`runtime/isolated/`. The folder is built in a staging dir, the marker is written last, and the
staging dir is swapped into place, so a failed or cancelled install never leaves a half folder.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.domain.hashing import sha256_file
from frameflow.errors import ModelDownloadFailed
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.optional_runtime import pip_install_locked
from frameflow.runtime import detect_runtime

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.config import SidecarSettings

log = logging.getLogger(__name__)

VIENEU_LOCK_NAME = "vieneu.lock.txt"
MARKER_NAME = ".installed.json"
MARKER_VERSION = 1
INSTALL_FAILED = "VieNeu-TTS libraries could not be installed. Retry from Models."
UNSUPPORTED = "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows"
MISSING_LOCK = "The VieNeu-TTS runtime is missing from this app. Reinstall or update FrameFlow."
# Reasons that are recomputed live for every request. A failed install job that recorded one of
# them says nothing about the current app (the last entry is what releases without a Windows
# runtime stored), so it must not be shown as the reason of a later state.
UNAVAILABLE_REASONS = frozenset(
    {UNSUPPORTED, MISSING_LOCK, "VieNeu-TTS runs only in the packaged macOS Apple Silicon app."}
)
PIP_TIMEOUT_S = 60 * 60
STDERR_TAIL_CHARS = 2000
FAILURE_REASON_CHARS = 300
# Windows refuses to rename a folder while antivirus still scans the files pip just wrote.
RENAME_RETRY_DELAYS_S = (0.2, 0.5, 1.0, 2.0, 4.0)


def vieneu_packages_dir(app_data_dir: Path) -> Path:
    return app_data_dir / "runtimes" / "vieneu"


def _staging_dir(app_data_dir: Path) -> Path:
    return app_data_dir / "runtimes" / ".vieneu-staging"


def _aside_dir(app_data_dir: Path) -> Path:
    return app_data_dir / "runtimes" / ".vieneu-old"


def vieneu_lock_path(settings: SidecarSettings) -> Path | None:
    """The shipped lock, or None outside a packaged app (no runtime/isolated/ folder)."""
    if settings.isolated_runtime_dir is None:
        return None
    lock = settings.isolated_runtime_dir / VIENEU_LOCK_NAME
    return lock if lock.is_file() else None


def platform_supported() -> bool:
    system, machine = platform.system(), platform.machine().lower()
    return (system == "Darwin" and machine in {"arm64", "aarch64"}) or (
        system == "Windows" and machine in {"amd64", "x86_64", "x64"}
    )


def vieneu_install_unavailable_reason(settings: SidecarSettings) -> str | None:
    """Shared preflight for the Models API and the background installer."""
    if not platform_supported():
        return UNSUPPORTED
    if vieneu_lock_path(settings) is None:
        return MISSING_LOCK
    return None


def vieneu_runtime_installed(app_data_dir: Path, lock: Path | None) -> bool:
    """True when the marker records exactly this lock's sha256."""
    if lock is None or not lock.is_file():
        return False
    try:
        marker = json.loads(
            (vieneu_packages_dir(app_data_dir) / MARKER_NAME).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    return (
        isinstance(marker, dict)
        and marker.get("version") == MARKER_VERSION
        and marker.get("lock_sha256") == sha256_file(lock)
    )


def _rename(source: Path, target: Path) -> None:
    for delay in RENAME_RETRY_DELAYS_S:
        try:
            source.rename(target)
            return
        except PermissionError:
            time.sleep(delay)
    source.rename(target)


def _failure_reason(exc: Exception) -> str:
    """One line for the user: pip's last ``ERROR:`` line when there is one."""
    lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    reason = errors[-1] if errors else lines[-1] if lines else type(exc).__name__
    return reason[:FAILURE_REASON_CHARS]


def install_vieneu_runtime(
    app_data_dir: Path,
    lock: Path,
    python: Path,
    *,
    run: Callable[[list[str]], None],
) -> None:
    """Install the locked packages into a fresh folder and swap it into place.

    Any failure removes the staging folder, keeps a previous complete install, and raises a
    retryable `ModelDownloadFailed`. A cancel (`JobCancelled`) cleans up the same way and
    propagates unchanged, so the job ends cancelled rather than failed.
    """
    staging = _staging_dir(app_data_dir)
    final = vieneu_packages_dir(app_data_dir)
    aside = _aside_dir(app_data_dir)
    moved_aside = False
    try:
        staging.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(aside, ignore_errors=True)
        staging.mkdir()
        lock_sha = sha256_file(lock)  # hash the exact file pip installs from
        pip_install_locked(python, lock, staging, run=run, upgrade=False)
        (staging / MARKER_NAME).write_text(
            json.dumps({"version": MARKER_VERSION, "lock_sha256": lock_sha}), encoding="utf-8"
        )
        if final.exists():
            _rename(final, aside)
            moved_aside = True
        try:
            _rename(staging, final)
        except BaseException:
            if moved_aside:
                _rename(aside, final)
                moved_aside = False
            raise
    except JobCancelled:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        log.warning("VieNeu-TTS libraries could not be installed: %s", exc)
        raise ModelDownloadFailed(f"{INSTALL_FAILED} {_failure_reason(exc)}") from exc
    if moved_aside:
        shutil.rmtree(aside, ignore_errors=True)


def ensure_vieneu_runtime(settings: SidecarSettings, cancel: CancelToken) -> None:
    """Models install hook for `ModelSpec.runtime == "vieneu"`; skips when already installed."""
    reason = vieneu_install_unavailable_reason(settings)
    if reason is not None:
        raise ModelDownloadFailed(reason)
    lock = vieneu_lock_path(settings)
    assert lock is not None
    if vieneu_runtime_installed(settings.app_data_dir, lock):
        return

    def run(argv: list[str]) -> None:
        result = run_cancellable_subprocess(
            argv, cancel=cancel, timeout_s=PIP_TIMEOUT_S,
            env={**os.environ, "PIP_CONFIG_FILE": os.devnull},
        )
        if result.returncode != 0:
            tail = result.stderr.decode("utf-8", "replace")[-STDERR_TAIL_CHARS:]
            raise RuntimeError(f"pip exited with {result.returncode}: {tail}")

    # The running interpreter (the bundled Python), via the audited executable identity.
    python = Path(detect_runtime().executable)
    from frameflow.media.local_resources import local_resources
    # Wait for any inference, then evict the worker before replacing its libraries.
    with local_resources().lease.exclusive("vieneu-install"):
        install_vieneu_runtime(settings.app_data_dir, lock, python, run=run)


def clean_vieneu_staging(ctx: AppContext) -> None:
    root = ctx.settings.app_data_dir
    final, aside = vieneu_packages_dir(root), _aside_dir(root)
    # A crash between the two renames must retain the last complete installation.
    if aside.is_dir() and not final.exists():
        aside.rename(final)
    shutil.rmtree(_staging_dir(root), ignore_errors=True)
    shutil.rmtree(aside, ignore_errors=True)
