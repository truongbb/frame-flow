"""Repository-wide pytest hooks: pending-milestone markers and FFmpeg availability."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest


def _ffmpeg_available() -> bool:
    exe = ".exe" if sys.platform == "win32" else ""
    configured = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
    if configured:
        root = Path(configured)
        return (root / f"ffmpeg{exe}").is_file() and (root / f"ffprobe{exe}").is_file()
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    has_ffmpeg = _ffmpeg_available()
    for item in items:
        pending = item.get_closest_marker("pending_milestone")
        if pending is not None:
            name = pending.args[0] if pending.args else "a later milestone"
            item.add_marker(pytest.mark.xfail(reason=f"owned by {name}", strict=True))
        if item.get_closest_marker("requires_ffmpeg") is not None and not has_ffmpeg:
            item.add_marker(pytest.mark.skip(reason="FFmpeg/ffprobe not available"))
