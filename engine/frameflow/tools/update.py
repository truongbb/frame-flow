"""yt-dlp update (job handler) and rollback (synchronous), serialized by one lock."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.db.repositories.tool_installs import (
    activate_tool_install,
    get_active_tool_install,
    insert_tool_install,
    list_tool_installs,
)
from frameflow.domain.hashing import sha256_file
from frameflow.domain.tools import ToolInstall
from frameflow.domain.types import new_id
from frameflow.errors import (
    ToolChecksumMismatch,
    ToolRollbackUnavailable,
    ToolSmokeTestFailed,
    ToolUpdateFailed,
    ToolUpdateInProgress,
)
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.tools.locks import LockTimeout, app_data_lock
from frameflow.tools.releases import ReleaseSource, parse_sha256sums
from frameflow.tools.ytdlp import TOOL, YtDlpTool, copy_executable, ytdlp_asset_name

SUMS_ASSET = "SHA2-256SUMS"
MAX_BINARY_BYTES = 100 * 1024 * 1024
MAX_SUMS_BYTES = 1024 * 1024
LOCK_TIMEOUT_S = 10.0


@contextmanager
def tool_operation_lock(app_data_dir: Path, *, timeout_s: float = LOCK_TIMEOUT_S) -> Iterator[None]:
    """Serializes update enqueue, baseline/update activation and rollback across processes."""
    try:
        with app_data_lock(
            Path(app_data_dir) / "tools" / TOOL / ".operation.lock", timeout_s=timeout_s
        ):
            yield
    except LockTimeout:
        raise ToolUpdateInProgress("Another yt-dlp operation is in progress", job_id=None) from None


def active_update_job_id(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT id FROM jobs WHERE kind='tool_update' AND state IN ('created','queued','running') "
        "ORDER BY created_at, id LIMIT 1"
    ).fetchone()
    return str(row[0]) if row else None


def install_verified(tool: YtDlpTool, install: ToolInstall) -> bool:
    path = tool.absolute_path(install)
    try:
        return path.is_file() and sha256_file(path) == install.sha256
    except OSError:
        return False


def rollback_candidate(conn: sqlite3.Connection, tool: YtDlpTool) -> ToolInstall | None:
    """Newest non-active install whose file exists and still matches its recorded hash."""
    installs = sorted(
        (i for i in list_tool_installs(conn, TOOL) if not i.is_active),
        key=lambda i: (i.installed_at, i.version),
        reverse=True,
    )
    return next((i for i in installs if install_verified(tool, i)), None)


def _smoke(
    run: Callable[[list[str]], subprocess.CompletedProcess[bytes]],
    argv: list[str],
    expected_version: str,
) -> None:
    try:
        cp = run(argv)
    except (OSError, subprocess.SubprocessError):
        raise ToolSmokeTestFailed("yt-dlp could not be started") from None
    if cp.returncode != 0 or cp.stdout.decode("utf-8", "replace").strip() != expected_version:
        raise ToolSmokeTestFailed("yt-dlp did not report the expected version")


def _same_version_install(
    conn: sqlite3.Connection, version: str, expected_sha256: str
) -> ToolInstall | None:
    """The recorded install of ``version``; any record with a different build is a conflict."""
    same = [i for i in list_tool_installs(conn, TOOL) if i.version == version]
    if any(i.sha256 != expected_sha256 for i in same):
        raise ToolUpdateFailed("A different build of this version is already installed")
    return same[0] if same else None


def _activate_installed(ctx: JobContext, tool: YtDlpTool, version: str) -> bool:
    """Switch to an intact copy of ``version`` that is already on this computer (no network)."""
    install = next(
        (
            i
            for i in list_tool_installs(ctx.db.connection(), TOOL)
            if i.version == version and install_verified(tool, i)
        ),
        None,
    )
    if install is None:
        return False
    ctx.progress(0.8, "Testing the new version")
    _smoke(
        lambda argv: ctx.run_subprocess(argv, timeout_s=60),
        tool.argv(install, "--version"),
        version,
    )
    with tool_operation_lock(ctx.app_data_dir), ctx.db.transaction() as tx:
        check_attempt_fence(
            tx.conn,
            job_id=ctx.job.id,
            attempt_id=ctx.attempt.id,
            input_snapshot_hash=ctx.job.input_snapshot_hash,
        )
        activate_tool_install(tx, TOOL, install.id)
    ctx.progress(1.0, f"Updated to {version}")
    return True


def handle_tool_update(
    ctx: JobContext, *, tool: YtDlpTool, releases: ReleaseSource
) -> HandlerOutcome:
    ctx.progress(0.05, "Checking for updates")
    wanted = (get_job_input(ctx.db.connection(), ctx.job.id) or {}).get("version")
    if isinstance(wanted, str) and _activate_installed(ctx, tool, wanted):
        return HandlerOutcome("completed")
    release = releases.by_version(wanted) if isinstance(wanted, str) else releases.latest()
    install_dir = tool.install_dir(release.version)  # rejects path-like tags before any write
    active = get_active_tool_install(ctx.db.connection(), TOOL)
    if active is not None and active.version == release.version and install_verified(tool, active):
        ctx.progress(1.0, "Already up to date")
        return HandlerOutcome("completed")
    asset = ytdlp_asset_name()
    if asset not in release.assets or SUMS_ASSET not in release.assets:
        raise ToolUpdateFailed("The release is missing the expected files")
    sums_path = ctx.work_dir / SUMS_ASSET
    releases.fetch(
        release.assets[SUMS_ASSET], sums_path, cancel=ctx.cancel, max_bytes=MAX_SUMS_BYTES
    )
    expected = parse_sha256sums(sums_path.read_text("utf-8", "replace")).get(asset)
    if expected is None:
        raise ToolChecksumMismatch("The release checksum list has no entry for this platform")
    ctx.progress(0.2, "Downloading yt-dlp")
    downloaded = ctx.work_dir / asset
    releases.fetch(release.assets[asset], downloaded, cancel=ctx.cancel, max_bytes=MAX_BINARY_BYTES)
    if sha256_file(downloaded) != expected:
        downloaded.unlink(missing_ok=True)
        raise ToolChecksumMismatch()
    ctx.cancel.raise_if_cancelled()
    existing = _same_version_install(ctx.db.connection(), release.version, expected)
    dest = install_dir / asset
    created_dir = not install_dir.exists()
    # Same published build: reuse an intact copy, or repair a missing/damaged one in place.
    reuse = existing is not None and install_verified(tool, existing)
    if existing is not None and tool.absolute_path(existing) != dest:
        raise ToolUpdateFailed("The installed copy of this version is in an unexpected place")
    registered = False
    try:
        if not reuse:
            copy_executable(downloaded, dest)
        ctx.progress(0.8, "Testing the new version")
        _smoke(
            lambda argv: ctx.run_subprocess(argv, timeout_s=60),
            tool.argv_for(dest, "--version"),
            release.version,
        )
        with tool_operation_lock(ctx.app_data_dir), ctx.db.transaction() as tx:
            check_attempt_fence(
                tx.conn,
                job_id=ctx.job.id,
                attempt_id=ctx.attempt.id,
                input_snapshot_hash=ctx.job.input_snapshot_hash,
            )
            # Re-read under the lock: another process may have registered this version.
            install = _same_version_install(tx.conn, release.version, expected)
            if install is None:
                install = insert_tool_install(
                    tx,
                    ToolInstall(
                        id=new_id(),
                        tool=TOOL,
                        version=release.version,
                        sha256=expected,
                        path=tool.relative_path(release.version, asset),
                        installed_at=tx.now_iso,
                        is_active=False,
                    ),
                )
            activate_tool_install(tx, TOOL, install.id)
            registered = True
    finally:
        if created_dir and not registered:
            shutil.rmtree(install_dir, ignore_errors=True)
    ctx.progress(1.0, f"Updated to {release.version}")
    return HandlerOutcome("completed")


def rollback_ytdlp(
    db: Database,
    tool: YtDlpTool,
    run: Callable[[list[str]], subprocess.CompletedProcess[bytes]],
) -> ToolInstall:
    with tool_operation_lock(tool.app_data_dir):
        conn = db.connection()
        job_id = active_update_job_id(conn)
        if job_id is not None:
            raise ToolUpdateInProgress("A yt-dlp update is queued or running", job_id=job_id)
        active = get_active_tool_install(conn, TOOL)
        candidate = rollback_candidate(conn, tool)
        if candidate is None:
            raise ToolRollbackUnavailable()
        _smoke(run, tool.argv(candidate, "--version"), candidate.version)
        with db.transaction() as tx:
            job_id = active_update_job_id(tx.conn)
            if job_id is not None:
                raise ToolUpdateInProgress("A yt-dlp update is queued or running", job_id=job_id)
            now_active = get_active_tool_install(tx.conn, TOOL)
            if (now_active.id if now_active else None) != (active.id if active else None):
                raise ToolUpdateInProgress("The active yt-dlp changed; try again", job_id=None)
            return activate_tool_install(tx, TOOL, candidate.id)
