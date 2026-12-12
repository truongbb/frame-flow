"""Small helpers shared by media tests."""

from __future__ import annotations

import subprocess
import sys

from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess


def plain_run(
    argv: list[str], *, timeout_s: float | None = None, **_: object
) -> subprocess.CompletedProcess[bytes]:
    return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=timeout_s)


def generate(ffmpeg: str, dest, *args: str) -> None:
    cp = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args, str(dest)],
        capture_output=True,
        check=False,
    )
    if cp.returncode != 0:
        sys.stderr.write(cp.stderr.decode("utf-8", "replace"))
        raise RuntimeError(f"ffmpeg fixture generation failed for {dest}")


def moov_before_mdat(path) -> bool:
    """Scan top-level MP4 boxes; faststart files put moov before mdat."""
    with open(path, "rb") as f:
        while True:
            header = f.read(8)
            if len(header) < 8:
                return False
            size = int.from_bytes(header[:4], "big")
            kind = header[4:8]
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size == 1:
                size = int.from_bytes(f.read(8), "big")
                f.seek(size - 16, 1)
            elif size == 0:
                return False
            else:
                f.seek(size - 8, 1)
