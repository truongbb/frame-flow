"""On-disk layout of the ML runtime: the bundled lock manifest and the installed generations.

    <root>/active.json                       pointer to the one generation in use
    <root>/generations/<lock16>-<n>/         never reused, never renamed
        site-packages/                       `uv pip install --target` output
        inventory.json                       every file: path, size, sha256
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Literal

import portalocker
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

INVENTORY = "inventory.json"
SITE_PACKAGES = "site-packages"
# Files that can execute code or load native code; any of them outside the inventory is damage.
GUARDED_SUFFIXES = frozenset({".py", ".pyd", ".so", ".dylib", ".pth"})
_GENERATION_NAME = re.compile(r"^[0-9a-f]{16}-[1-9][0-9]*$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
LOCK_FILE = ".lock"


class StoreBusy(Exception):
    """Another process is installing into (or cleaning) this runtime store."""
_CHUNK = 1024 * 1024


class BundledMl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    target: str
    python_abi: str
    lock_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    lock_file: str
    wheels: dict[str, str]
    imports: list[str]
    download_bytes: int = Field(ge=0)
    installed_bytes: int = Field(ge=0)
    bundle_dir: Path = Field(exclude=True)

    @field_validator("lock_file")
    @classmethod
    def _plain_lock_name(cls, value: str) -> str:
        if not _SAFE_NAME.fullmatch(value) or ".." in value:
            raise ValueError("lock_file must be a plain file name in the bundle")
        return value

    @field_validator("wheels")
    @classmethod
    def _plain_wheels(cls, value: dict[str, str]) -> dict[str, str]:
        for name, digest in value.items():
            if not _SAFE_NAME.fullmatch(name) or ".." in name or not name.endswith(".whl"):
                raise ValueError(f"Unsafe wheel name: {name!r}")
            if not _SHA256.fullmatch(digest):
                raise ValueError(f"Invalid sha256 for {name}")
        return value

    @property
    def lock_path(self) -> Path:
        return self.bundle_dir / self.lock_file

    @property
    def wheel_paths(self) -> list[Path]:
        return [self.bundle_dir / "wheels" / name for name in sorted(self.wheels)]


def load_bundled_ml(bundle_dir: Path) -> BundledMl | None:
    """None when this build bundles no ML lock (full or dev build); ValueError if invalid."""
    path = bundle_dir / "manifest.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return BundledMl.model_validate({**data, "bundle_dir": bundle_dir})
    except (OSError, ValueError, ValidationError) as exc:
        raise ValueError(f"Invalid ML runtime manifest: {exc}") from exc


class ActivePointer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    lock_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    generation: str = Field(pattern=_GENERATION_NAME.pattern)
    inventory_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    packages: dict[str, str]
    installed_at: str


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return  # directories cannot be opened for fsync on Windows
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class RuntimeStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def generations_dir(self) -> Path:
        return self.root / "generations"

    @property
    def pointer_path(self) -> Path:
        return self.root / "active.json"

    @contextlib.contextmanager
    def install_lock(self) -> Iterator[None]:
        """Exclusive across processes; raises StoreBusy instead of waiting."""
        self.root.mkdir(parents=True, exist_ok=True)
        lock = portalocker.Lock(self.root / LOCK_FILE, mode="a", timeout=0, fail_when_locked=True)
        try:
            lock.acquire()
        except (portalocker.AlreadyLocked, portalocker.LockException) as exc:
            raise StoreBusy(str(self.root)) from exc
        try:
            yield
        finally:
            lock.release()

    def read_pointer(self) -> ActivePointer | None:
        try:
            return ActivePointer.model_validate_json(self.pointer_path.read_bytes())
        except (OSError, ValueError, ValidationError):
            return None

    def generation_path(self, pointer: ActivePointer) -> Path:
        return self.generations_dir / pointer.generation

    def new_generation(self, lock_id: str) -> Path:
        self.generations_dir.mkdir(parents=True, exist_ok=True)
        n = 1
        while True:
            path = self.generations_dir / f"{lock_id[:16]}-{n}"
            try:
                path.mkdir()
                return path
            except FileExistsError:
                n += 1

    def write_inventory(self, generation: Path) -> str:
        files = [
            {
                "path": p.relative_to(generation).as_posix(),
                "size": p.stat().st_size,
                "sha256": sha256_path(p),
            }
            for p in sorted(generation.rglob("*"))
            if p.is_file() and not p.is_symlink() and p.relative_to(generation).as_posix() != INVENTORY
        ]
        data = json.dumps({"schema_version": 1, "files": files}, indent=1).encode()
        path = generation / INVENTORY
        with path.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return hashlib.sha256(data).hexdigest()

    def activate(self, pointer: ActivePointer) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f"active.{os.getpid()}.tmp"
        with tmp.open("w", encoding="utf-8") as f:
            f.write(pointer.model_dump_json(indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.pointer_path)
        _fsync_dir(self.root)

    def collect_garbage(self) -> list[Path]:
        """Delete every generation the pointer does not name and every staging leftover.

        Run only before the runtime is loaded: Windows keeps loaded DLLs locked. Skipped
        (returns []) while another process holds the install lock, so an install in progress
        in another process is never removed.
        """
        if not self.root.is_dir():
            return []
        try:
            with self.install_lock():
                return self._collect_garbage_locked()
        except StoreBusy:
            return []

    def _collect_garbage_locked(self) -> list[Path]:
        pointer = self.read_pointer()
        keep = self.generation_path(pointer) if pointer else None
        removed: list[Path] = []
        candidates = sorted(self.generations_dir.iterdir()) if self.generations_dir.is_dir() else []
        candidates += sorted(p for p in self.root.glob(".staging*")) if self.root.is_dir() else []
        candidates += sorted(self.root.glob("active.*.tmp")) if self.root.is_dir() else []
        for path in candidates:
            if path == keep:
                continue
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            removed.append(path)
        return removed


def _inventory(store: RuntimeStore, pointer: ActivePointer) -> tuple[Path, list[dict[str, object]]] | str:
    generation = store.generation_path(pointer)
    if not generation.is_dir():
        return "installed generation is missing"
    inventory = generation / INVENTORY
    try:
        raw = inventory.read_bytes()
    except OSError:
        return "inventory is missing"
    if hashlib.sha256(raw).hexdigest() != pointer.inventory_sha256:
        return "inventory does not match the active pointer"
    try:
        data = json.loads(raw)
        files = data["files"]
        if data.get("schema_version") != 1 or not isinstance(files, list):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return "inventory is malformed"
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            return "inventory is malformed"
        rel = entry.get("path")
        if (
            not isinstance(rel, str)
            or not rel
            or "\\" in rel
            or PurePosixPath(rel).is_absolute()
            or any(part in ("", ".", "..") for part in rel.split("/"))
            or rel == INVENTORY
        ):
            return f"inventory has an invalid path: {rel!r}"
        if rel in seen:
            return f"inventory lists a duplicate path: {rel}"
        if not isinstance(entry.get("size"), int) or not isinstance(entry.get("sha256"), str):
            return "inventory is malformed"
        seen.add(rel)
    return generation, files


def _scan(generation: Path) -> dict[str, int]:
    """Relative POSIX path -> size for every regular file, in one directory walk."""
    found: dict[str, int] = {}
    stack = [(generation, "")]
    while stack:
        directory, prefix = stack.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                rel = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), rel + "/"))
                elif entry.is_file(follow_symlinks=False):
                    found[rel] = entry.stat(follow_symlinks=False).st_size
    return found


def verify_generation(store: RuntimeStore, pointer: ActivePointer) -> str | None:
    """Cheap launch check: inventory hash, then every file's existence and size; None if intact."""
    checked = _inventory(store, pointer)
    if isinstance(checked, str):
        return checked
    generation, files = checked
    try:
        on_disk = _scan(generation)
    except OSError:
        return "installed generation is unreadable"
    listed: set[str] = set()
    for entry in files:
        rel = str(entry["path"])
        listed.add(rel)
        if on_disk.get(rel) != entry["size"]:
            return f"file changed or missing: {rel}"
    for rel in sorted(on_disk):
        suffix = PurePosixPath(rel).suffix
        if suffix == ".pth":
            return f"unexpected .pth file: {rel}"
        if suffix in GUARDED_SUFFIXES and rel not in listed:
            return f"unexpected file: {rel}"
    return None


def verify_generation_hashes(store: RuntimeStore, pointer: ActivePointer) -> tuple[str | None, int]:
    """Full check: every inventoried file's SHA-256. Returns (problem or None, files checked)."""
    cheap = verify_generation(store, pointer)
    if cheap is not None:
        return cheap, 0
    checked = _inventory(store, pointer)
    assert not isinstance(checked, str)
    generation, files = checked
    for count, entry in enumerate(files, start=1):
        if sha256_path(generation / str(entry["path"])) != entry["sha256"]:
            return f"file content changed: {entry['path']}", count
    return None, len(files)
