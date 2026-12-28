"""Source reference types, the adapter protocol and input parsing/dispatch."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol
from urllib.parse import SplitResult, urlsplit

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import Platform
from frameflow.domain.source import SourceVideo
from frameflow.errors import SourceReferenceInvalid

if TYPE_CHECKING:
    from frameflow.jobs.handlers import JobContext

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'，。！？、；：（）【】《》]+", re.IGNORECASE)
TRAILING = ".,;:!?)]"


class SourceInput(ApiModel):
    kind: Literal["url", "file"]
    value: str = Field(min_length=1, max_length=4096)


@dataclass(frozen=True)
class SourceReference:
    platform: Platform
    source_ref: str  # sanitized https URL, or file URI for local
    platform_source_id: str | None  # from the URL when parsable; else filled after inspect
    local_path: Path | None = None  # local only, resolved absolute


@dataclass(frozen=True)
class SourceMetadata:
    platform: Platform
    platform_source_id: str | None
    title: str | None
    duration_ms: int | None


@dataclass(frozen=True)
class DownloadedSource:
    path: Path
    ext: str
    sha256: str
    size_bytes: int
    thumbnail_path: Path | None = None


class SourceAdapter(Protocol):
    platform: Platform
    config_id: str

    def inspect(self, ref: SourceReference, ctx: JobContext) -> SourceMetadata: ...

    def download(
        self, ref: SourceReference, ctx: JobContext, dest_dir: Path
    ) -> DownloadedSource: ...


def _invalid(message: str) -> SourceReferenceInvalid:
    return SourceReferenceInvalid(message, field="value")


def split_supported_url(value: str) -> SplitResult:
    """Find the first URL in pasted text and return its validated split form (https only)."""
    match = URL_IN_TEXT.search(value.strip())
    if match is None:
        raise _invalid("No URL found")
    raw = match.group(0).rstrip(TRAILING)
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise _invalid("The URL is malformed") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise _invalid("Only web links are supported")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise _invalid("Links with user names or passwords are not supported")
    if port is not None:
        raise _invalid("Links with a port number are not supported")
    host = (parts.hostname or "").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise _invalid("The URL host is invalid") from None
    return SplitResult("https", host, parts.path or "/", parts.query, "")


def parse_source_input(
    item: SourceInput, *, disabled: frozenset[Platform] = frozenset()
) -> SourceReference:
    try:
        return _parse(item, disabled)
    except SourceReferenceInvalid:
        raise
    except (ValueError, OSError, UnicodeError):
        # Any other parser failure is still a per-input rejection, never a batch-wide 500.
        raise _invalid("The source reference could not be read") from None


def _parse(item: SourceInput, disabled: frozenset[Platform]) -> SourceReference:
    if item.kind == "file":
        from frameflow.media.sources.local import parse_local_path

        return parse_local_path(item.value)
    from frameflow.media.sources.bilibili import parse_bilibili_url
    from frameflow.media.sources.douyin import parse_douyin_url
    from frameflow.media.sources.facebook import parse_facebook_url
    from frameflow.media.sources.rednote import parse_rednote_url
    from frameflow.media.sources.tiktok import parse_tiktok_url
    from frameflow.media.sources.youtube import parse_youtube_url

    url = split_supported_url(item.value)
    for parser in (
        parse_bilibili_url,
        parse_douyin_url,
        parse_rednote_url,
        parse_tiktok_url,
        parse_facebook_url,
        parse_youtube_url,
    ):
        ref = parser(url)
        if ref is not None:
            if ref.platform in disabled:
                raise _invalid(f"{ref.platform.value} sources are disabled")
            return ref
    raise _invalid("This site is not supported")


def reference_from_source(source: SourceVideo) -> SourceReference:
    if source.platform == Platform.local:
        from frameflow.media.sources.local import path_from_file_uri

        return SourceReference(
            platform=Platform.local,
            source_ref=source.source_ref,
            platform_source_id=source.platform_source_id,
            local_path=path_from_file_uri(source.source_ref),
        )
    return SourceReference(
        platform=Platform(source.platform),
        source_ref=source.source_ref,
        platform_source_id=source.platform_source_id,
    )
