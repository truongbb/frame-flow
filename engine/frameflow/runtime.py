"""Which Python runtime the engine runs in, where FFmpeg came from, and whether it is intact.

FFmpeg itself is located only by M2's ``frameflow.media.tools.resolve_ffmpeg_tools`` (R1);
this module reports on the result and never searches PATH on its own.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.config import SidecarSettings
from frameflow.media.tools import FfmpegTools

FfmpegSource = Literal["bundled", "path", "missing"]
FfmpegIntegrity = Literal["verified", "mismatch", "unpinned"]

PINS_FILE = "PINS.json"
_CHUNK = 1024 * 1024


class RuntimeInfo(ApiModel):
    mechanism: Literal["pyinstaller", "pbs-uv", "dev"]
    python_version: str
    executable: str
    utf8_mode: bool


def detect_runtime(env: Mapping[str, str] | None = None) -> RuntimeInfo:
    """sys.frozen -> pyinstaller; FRAMEFLOW_RUNTIME_MECHANISM == "pbs-uv" -> pbs-uv; else dev."""
    values = os.environ if env is None else env
    mechanism: Literal["pyinstaller", "pbs-uv", "dev"]
    if getattr(sys, "frozen", False):
        mechanism = "pyinstaller"
    elif values.get("FRAMEFLOW_RUNTIME_MECHANISM") == "pbs-uv":
        mechanism = "pbs-uv"
    else:
        mechanism = "dev"
    return RuntimeInfo(
        mechanism=mechanism,
        python_version=platform.python_version(),
        executable=sys.executable,
        utf8_mode=bool(sys.flags.utf8_mode),
    )


def ffmpeg_source(settings: SidecarSettings, tools: FfmpegTools) -> FfmpegSource:
    """Where ffmpeg came from; a configured directory is authoritative (no PATH fallback)."""
    if tools.ffmpeg is None:
        return "missing"
    return "bundled" if settings.ffmpeg_dir is not None else "path"


def _exe(name: str) -> str:
    if name.lower().endswith(".dll"):  # the libraries both Windows programs share, listed by full name
        return name
    return f"{name}.exe" if sys.platform == "win32" else name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_ffmpeg_integrity(tools: FfmpegTools, ffmpeg_dir: Path | None) -> FfmpegIntegrity:
    """Compare the bundled binaries with ``<ffmpeg_dir>/PINS.json``.

    ``unpinned`` when no directory is configured or it carries no PINS.json. A PINS.json
    that cannot be read, lists nothing, or names a missing or different file is a
    ``mismatch``: a damaged pin record must never read as verified.
    """
    if ffmpeg_dir is None:
        return "unpinned"
    pins_path = ffmpeg_dir / PINS_FILE
    if not pins_path.exists():
        return "unpinned"
    try:
        pins = json.loads(pins_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return "mismatch"
    if not isinstance(pins, dict):
        return "mismatch"
    resolved = {"ffmpeg": tools.ffmpeg, "ffprobe": tools.ffprobe}
    checked = 0
    for name, entry in pins.items():
        if not isinstance(entry, dict) or "sha256" not in entry:
            continue  # e.g. "version"
        expected = entry["sha256"]
        path = resolved.get(name, ffmpeg_dir / _exe(name))
        if not isinstance(expected, str) or path is None or not path.is_file():
            return "mismatch"
        try:
            if _sha256(path) != expected.lower():
                return "mismatch"
        except OSError:
            return "mismatch"
        checked += 1
    return "verified" if checked else "mismatch"
