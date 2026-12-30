"""Files of the watermark and subtitle style libraries."""

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from pydantic import BaseModel, ValidationError

from frameflow.domain.hashing import sha256_file
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    PathOutsideProject,
    PresetAssetCorrupt,
    ValidationFailed,
)
from frameflow.media.assets import AssetKind, store_validated_upload
from frameflow.security.paths import normalize_rel_path, resolve_existing_project_file

LibraryRoot = Literal["watermarks", "styles"]
LIBRARY_ROOTS: dict[LibraryRoot, str] = {
    "watermarks": "library/watermarks",
    "styles": "library/styles",
}
NAME_MAX = 120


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


@dataclass(frozen=True)
class StoredLibraryFile:
    """A file written under the library folder (its path is relative to the app data dir)."""

    rel_path: str
    path: Path
    sha256: str
    size_bytes: int

    def unlink(self) -> None:
        self.path.unlink(missing_ok=True)


def store_library_upload(
    app_data_dir: Path, upload: BinaryIO, kind: AssetKind, root: LibraryRoot, item_id: str
) -> StoredLibraryFile:
    """Validate an uploaded image or font and store it as ``<root>/<item id>-<uuid><ext>``.

    A fresh name on every call: an edit never overwrites the file the old row still points at.
    """
    directory = Path(app_data_dir) / LIBRARY_ROOTS[root]
    dest, validated = store_validated_upload(upload, kind, directory, f"{item_id}-{new_id()}")
    return StoredLibraryFile(
        rel_path=f"{LIBRARY_ROOTS[root]}/{dest.name}",
        path=dest,
        sha256=validated.sha256,
        size_bytes=validated.size_bytes,
    )


def verify_project_file(project_root: Path, rel_path: str, *, sha256: str, size_bytes: int) -> Path:
    """The project file behind an artifact, only when it still has the recorded size and hash."""
    src = resolve_existing_project_file(project_root, rel_path)
    if src.stat().st_size != size_bytes or sha256_file(src) != sha256:
        raise ArtifactMissing("The artifact file changed on disk")
    return src


def copy_into_library(
    app_data_dir: Path, src: Path, root: LibraryRoot, item_id: str, *, sha256: str
) -> StoredLibraryFile:
    """Copy a verified file into the library as ``<root>/<item id>-<uuid><suffix>``.

    The copy is written next to its final name, flushed, renamed and hashed again; a failed copy
    leaves no file behind.
    """
    directory = Path(app_data_dir) / LIBRARY_ROOTS[root]
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{item_id}-{new_id()}{src.suffix.lower()}"
    tmp = directory / f".copy-{new_id()}"
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as output, src.open("rb") as source:
            shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp, dest)
        if sha256_file(dest) != sha256:
            raise ArtifactMissing("The copied file does not match its hash")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        tmp.unlink(missing_ok=True)
    return StoredLibraryFile(
        rel_path=f"{LIBRARY_ROOTS[root]}/{dest.name}",
        path=dest,
        sha256=sha256,
        size_bytes=dest.stat().st_size,
    )


def remove_library_file(app_data_dir: Path, rel_path: str | None, root: LibraryRoot) -> None:
    """Delete a library file; a path outside the library folder is left alone."""
    if rel_path is None:
        return
    path = safe_library_file(app_data_dir, rel_path, root)
    if path is not None:
        path.unlink(missing_ok=True)


MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ttc": "font/collection",
}


def library_file_to_serve(
    app_data_dir: Path, rel_path: str, root: LibraryRoot, *, size_bytes: int, what: str
) -> tuple[Path, str]:
    """The stored file and its media type, ready to serve.

    A row that points outside its library folder is a corrupt entry (``PresetAssetCorrupt``); a
    missing or resized file is ``ArtifactMissing``.
    """
    path = safe_library_file(app_data_dir, rel_path, root)
    if path is None:
        raise PresetAssetCorrupt(f"The {what} file is outside the library")
    if not path.is_file():
        raise ArtifactMissing(f"The {what} file is missing")
    if path.stat().st_size != size_bytes:
        raise ArtifactMissing(f"The {what} file changed")
    return path, MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def clean_library_name(value: str) -> str:
    """The trimmed name, or ``ValidationFailed`` when it is empty, too long or holds a NUL."""
    name = value.strip()
    # SQLite's length() stops at a NUL, so the table would refuse the name.
    if not name or len(name) > NAME_MAX or "\0" in name:
        raise ValidationFailed(
            "The name is invalid", field_errors={"name": [f"1 to {NAME_MAX} characters"]}
        )
    return name


def unique_library_name(base: str, taken: Callable[[str], bool]) -> str:
    """``base``, or ``base (2)``, ``base (3)`` ... for the first free name."""
    if not taken(base):
        return base
    n = 2
    while True:
        suffix = f" ({n})"
        candidate = base[: NAME_MAX - len(suffix)] + suffix
        if not taken(candidate):
            return candidate
        n += 1


def parse_form_json[M: BaseModel](model: type[M], raw: str, *, field: str = "data") -> M:
    """Parse the JSON of a multipart ``data`` field, or raise ``ValidationFailed`` with its errors."""
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        raise ValidationFailed("Invalid data", field_errors=validation_errors(exc, field)) from exc


def validation_errors(exc: ValidationError, field: str = "data") -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    for err in exc.errors():
        path = ".".join([field, *(str(p) for p in err["loc"])])
        errors.setdefault(path, []).append(err["msg"])
    return errors
