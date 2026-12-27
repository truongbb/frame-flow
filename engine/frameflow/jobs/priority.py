"""Heavy work gives way to the rest of the computer.

A lower priority costs nothing while the machine is idle; under load the app's window, the browser
and everything else are served first, so a long queue of videos never makes the computer unusable.
"""

from __future__ import annotations

import os
import subprocess
import sys

NICENESS = 10
# CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
_WINDOWS_FLAGS = 0x08000000 | 0x00004000


def background_flags() -> int:
    """``creationflags`` for a heavy child process; its own children inherit the priority."""
    return _WINDOWS_FLAGS if sys.platform == "win32" else 0


def lower_priority(pid: int) -> None:
    """POSIX only (Windows sets it at creation). A child that has already ended needs nothing."""
    if sys.platform == "win32":
        return
    try:
        os.setpriority(os.PRIO_PROCESS, pid, NICENESS)
    except OSError:
        pass


def run_background(argv: list[str], *, timeout_s: float) -> subprocess.CompletedProcess[bytes]:
    """``subprocess.run`` with captured output, for short helpers outside the job runner."""
    with subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=background_flags(),
    ) as process:
        lower_priority(process.pid)
        try:
            out, err = process.communicate(timeout=timeout_s)
        except BaseException:
            process.kill()
            raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def inference_threads() -> int:
    """CPU threads for a PyTorch model inside this process: leaves two for everything else."""
    import psutil

    logical = os.cpu_count() or 1
    physical = psutil.cpu_count(logical=False) or logical
    return max(1, min(physical, logical - 2))


def limit_torch_threads(torch: object) -> None:
    """Only ever lowers PyTorch's own choice."""
    limit = inference_threads()
    if torch.get_num_threads() > limit:  # type: ignore[attr-defined]
        torch.set_num_threads(limit)  # type: ignore[attr-defined]
