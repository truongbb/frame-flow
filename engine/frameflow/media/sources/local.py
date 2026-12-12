"""Local file references."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from frameflow.domain.enums import Platform
from frameflow.errors import SourceReferenceInvalid
from frameflow.media.sources.base import SourceReference

ALLOWED_LOCAL_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".avi"})


def _invalid(message: str) -> SourceReferenceInvalid:
    return SourceReferenceInvalid(message, field="value")


def parse_local_path(value: str) -> SourceReference:
    raw = Path(value.strip())
    if not raw.is_absolute():
        raise _invalid("Choose a file by its full path")
    try:
        resolved = raw.resolve(strict=True)
    except (OSError, RuntimeError):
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


def path_from_file_uri(uri: str) -> Path:
    parts = urlsplit(uri)
    if parts.scheme != "file":
        raise _invalid("Local sources must be file URIs")
    path = unquote(parts.path)
    if parts.netloc and parts.netloc != "localhost":
        path = f"//{parts.netloc}{path}"
    return Path(url2pathname(path)) if os.name == "nt" else Path(path)
