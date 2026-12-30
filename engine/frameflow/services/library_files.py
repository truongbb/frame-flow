"""Files of the watermark and subtitle style libraries."""

from pathlib import Path
from typing import Literal

from frameflow.errors import PathOutsideProject
from frameflow.security.paths import normalize_rel_path

LibraryRoot = Literal["watermarks", "styles"]
LIBRARY_ROOTS: dict[LibraryRoot, str] = {
    "watermarks": "library/watermarks",
    "styles": "library/styles",
}


def safe_library_file(app_data_dir: Path, rel_path: str, root: LibraryRoot) -> Path | None:
    """The library file, only when ``rel_path`` is well formed and inside the library's folder.

    Returns the resolved path (the file itself may be missing), or ``None`` for a malformed or
    out-of-root ``rel_path`` (traversal, symlink escape). Never raises ``PathOutsideProject``.
    Same rules as ``services.voices.safe_voice_file``.
    """
    try:
        # Only the app data dir itself may be a link: a library folder linked elsewhere is not trusted.
        base = Path(app_data_dir).resolve()
        resolved = (base / normalize_rel_path(rel_path)).resolve()
    except (PathOutsideProject, OSError, RuntimeError):
        return None
    return resolved if resolved.is_relative_to(base / LIBRARY_ROOTS[root]) else None
