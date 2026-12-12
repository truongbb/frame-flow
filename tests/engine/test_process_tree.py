import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from subprocess import PIPE

import psutil
import pytest
from fastapi.testclient import TestClient
from frameflow.api.app import create_app
from frameflow.process_tree import terminate_descendants

REPO = Path(__file__).resolve().parents[2]


def _gone(pid: int) -> bool:
    if not psutil.pid_exists(pid):
        return True
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_terminate_descendants_kills_new_session_grandchild():
    env = {**os.environ, "PYTHONPATH": str(REPO / "engine")}
    p = subprocess.Popen(
        [sys.executable, str(REPO / "tests/fixtures/process_tree/parent.py")],
        stdin=PIPE,
        stdout=PIPE,
        text=True,
        env=env,
    )
    try:
        assert p.stdout is not None and p.stdin is not None
        gpid = int(p.stdout.readline())
        assert psutil.pid_exists(gpid)
        p.stdin.close()
        assert p.wait(timeout=10) == 0
        assert _gone(gpid)
    finally:
        p.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM handlers are POSIX-only")
def test_terminate_descendants_kills_term_ignoring_child_after_grace():
    code = (
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print('ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    child = subprocess.Popen([sys.executable, "-c", code], stdout=PIPE, text=True)
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
        started = time.monotonic()
        swept = terminate_descendants(grace_s=1.0)
        elapsed = time.monotonic() - started
        assert child.pid in swept
        assert child.wait(timeout=5) is not None
        assert elapsed < 1.0 + 2
    finally:
        child.kill()


def test_terminate_descendants_delegates_to_kill_process_tree(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    seen: list[tuple[int, float]] = []
    monkeypatch.setattr(
        "frameflow.process_tree.kill_process_tree",
        lambda pid, *, grace_s: seen.append((pid, grace_s)),
    )
    try:
        swept = terminate_descendants(grace_s=1.5)
        assert (child.pid, 1.5) in seen
        assert os.getpid() not in [p for p, _ in seen]
        assert child.pid in swept and os.getpid() not in swept
    finally:
        child.kill()
        child.wait()


def test_terminate_descendants_kills_children_concurrently(monkeypatch):
    children = [
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) for _ in range(3)
    ]
    active = 0
    peak = 0
    lock = threading.Lock()

    def slow_kill(pid: int, *, grace_s: float) -> None:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.3)
        with lock:
            active -= 1

    monkeypatch.setattr("frameflow.process_tree.kill_process_tree", slow_kill)
    try:
        terminate_descendants(grace_s=0.5)
        assert peak == 3
    finally:
        for c in children:
            c.kill()
            c.wait()


def test_terminate_descendants_with_missing_root_returns_empty():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert terminate_descendants(p.pid) == []


def test_lifespan_shutdown_sweeps_descendants(app_context, sidecar_settings, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(
        "frameflow.api.app.terminate_descendants", lambda *a, **k: calls.append(1) or []
    )
    with TestClient(create_app(sidecar_settings, context=app_context)):
        assert calls == []
    assert calls == [1]


class _Server:
    should_exit = False


def test_stdin_watchdog_requests_exit_and_sweeps_without_waiting_for_lifespan():
    from frameflow.sidecar import run_stdin_watchdog

    server = _Server()
    finished = threading.Event()
    swept = threading.Event()
    exits: list[int] = []
    t = threading.Thread(
        target=run_stdin_watchdog,
        args=(io.BytesIO(b""), server, finished),
        kwargs={
            "sweep": lambda: swept.set(),
            "sweep_delay_s": 0.05,
            "exit_after_s": 0.5,
            "hard_exit": exits.append,
        },
    )
    started = time.monotonic()
    t.start()
    assert swept.wait(2)  # sweep starts although `finished` (lifespan) never settles
    assert time.monotonic() - started < 0.5
    assert server.should_exit is True
    t.join(3)
    assert exits == [0]  # the hard-exit fallback still fires when shutdown stalls


def test_stdin_watchdog_skips_hard_exit_when_server_finishes():
    from frameflow.sidecar import run_stdin_watchdog

    finished = threading.Event()
    finished.set()
    exits: list[int] = []
    run_stdin_watchdog(
        io.BytesIO(b""),
        _Server(),
        finished,
        sweep=lambda: None,
        sweep_delay_s=0.0,
        exit_after_s=0.5,
        hard_exit=exits.append,
    )
    assert exits == []
