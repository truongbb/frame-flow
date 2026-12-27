"""Hash-pinned third-party build inputs (FFmpeg, yt-dlp, python-build-standalone).

Stdlib only: this runs before any project environment exists. Every download is streamed
into ``<dest>.part`` while hashing and only moved into place when the SHA-256 matches.
Archive members are checked for traversal and non-regular entries before anything is
written, and staged files are verified again before they reach the resources folder.

A pins file that still carries a placeholder (``TBD``/``UNVERIFIED``) or any malformed
value is refused by ``load_pins``, so an unpinned input can never be built.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, BinaryIO, Literal, cast

TARGETS = ("aarch64-apple-darwin", "x86_64-pc-windows-msvc")
PLACEHOLDERS = frozenset({"TBD", "UNVERIFIED"})
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_DRIVE = re.compile(r"^[A-Za-z]:")
_CHUNK = 1024 * 1024
_ALLOWED_KEYS = {"name", "version", "license", "source_url", "targets"}


class PinsInvalid(Exception):
    """A pins file is missing, malformed, or still holds a placeholder."""


class HashMismatch(Exception):
    def __init__(self, what: str, expected: str, actual: str) -> None:
        super().__init__(f"{what}: expected sha256 {expected}, got {actual}")
        self.what = what
        self.expected = expected
        self.actual = actual


class UnsafeArchiveMember(Exception):
    """An archive member is absolute, escapes its root, or is not a regular file."""


@dataclass(frozen=True)
class PinnedFile:
    dest: str
    sha256: str
    archive_member: str | None = None
    executable: bool = True


@dataclass(frozen=True)
class PinnedArtifact:
    name: str
    version: str
    url: str
    sha256: str
    kind: Literal["archive", "file"]
    files: tuple[PinnedFile, ...]
    license: str
    notice_members: tuple[str, ...]
    source_url: str
    # Additive (python-build-standalone): extract the whole archive, traversal-checked,
    # under this resources-relative directory; ``files`` then lists only what is hashed.
    extract_all_to: str | None = None


def record_name(dest: str) -> str:
    """A file's key in ``PINS.json``: a program without ``.exe``, any other file (a DLL) by its full name."""
    base = dest.rsplit("/", 1)[-1]
    return base[:-4] if base.lower().endswith(".exe") else base


USER_AGENT = "FrameFlow-build/1.0"


def _urlopen(url: str) -> BinaryIO:
    # A generic agent: some pinned hosts answer urllib's default "Python-urllib" with 403.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return cast(BinaryIO, urllib.request.urlopen(request, timeout=120))


# ---------------------------------------------------------------------------- loading


def _is_placeholder(value: object) -> bool:
    return isinstance(value, str) and value.strip().upper() in PLACEHOLDERS


def _require_str(where: str, data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or _is_placeholder(value):
        raise PinsInvalid(f"{where}: {key!r} is missing or still a placeholder")
    return value


def _require_https(where: str, data: Mapping[str, object], key: str) -> str:
    value = _require_str(where, data, key)
    if not value.startswith("https://"):
        raise PinsInvalid(f"{where}: {key!r} must be an https:// URL")
    return value


def _require_sha(where: str, data: Mapping[str, object], key: str = "sha256") -> str:
    value = data.get(key)
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise PinsInvalid(f"{where}: {key!r} must be 64 lowercase hex characters, got {value!r}")
    return value


def _require_relpath(where: str, value: object) -> str:
    if not isinstance(value, str) or _is_placeholder(value):
        raise PinsInvalid(f"{where}: path {value!r} is missing or a placeholder")
    try:
        return _safe_name(value)
    except UnsafeArchiveMember as exc:
        raise PinsInvalid(f"{where}: {exc}") from exc


def _parse_file(where: str, raw: object, kind: str) -> PinnedFile:
    if not isinstance(raw, dict):
        raise PinsInvalid(f"{where}: each file must be an object")
    member = raw.get("archive_member")
    if kind == "archive":
        member = _require_relpath(where, member)
    elif member is not None:
        raise PinsInvalid(f"{where}: archive_member is only valid for kind 'archive'")
    executable = raw.get("executable", True)
    if not isinstance(executable, bool):
        raise PinsInvalid(f"{where}: executable must be true or false")
    return PinnedFile(
        dest=_require_relpath(where, raw.get("dest")),
        sha256=_require_sha(where, raw),
        archive_member=member,
        executable=executable,
    )


def _parse_entry(
    where: str,
    entry: Mapping[str, object],
    *,
    name: str,
    version: str,
    license_: str,
    source_url: str,
) -> PinnedArtifact:
    kind = entry.get("kind")
    if kind not in ("archive", "file"):
        raise PinsInvalid(f"{where}: kind must be 'archive' or 'file'")
    raw_files = entry.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise PinsInvalid(f"{where}: 'files' must list at least one file")
    files = tuple(_parse_file(where, f, kind) for f in raw_files)
    notices = entry.get("notice_members", [])
    if not isinstance(notices, list):
        raise PinsInvalid(f"{where}: notice_members must be a list")
    if notices and kind != "archive":
        raise PinsInvalid(f"{where}: notice_members need kind 'archive'")
    extract_all = entry.get("extract_all_to")
    if extract_all is not None:
        if kind != "archive":
            raise PinsInvalid(f"{where}: extract_all_to needs kind 'archive'")
        extract_all = _require_relpath(where, extract_all)
    return PinnedArtifact(
        name=name,
        version=version,
        url=_require_https(where, entry, "url"),
        sha256=_require_sha(where, entry),
        kind=kind,
        files=files,
        license=license_,
        notice_members=tuple(_require_relpath(where, n) for n in notices),
        source_url=source_url,
        extract_all_to=extract_all,
    )


def load_pins(
    pins_dir: Path, target: str, *, names: Sequence[str] = ("ffmpeg", "yt-dlp")
) -> list[PinnedArtifact]:
    if target not in TARGETS:
        raise PinsInvalid(f"unknown target {target!r}; supported: {', '.join(TARGETS)}")
    artifacts: list[PinnedArtifact] = []
    for name in names:
        path = pins_dir / f"{name}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PinsInvalid(f"{name}: cannot read {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise PinsInvalid(f"{name}: pins file must be a JSON object")
        unknown = {k for k in data if not k.startswith("_")} - _ALLOWED_KEYS
        if unknown:
            raise PinsInvalid(f"{name}: unknown keys {sorted(unknown)}")
        if data.get("name") != name:
            raise PinsInvalid(f"{name}: 'name' must be {name!r}")
        targets = data.get("targets")
        raw_entry = targets.get(target) if isinstance(targets, dict) else None
        # A target is one artifact, or a non-empty list when the upstream publishes the
        # pinned files as several downloads (for example ffmpeg.zip and ffprobe.zip).
        entries = [raw_entry] if isinstance(raw_entry, dict) else raw_entry
        if (
            not isinstance(entries, list)
            or not entries
            or not all(isinstance(e, dict) for e in entries)
        ):
            raise PinsInvalid(f"{name}: no pin for target {target}")
        version = _require_str(name, data, "version")
        license_ = _require_str(name, data, "license")
        source_url = _require_https(name, data, "source_url")
        seen_dests: set[str] = set()
        for index, entry in enumerate(entries):
            where = f"{name} [{target}]" if len(entries) == 1 else f"{name} [{target}] #{index}"
            artifact = _parse_entry(
                where, entry, name=name, version=version, license_=license_, source_url=source_url
            )
            for f in artifact.files:
                if f.dest in seen_dests:
                    raise PinsInvalid(f"{where}: {f.dest} is pinned by more than one download")
                seen_dests.add(f.dest)
            artifacts.append(artifact)
    return artifacts


# ------------------------------------------------------------------------ downloading


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(
    url: str,
    expected_sha256: str,
    dest: Path,
    *,
    opener: Callable[[str], BinaryIO] = _urlopen,
) -> Path:
    if not _SHA256.fullmatch(expected_sha256):
        raise PinsInvalid(f"refusing to download {url}: no valid pinned sha256")
    if not url.startswith("https://"):
        raise PinsInvalid(f"refusing to download {url}: only https:// is allowed")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    try:
        with contextlib.closing(opener(url)) as response, part.open("wb") as out:
            while chunk := response.read(_CHUNK):
                digest.update(chunk)
                out.write(chunk)
        actual = digest.hexdigest()
        if actual != expected_sha256:
            raise HashMismatch(url, expected_sha256, actual)
        os.replace(part, dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return dest


# ------------------------------------------------------------------------- extracting


def _safe_name(name: str) -> str:
    """Normalised relative member name, or UnsafeArchiveMember."""
    normalised = name.replace("\\", "/")
    if not normalised or normalised.startswith("/"):
        raise UnsafeArchiveMember(f"absolute archive member {name!r}")
    parts = [p for p in normalised.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise UnsafeArchiveMember(f"archive member {name!r} escapes its root")
    # Checked after normalising, so "./C:/x" cannot become a drive-qualified path, and on
    # every segment, because Windows treats a colon (drive or alternate stream) specially.
    if any(":" in p for p in parts):
        raise UnsafeArchiveMember(f"archive member {name!r} names a drive or stream")
    return "/".join(parts)


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _write_atomic(source: IO[bytes], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with part.open("wb") as out:
            shutil.copyfileobj(source, out, _CHUNK)
        os.replace(part, dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def extract_members(archive: Path, members: Mapping[str, Path]) -> None:
    """Extract selected regular-file members; each name is traversal-checked first."""
    wanted = {_safe_name(name): dest for name, dest in members.items()}
    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tar:
            by_name: dict[str, tarfile.TarInfo] = {}
            for info in tar.getmembers():
                with contextlib.suppress(UnsafeArchiveMember):
                    by_name.setdefault(_safe_name(info.name), info)
            for name, dest in wanted.items():
                found = by_name.get(name)
                if found is None:
                    raise PinsInvalid(f"{archive.name}: member {name!r} not found")
                if not found.isreg():
                    raise UnsafeArchiveMember(f"{name!r} is not a regular file")
                stream = tar.extractfile(found)
                if stream is None:
                    raise UnsafeArchiveMember(f"{name!r} has no file data")
                with stream:
                    _write_atomic(stream, dest)
        return
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            zip_by_name: dict[str, zipfile.ZipInfo] = {}
            for zinfo in zf.infolist():
                with contextlib.suppress(UnsafeArchiveMember):
                    zip_by_name.setdefault(_safe_name(zinfo.filename), zinfo)
            for name, dest in wanted.items():
                zfound = zip_by_name.get(name)
                if zfound is None:
                    raise PinsInvalid(f"{archive.name}: member {name!r} not found")
                if zfound.is_dir() or _is_zip_symlink(zfound):
                    raise UnsafeArchiveMember(f"{name!r} is not a regular file")
                with zf.open(zfound) as zstream:
                    _write_atomic(zstream, dest)
        return
    raise PinsInvalid(f"{archive.name}: not a tar or zip archive")


def _inside(link_from: str, link_target: str) -> bool:
    """A relative symlink at ``link_from`` pointing to ``link_target`` stays in the root."""
    if link_target.startswith("/") or _DRIVE.match(link_target) or "\\" in link_target:
        return False
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(link_from), link_target))
    return joined != ".." and not joined.startswith("../") and not joined.startswith("/")


def extract_all(archive: Path, dest_dir: Path) -> None:
    """Whole-archive extraction (python-build-standalone) with every member checked.

    Regular files and directories are allowed; a symlink only when it is relative and
    resolves inside the archive root. Hardlinks, devices and FIFOs are refused.
    """
    if zipfile.is_zipfile(archive) and not tarfile.is_tarfile(archive):
        with zipfile.ZipFile(archive) as zf:
            infos = zf.infolist()
            for zinfo in infos:
                _safe_name(zinfo.filename)
                if _is_zip_symlink(zinfo):
                    raise UnsafeArchiveMember(f"{zinfo.filename!r} is a symlink")
            for zinfo in infos:
                target = dest_dir / _safe_name(zinfo.filename)
                if zinfo.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                with zf.open(zinfo) as zstream:
                    _write_atomic(zstream, target)
        return
    if not tarfile.is_tarfile(archive):
        raise PinsInvalid(f"{archive.name}: not a tar or zip archive")
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        links = {_safe_name(i.name) for i in members if i.issym()}
        for info in members:
            name = _safe_name(info.name)
            parts = name.split("/")
            if any("/".join(parts[:n]) in links for n in range(1, len(parts))):
                # Lexical link checks only hold when no path runs through another link.
                raise UnsafeArchiveMember(f"{name!r} is nested under a symlink")
            if info.issym():
                if not _inside(name, info.linkname):
                    raise UnsafeArchiveMember(f"{name!r} links outside the archive")
            elif not (info.isreg() or info.isdir()):
                raise UnsafeArchiveMember(f"{name!r} is not a regular file or directory")
        for info in members:
            name = _safe_name(info.name)
            target = dest_dir / name
            if info.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif info.issym():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink() or target.exists():
                    target.unlink()
                os.symlink(info.linkname, target)
            else:
                data = tar.extractfile(info)
                if data is None:
                    raise UnsafeArchiveMember(f"{name!r} has no file data")
                with data:
                    _write_atomic(data, target)
                if info.mode & 0o111 and sys.platform != "win32":
                    target.chmod(0o755)


# ---------------------------------------------------------------------------- staging


def _cached_download(
    artifact: PinnedArtifact, cache_dir: Path, opener: Callable[[str], BinaryIO]
) -> Path:
    cached = cache_dir / artifact.sha256
    if cached.is_file():
        if sha256_file(cached) == artifact.sha256:
            return cached
        cached.unlink()
    return download_verified(artifact.url, artifact.sha256, cached, opener=opener)


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def stage_artifact(
    artifact: PinnedArtifact,
    *,
    cache_dir: Path,
    resources_dir: Path,
    opener: Callable[[str], BinaryIO] = _urlopen,
) -> list[Path]:
    """Download (or reuse a verified cache entry), extract, verify, then place.

    Nothing reaches ``resources_dir`` unless every pinned file matched its hash.
    """
    archive = _cached_download(artifact, cache_dir, opener)
    resources_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".stage-{artifact.name}-", dir=resources_dir.parent))
    try:
        units: list[str] = []
        if artifact.kind == "file":
            for f in artifact.files:
                target = staging / f.dest
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(archive, target)
        else:
            if artifact.extract_all_to is not None:
                extract_all(archive, staging / artifact.extract_all_to)
                units.append(artifact.extract_all_to)
            extract_members(
                archive,
                {f.archive_member: staging / f.dest for f in artifact.files if f.archive_member},
            )
            for member in artifact.notice_members:
                note = f"notices/{artifact.name}/{posixpath.basename(member)}"
                extract_members(archive, {member: staging / note})
                units.append(note)
        for f in artifact.files:
            actual = sha256_file(staging / f.dest)
            if actual != f.sha256:
                raise HashMismatch(f.dest, f.sha256, actual)
            if f.executable and sys.platform != "win32":
                (staging / f.dest).chmod(0o755)
        under_extract_all = (
            f"{artifact.extract_all_to}/" if artifact.extract_all_to is not None else None
        )
        for f in artifact.files:
            if under_extract_all is None or not f.dest.startswith(under_extract_all):
                units.append(f.dest)
        placed: list[Path] = []
        for unit in dict.fromkeys(units):
            final = resources_dir / unit
            _remove(final)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / unit, final)
            placed.append(final)
        return placed
    finally:
        shutil.rmtree(staging, ignore_errors=True)
