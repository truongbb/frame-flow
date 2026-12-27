"""The one cancellable, argv-only subprocess runner used by job handlers.

Every invocation owns its process tree: on POSIX the child starts a new session
(its own process group), on Windows it is assigned to a dedicated Job Object with
KILL_ON_JOB_CLOSE. The group/job handle is kept until the pipes are drained, so
descendants are killed even after the direct child has exited.
"""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Protocol

import psutil

from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.priority import background_flags, lower_priority

POLL_S = 0.1
EOF_GRACE_S = 1.0
STDERR_TAIL_BYTES = 1024 * 1024
MAX_CALLBACK_LINE_BYTES = 64 * 1024
MAX_PENDING_CALLBACK_LINES = 128


class SubprocessOutputTooLarge(RuntimeError):
    pass


class ProcessOwnership(Protocol):
    def terminate(self, *, grace_s: float = 3.0) -> None: ...

    def close(self) -> None: ...


class _PosixGroup:
    def __init__(self, pgid: int) -> None:
        self.pgid = pgid

    def _alive(self) -> bool:
        try:
            os.killpg(self.pgid, 0)
        except (ProcessLookupError, PermissionError):
            return False
        return True

    def terminate(self, *, grace_s: float = 3.0) -> None:
        try:
            os.killpg(self.pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        deadline = time.monotonic() + grace_s
        while time.monotonic() < deadline:
            if not self._alive():
                return
            time.sleep(0.05)
        try:
            os.killpg(self.pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def close(self) -> None:
        pass


if sys.platform == "win32":  # pragma: no cover - Windows only

    class _WindowsJob:  # pragma: no cover - exercised on Windows only
        def __init__(self) -> None:
            import ctypes
            from ctypes import wintypes

            self._ctypes = ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k32 = kernel32
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
            self.handle = handle

            class _BasicLimit(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class _IoCounters(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class _ExtendedLimit(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BasicLimit),
                    ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = _ExtendedLimit()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(
                handle, 9, ctypes.byref(info), ctypes.sizeof(info)
            ):
                kernel32.CloseHandle(handle)
                raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")

        def assign(self, pid: int) -> None:
            process = self._k32.OpenProcess(0x0001 | 0x0100, False, pid)  # TERMINATE | SET_QUOTA
            if not process:
                raise OSError(self._ctypes.get_last_error(), "OpenProcess failed")
            try:
                if not self._k32.AssignProcessToJobObject(self.handle, process):
                    raise OSError(self._ctypes.get_last_error(), "AssignProcessToJobObject failed")
            finally:
                self._k32.CloseHandle(process)

        def terminate(self, *, grace_s: float = 3.0) -> None:
            if self.handle:
                self._k32.TerminateJobObject(self.handle, 1)

        def close(self) -> None:
            if self.handle:
                self._k32.CloseHandle(self.handle)
                self.handle = None


def kill_process_tree(
    pid: int, *, grace_s: float = 3.0, ownership: ProcessOwnership | None = None
) -> None:
    """Kill a process and all of its descendants.

    With an ownership handle the saved POSIX group / Windows Job Object is terminated,
    even when the group leader has already exited. Without one, psutil traversal is a
    best effort for legacy callers only.
    """
    if ownership is not None:
        ownership.terminate(grace_s=grace_s)
        return
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    try:
        procs = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        procs = [root]
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=grace_s)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(alive, timeout=grace_s)


class _Reader(threading.Thread):
    def __init__(
        self,
        stream: IO[bytes],
        *,
        cap: int | None,
        tail: int | None,
        lines: queue.Queue[str] | None = None,
    ) -> None:
        super().__init__(daemon=True)
        self.stream = stream
        self.cap = cap
        self.tail = tail
        self.chunks: list[bytes] = []
        self.size = 0
        self.overflow = False
        self.error: BaseException | None = None
        self.eof = threading.Event()
        self.lines = lines

    def _emit_line(self, line: bytes) -> None:
        if self.lines is None:
            return
        value = line.decode("utf-8", "replace").rstrip("\r")
        try:
            self.lines.put_nowait(value)
        except queue.Full:
            # A noisy child must not block pipe draining or grow memory without bound.
            # Callback lines are advisory; captured stdout/stderr still retain their normal contract.
            try:
                self.lines.get_nowait()
            except queue.Empty:
                pass
            try:
                self.lines.put_nowait(value)
            except queue.Full:
                pass

    def run(self) -> None:
        pending = b""
        dropping_line = False
        try:
            while True:
                block = self.stream.read1(65536) if hasattr(self.stream, "read1") else b""
                if not block:
                    break
                self.size += len(block)
                if self.cap is not None and self.size > self.cap:
                    self.overflow = True
                    break
                self.chunks.append(block)
                if self.lines is not None:
                    pending += block
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        if not dropping_line and len(line) <= MAX_CALLBACK_LINE_BYTES:
                            self._emit_line(line)
                        dropping_line = False
                    if len(pending) > MAX_CALLBACK_LINE_BYTES:
                        pending = b""
                        dropping_line = True
                if self.tail is not None:
                    data = b"".join(self.chunks)
                    if len(data) > self.tail:
                        data = data[-self.tail :]
                    self.chunks = [data]
        except (OSError, ValueError) as exc:
            self.error = exc
        finally:
            if pending and not dropping_line:
                self._emit_line(pending)
            self.eof.set()

    def data(self) -> bytes:
        return b"".join(self.chunks)


def _spawn(
    argv: list[str], env: dict[str, str] | None, cwd: Path | None
) -> tuple[subprocess.Popen[bytes], ProcessOwnership]:
    common: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
        "env": env,
        "cwd": str(cwd) if cwd is not None else None,
    }
    if sys.platform == "win32":  # pragma: no cover - Windows only
        job = _WindowsJob()
        # Remain suspended until owned by the Job Object; never open a console.
        flags = 0x00000004 | 0x00000200 | background_flags()
        try:
            proc = subprocess.Popen(argv, creationflags=flags, **common)  # type: ignore[call-overload]
        except BaseException:
            job.close()
            raise
        try:
            job.assign(proc.pid)
            psutil.Process(proc.pid).resume()
        except BaseException:
            proc.kill()
            job.close()
            raise
        return proc, job
    proc = subprocess.Popen(argv, start_new_session=True, **common)  # type: ignore[call-overload]
    lower_priority(proc.pid)
    return proc, _PosixGroup(proc.pid)


def run_cancellable_subprocess(
    argv: list[str],
    *,
    cancel: CancelToken,
    timeout_s: float | None = None,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    max_stdout_bytes: int = 64 * 1024 * 1024,
    on_spawn: Callable[[int], None] | None = None,
    on_output_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise TypeError("argv must be a non-empty list of strings")
    cancel.raise_if_cancelled()
    start = time.monotonic()
    deadline = start + timeout_s if timeout_s is not None else None
    proc, ownership = _spawn(argv, env, cwd)
    assert proc.stdout is not None and proc.stderr is not None
    lines: queue.Queue[str] | None = (
        queue.Queue(maxsize=MAX_PENDING_CALLBACK_LINES) if on_output_line else None
    )
    out = _Reader(proc.stdout, cap=max_stdout_bytes, tail=None, lines=lines)
    err = _Reader(proc.stderr, cap=None, tail=STDERR_TAIL_BYTES, lines=lines)
    out.start()
    err.start()
    if on_spawn is not None:
        on_spawn(proc.pid)
    exited_at: float | None = None
    try:
        while True:
            now = time.monotonic()
            if cancel.is_cancelled():
                kill_process_tree(proc.pid, grace_s=1.0, ownership=ownership)
                raise JobCancelled()
            # Run callbacks on the worker thread: SQLite connections cannot move to a pipe reader.
            if lines is not None and on_output_line is not None:
                for _ in range(MAX_PENDING_CALLBACK_LINES):
                    try:
                        on_output_line(lines.get_nowait())
                    except queue.Empty:
                        break
            if out.overflow or out.error or err.error:
                kill_process_tree(proc.pid, grace_s=1.0, ownership=ownership)
                if out.overflow:
                    raise SubprocessOutputTooLarge("Subprocess output exceeded the limit")
                raise OSError("Failed to read subprocess output")
            if deadline is not None and now >= deadline:
                kill_process_tree(proc.pid, grace_s=1.0, ownership=ownership)
                raise subprocess.TimeoutExpired(argv, timeout_s or 0.0)
            if proc.poll() is not None:
                if exited_at is None:
                    exited_at = now
                if out.eof.is_set() and err.eof.is_set():
                    if lines is not None and on_output_line is not None:
                        while not lines.empty():
                            on_output_line(lines.get_nowait())
                    break
                if now - exited_at >= EOF_GRACE_S:
                    # A descendant inherited the pipes and outlived the direct child.
                    kill_process_tree(proc.pid, grace_s=1.0, ownership=ownership)
                    raise subprocess.TimeoutExpired(argv, timeout_s or EOF_GRACE_S)
            time.sleep(POLL_S)
    finally:
        if proc.poll() is None or not (out.eof.is_set() and err.eof.is_set()):
            kill_process_tree(proc.pid, grace_s=0.5, ownership=ownership)
        elif sys.platform != "win32":
            # The direct child exited cleanly; still remove any surviving group member.
            # (On Windows, closing the Job Object below kills survivors.)
            ownership.terminate(grace_s=0.2)
        end = time.monotonic() + 1.0
        for reader in (out, err):
            reader.join(max(0.0, end - time.monotonic()))
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        ownership.close()
    return subprocess.CompletedProcess(argv, proc.returncode, out.data(), err.data())
