import os
from pathlib import Path
from typing import TextIO

from frameflow.errors import WorkerLocked

__all__ = ["WorkerLock", "WorkerLocked"]


class WorkerLock:
    def __init__(self, app_data_dir: Path) -> None:
        self.path = Path(app_data_dir) / "worker.lock"
        self._file: TextIO | None = None

    def acquire(self) -> None:
        if self._file is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = self.path.open("a+")
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                f.write("\0")
                f.flush()
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise WorkerLocked("Another FrameFlow worker owns the lock")
        self._file = f

    def release(self) -> None:
        if self._file is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None
