"""Sidecar stand-in: spawns a detached sleeping child, prints its pid, sweeps on stdin EOF."""

import subprocess
import sys

from frameflow.process_tree import terminate_descendants


def main() -> int:
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)  # type: ignore[call-overload]
    print(child.pid, flush=True)
    sys.stdin.read()
    terminate_descendants(grace_s=1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
