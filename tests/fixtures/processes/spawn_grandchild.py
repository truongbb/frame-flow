"""Child for cancellation tests: spawns a sleeping grandchild, records both pids, sleeps."""

import os
import subprocess
import sys
import time


def main() -> int:
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {grandchild.pid}\n")
    time.sleep(60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
