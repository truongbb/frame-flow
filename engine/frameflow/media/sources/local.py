"""Local file references."""

from __future__ import annotations

import hashlib
import os
from nturl2path import url2pathname as nt_url2pathname
from pathlib import Path
from urllib.parse import unquote, urlsplit

from frameflow.domain.enums import Platform
from frameflow.errors import ErrorCode, SourceFailureError, SourceReferenceInvalid
from frameflow.jobs.handlers import JobContext
from frameflow.media.sources.base import DownloadedSource, SourceMetadata, SourceReference

ALLOWED_LOCAL_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".avi"})


def _invalid(message: str) -> SourceReferenceInvalid:
    return SourceReferenceInvalid(message, field="value")


def parse_local_path(value: str) -> SourceReference:
    if "\x00" in value:
        raise _invalid("The path contains an invalid character")
    raw = Path(value.strip())
    if not raw.is_absolute():
        raise _invalid("Choose a file by its full path")
    try:
        resolved = raw.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise _invalid("The file does not exist") from None
    if not resolved.is_file():
        raise _invalid("The path is not a regular file")
    if resolved.suffix.lower() not in ALLOWED_LOCAL_EXTENSIONS:
        raise _invalid("This file type is not a supported video")
    try:
        size = resolved.stat().st_size
    except OSError:
        raise _invalid("The file cannot be read") from None
    if size <= 0:
        raise _invalid("The file is empty")
    if not os.access(resolved, os.R_OK):
        raise _invalid("The file cannot be read")
    return SourceReference(Platform.local, resolved.as_uri(), None, resolved)


def path_from_file_uri(uri: str, *, windows: bool | None = None) -> Path:
    """Inverse of ``Path.as_uri()``; percent-decodes exactly once on every platform."""
    parts = urlsplit(uri)
    if parts.scheme != "file":
        raise _invalid("Local sources must be file URIs")
    raw = parts.path
    if parts.netloc and parts.netloc != "localhost":
        raw = f"//{parts.netloc}{raw}"
    if windows if windows is not None else os.name == "nt":
        # url2pathname percent-decodes itself; decoding first would decode twice.
        return Path(nt_url2pathname(raw))
    return Path(unquote(raw))


class LocalFileAdapter:
    """Copies a user-selected local file into the project, hashing as it goes."""

    platform = Platform.local
    config_id = "local:v1"

    def __init__(self, *, chunk_size: int = 8 * 1024 * 1024) -> None:
        self.chunk_size = chunk_size

    def _source_path(self, ref: SourceReference) -> Path:
        path = ref.local_path or path_from_file_uri(ref.source_ref)
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            resolved = None
        if resolved is None or not resolved.is_file() or not os.access(resolved, os.R_OK):
            raise SourceFailureError(
                ErrorCode.SOURCE_UNAVAILABLE, "The local file is missing or unreadable"
            )
        return resolved

    def inspect(self, ref: SourceReference, ctx: JobContext) -> SourceMetadata:
        path = self._source_path(ref)
        return SourceMetadata(Platform.local, None, path.stem, None)

    def download(self, ref: SourceReference, ctx: JobContext, dest_dir: Path) -> DownloadedSource:
        src = self._source_path(ref)
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = src.suffix.lower()
        dest = dest_dir / f"original{ext}"
        h = hashlib.sha256()
        size = 0
        try:
            with src.open("rb") as inp, open(dest, "xb") as out:
                while block := inp.read(self.chunk_size):
                    out.write(block)
                    h.update(block)
                    size += len(block)
                    ctx.cancel.raise_if_cancelled()
        except OSError:
            dest.unlink(missing_ok=True)
            raise SourceFailureError(
                ErrorCode.SOURCE_UNAVAILABLE, "The local file could not be copied"
            ) from None
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return DownloadedSource(
            path=dest, ext=ext.lstrip("."), sha256=h.hexdigest(), size_bytes=size
        )
