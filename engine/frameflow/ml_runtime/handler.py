"""runtime_install job handler, idempotent enqueue and the start-up cleanup hook."""

from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.db.connection import Transaction
from frameflow.db.rows import decode
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.time import format_utc
from frameflow.errors import RuntimeInstallFailed
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.ml_runtime import loader
from frameflow.ml_runtime.install import install_runtime
from frameflow.ml_runtime.layout import BundledMl, RuntimeStore
from frameflow.ml_runtime.signing import adhoc_sign_unsigned_macho

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

BundleProvider = Callable[[], tuple[BundledMl, RuntimeStore] | None]
INSTALL_TIMEOUT_S = 3600.0


def loaded_bundle() -> tuple[BundledMl, RuntimeStore] | None:
    result = loader.LOAD_RESULT
    if result.bundle is None or result.store is None:
        return None
    return result.bundle, result.store


def default_signer() -> Callable[[Path], list[Path]] | None:
    return adhoc_sign_unsigned_macho if platform.system() == "Darwin" else None


def runtime_python() -> Path:
    """The interpreter that runs the engine (audited in frameflow.runtime); never a frozen exe."""
    from frameflow.runtime import detect_runtime

    info = detect_runtime()
    if info.mechanism == "pyinstaller":
        raise RuntimeInstallFailed("This build cannot install the local processing libraries")
    return Path(info.executable)


def bundled_uv() -> Path:
    tools = os.environ.get("FRAMEFLOW_BUNDLED_TOOLS_DIR", "")
    if not tools:
        raise RuntimeInstallFailed("The bundled uv tool is not available")
    return Path(tools) / ("uv.exe" if os.name == "nt" else "uv")


Signer = Callable[[Path], list[Path]]
_PLATFORM_SIGNER = object()


class RuntimeInstallHandler:
    """JobHandler for JobKind.runtime_install (project-less)."""

    def __init__(
        self, bundle_provider: BundleProvider = loaded_bundle, *, sign: Signer | None | object = _PLATFORM_SIGNER
    ) -> None:
        self.bundle_provider = bundle_provider
        self.sign: Signer | None = default_signer() if sign is _PLATFORM_SIGNER else sign  # type: ignore[assignment]

    def __call__(self, ctx: JobContext) -> HandlerOutcome:
        provided = self.bundle_provider()
        if provided is None:
            raise RuntimeInstallFailed("This build does not need the local processing libraries")
        bundle, store = provided

        def run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
            return ctx.run_subprocess(argv, env=env, timeout_s=INSTALL_TIMEOUT_S)

        install_runtime(
            bundle,
            store,
            python=runtime_python(),
            uv=bundled_uv(),
            run=run,
            progress=ctx.progress,
            sign=self.sign,
            free_bytes=lambda p: shutil.disk_usage(p).free,
            clock=lambda: format_utc(datetime.now(UTC)),
        )
        return HandlerOutcome("completed")


def install_input_hash(bundle: BundledMl) -> str:
    return sha256_json({"lock_id": bundle.lock_id})


def active_runtime_install_job(conn: sqlite3.Connection) -> Job | None:
    return decode(
        Job,
        conn.execute(
            "SELECT * FROM jobs WHERE kind='runtime_install' AND state IN ('created','queued','running') "
            "ORDER BY created_at, id LIMIT 1"
        ).fetchone(),
    )


def enqueue_runtime_install(tx: Transaction, bundle: BundledMl) -> Job:
    """Return the queued/running install if there is one, else enqueue one."""
    existing = active_runtime_install_job(tx.conn)
    if existing is not None:
        return existing
    job = create_job(
        tx,
        kind=JobKind.runtime_install,
        project_id=None,
        source_video_id=None,
        input_snapshot_hash=install_input_hash(bundle),
        max_attempts=1,
    )
    return enqueue_job(tx, job.id)


def collect_runtime_garbage(ctx: AppContext) -> None:
    """Recovery hook: drop generations a crashed install left without a pointer.

    The loader already collected garbage before loading; this covers installs that crashed
    after start-up. It never touches the active generation, which may be loaded.
    """
    provided = loaded_bundle()
    if provided is not None:
        provided[1].collect_garbage()
