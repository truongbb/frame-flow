"""Child processes must never share the pipe the stdin watchdog is blocked on.

On Windows a synchronous pipe serialises every operation, so a child that merely inspects its
inherited stdin while the watchdog waits in ``read()`` hangs at startup (CPython bpo-34780).
That is how the first-launch library install stayed on "installing" forever.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

from frameflow import optional_runtime

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "engine/frameflow"

# The watchdog role is played by a thread blocked on the parent's pipe. The child is started the
# way a third-party library would do it: without choosing a stdin.
DRIVER = """
import subprocess, sys, threading, time
from frameflow.sidecar import detach_parent_stdin
parent = detach_parent_stdin()
seen = []
reader = threading.Thread(target=lambda: seen.append(parent.read()), daemon=True)
reader.start()
time.sleep(0.3)
child = subprocess.run(
    [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"],
    stdout=subprocess.PIPE, text=True, timeout=20,
)
print("child", child.stdout.strip(), "watchdog-waiting", reader.is_alive(), flush=True)
reader.join(20)
print("eof", seen, flush=True)
"""


def test_children_do_not_inherit_the_pipe_the_watchdog_reads():
    process = subprocess.Popen(
        [sys.executable, "-c", DRIVER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(REPO / "engine")},
    )
    try:
        assert process.stdin is not None and process.stdout is not None
        # The parent keeps its end open: only a detached child can finish now.
        assert process.stdout.readline().strip() == "child '' watchdog-waiting True"
        process.stdin.close()
        assert process.stdout.readline().strip() == "eof [b'']"
        assert process.wait(timeout=20) == 0
    finally:
        process.kill()
        process.wait()


def test_library_install_gives_pip_its_own_stdin(monkeypatch):
    seen = {}
    monkeypatch.setattr(optional_runtime.subprocess, "run", lambda argv, **kw: seen.update(kw))
    optional_runtime._run_pip(["python", "-m", "pip"])
    assert seen["stdin"] is subprocess.DEVNULL


def test_every_engine_subprocess_chooses_its_stdin():
    missing = []
    for path in sorted(ENGINE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
                and node.func.attr in {"run", "Popen", "call", "check_call", "check_output"}
                # A ``**kwargs`` call (subprocess_runner) sets stdin in the shared dict.
                and not any(k.arg in {"stdin", "input", None} for k in node.keywords)
            ):
                missing.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert missing == []
