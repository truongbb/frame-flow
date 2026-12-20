"""Install optional local-engine wheels into app data on first launch."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

_lock = threading.Lock()

def activate_runtime(resources_root: Path, app_root: Path, *, python_executable: Path) -> None:
    optional = resources_root / "runtime/optional"
    locks = sorted(optional.glob("*.lock.txt"))
    if not locks:
        return
    package_root = app_root / "runtime-packages"
    marker = package_root / ".installed.json"
    if marker.is_file():
        if str(package_root) not in sys.path:
            sys.path.insert(0, str(package_root))
        return
    if not _lock.acquire(blocking=False):
        return
    def install() -> None:
        try:
            package_root.mkdir(parents=True, exist_ok=True)
            for lock in locks:
                subprocess.run([str(python_executable), "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-deps", "--require-hashes", "--upgrade", "--target", str(package_root), "-r", str(lock)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            marker_tmp = marker.with_suffix(".tmp")
            marker_tmp.write_text(
                json.dumps({"version": 1, "extras": [p.stem for p in locks]}) + "\n"
            )
            marker_tmp.replace(marker)
        except (OSError, subprocess.CalledProcessError):
            marker.unlink(missing_ok=True)
        finally:
            _lock.release()
    threading.Thread(target=install, name="frameflow-optional-engines", daemon=True).start()
