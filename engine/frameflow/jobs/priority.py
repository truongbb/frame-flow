"""Heavy work gives way to the rest of the computer.

A lower priority costs nothing while the machine is idle; under load the app's window, the browser
and everything else are served first, so a long queue of videos never makes the computer unusable.
"""

from __future__ import annotations

import os
import subprocess
import sys
import weakref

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


def physical_cores() -> int:
    """Physical processor cores (logical ones when the platform does not report them)."""
    import psutil

    logical = os.cpu_count() or 1
    return max(1, psutil.cpu_count(logical=False) or logical)


def inference_threads() -> int:
    """CPU threads for a PyTorch model inside this process: leaves two for everything else."""
    logical = os.cpu_count() or 1
    return max(1, min(physical_cores(), logical - 2))


# PyTorch's own thread choice, per torch module, before FrameFlow first changed it.
_torch_own_threads: weakref.WeakKeyDictionary[object, int] = weakref.WeakKeyDictionary()


def _own_torch_threads(torch: object) -> int:
    current = int(torch.get_num_threads())  # type: ignore[attr-defined]
    try:
        return _torch_own_threads.setdefault(torch, current)
    except TypeError:  # not weak-referenceable: only ever lower
        return current


def limit_torch_threads(torch: object) -> None:
    """Never above PyTorch's own choice; within it, the current job's CPU thread share.

    Depending on the build the count applies to the whole process (native thread pool) or to
    the calling thread (OpenMP), so it is set again at every model load from the loading job's
    share rather than once per process.
    """
    from frameflow.media.compute import job_cpu_threads

    own = _own_torch_threads(torch)
    limit = max(1, min(own, inference_threads(), job_cpu_threads()))
    if torch.get_num_threads() != limit:  # type: ignore[attr-defined]
        torch.set_num_threads(limit)  # type: ignore[attr-defined]
