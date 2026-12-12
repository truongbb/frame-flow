"""The standalone yt-dlp executable, installed per version under app data."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from frameflow.db.connection import Database
from frameflow.db.repositories.tool_installs import (
    activate_tool_install,
    get_active_tool_install,
    insert_tool_install,
)
from frameflow.domain.hashing import sha256_file
from frameflow.domain.tools import ToolInstall
from frameflow.domain.types import new_id
from frameflow.errors import ToolNotInstalled, ToolUpdateFailed
from frameflow.security.paths import normalize_rel_path

log = logging.getLogger(__name__)

YTDLP_ASSET_NAMES: Mapping[str, str] = {
    "darwin": "yt-dlp_macos",
    "win32": "yt-dlp.exe",
    "linux": "yt-dlp_linux",
}
TOOL: Literal["yt-dlp"] = "yt-dlp"


def _version_ok(version: str) -> bool:
    import re

    return re.fullmatch(r"\d{4}\.\d{2}\.\d{2}(\.\d+)?", version) is not None


def ytdlp_asset_name() -> str:
    try:
        return YTDLP_ASSET_NAMES[sys.platform]
    except KeyError:
        raise ToolNotInstalled(f"yt-dlp is not available for {sys.platform}") from None


def default_launcher(path: Path) -> list[str]:
    return [str(path)]


@dataclass(frozen=True)
class YtDlpTool:
    app_data_dir: Path
    launcher: Callable[[Path], list[str]] = field(default=default_launcher)

    @property
    def root(self) -> Path:
        return self.app_data_dir / "tools" / TOOL

    def install_dir(self, version: str) -> Path:
        if not _version_ok(version):
            raise ToolUpdateFailed("The release has an invalid version tag")
        return self.root / version

    def relative_path(self, version: str, asset: str) -> str:
        return normalize_rel_path(f"tools/{TOOL}/{version}/{asset}")

    def absolute_path(self, install: ToolInstall) -> Path:
        return self.app_data_dir.joinpath(*normalize_rel_path(install.path).split("/"))

    def require_active(self, conn: sqlite3.Connection) -> ToolInstall:
        install = get_active_tool_install(conn, TOOL)
        if install is None or not self.absolute_path(install).is_file():
            raise ToolNotInstalled("yt-dlp is not installed")
        return install

    def argv(self, install: ToolInstall, *args: str) -> list[str]:
        return self.argv_for(self.absolute_path(install), *args)

    def argv_for(self, path: Path, *args: str) -> list[str]:
        return [*self.launcher(path), *args]


def copy_executable(src: Path, dest: Path) -> None:
    """Copy via a temp file and atomic replace; mark executable."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{new_id()}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def install_baseline_ytdlp(
    db: Database,
    tool: YtDlpTool,
    bundled_tools_dir: Path | None,
    run: Callable[[list[str]], subprocess.CompletedProcess[bytes]],
) -> ToolInstall | None:
    """First-launch copy of the bundled yt-dlp; no-op once any version is active."""
    from frameflow.tools.update import tool_operation_lock

    if bundled_tools_dir is None or get_active_tool_install(db.connection(), TOOL) is not None:
        return None
    asset = ytdlp_asset_name()
    src = bundled_tools_dir / asset
    if not src.is_file():
        log.warning("Bundled yt-dlp not found; source downloads stay unavailable until updated")
        return None
    try:
        cp = run(tool.argv_for(src, "--version"))
    except (OSError, subprocess.SubprocessError):
        log.warning("Bundled yt-dlp could not be started")
        return None
    version = cp.stdout.decode("utf-8", "replace").strip()
    if cp.returncode != 0 or not _version_ok(version):
        log.warning("Bundled yt-dlp reported an unusable version")
        return None
    dest = tool.install_dir(version) / asset
    copy_executable(src, dest)
    digest = sha256_file(dest)
    with tool_operation_lock(tool.app_data_dir), db.transaction() as tx:
        if get_active_tool_install(tx.conn, TOOL) is not None:
            return None
        install = insert_tool_install(
            tx,
            ToolInstall(
                id=new_id(),
                tool=TOOL,
                version=version,
                sha256=digest,
                path=tool.relative_path(version, asset),
                installed_at=tx.now_iso,
                is_active=False,
            ),
        )
        return activate_tool_install(tx, TOOL, install.id)
