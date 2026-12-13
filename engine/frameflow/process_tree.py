"""Shutdown sweep over the sidecar's child processes.

Each direct child is killed through M2's ``kill_process_tree`` (R14); this module adds no
second kill implementation. Children started in their own POSIX session or process group
are still found, because psutil traverses parent links, not groups. Windows children stay
inside the Rust-owned Job Object as the final backstop.
"""

from __future__ import annotations

import os
import threading

import psutil

from frameflow.jobs.subprocess_runner import kill_process_tree

# Lifespan shutdown and the stdin watchdog may sweep at the same time; serialise them so
# the second sweep sees only what the first one left behind.
_sweep_lock = threading.Lock()


def terminate_descendants(root_pid: int | None = None, *, grace_s: float = 3.0) -> list[int]:
    """Kill every descendant of ``root_pid`` (default: this process), never the root itself.

    Returns the pids alive at the snapshot: direct children and their descendants.
    """
    root = os.getpid() if root_pid is None else root_pid
    with _sweep_lock:
        try:
            parent = psutil.Process(root)
            children = parent.children(recursive=False)
        except psutil.NoSuchProcess:
            return []
        snapshot: list[int] = []
        for child in children:
            snapshot.append(child.pid)
            try:
                snapshot.extend(p.pid for p in child.children(recursive=True))
            except psutil.NoSuchProcess:
                pass
        # One thread per child so the whole sweep takes about grace_s, not n * grace_s.
        threads = [
            threading.Thread(
                target=_kill_quietly, args=(child.pid, grace_s), name=f"sweep-{child.pid}"
            )
            for child in children
            if child.pid != root
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return [pid for pid in dict.fromkeys(snapshot) if pid != root]


def _kill_quietly(pid: int, grace_s: float) -> None:
    try:
        kill_process_tree(pid, grace_s=grace_s)
    except (psutil.Error, OSError):
        pass
