"""Official yt-dlp GitHub releases, fetched over an allow-listed HTTPS redirect chain."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urljoin, urlsplit

import httpx

from frameflow import __version__
from frameflow.domain.types import new_id
from frameflow.errors import ToolUpdateFailed
from frameflow.jobs.handlers import CancelToken


@dataclass(frozen=True)
class Release:
    version: str
    assets: Mapping[str, str]  # asset name -> https download URL
    published_at: str | None = None


class ReleaseSource(Protocol):
    def latest(self) -> Release: ...

    def recent(self) -> list[Release]: ...

    def by_version(self, version: str) -> Release: ...

    def fetch(self, url: str, dest: Path, *, cancel: CancelToken, max_bytes: int) -> None: ...


def parse_sha256sums(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        digest, name = parts
        name = name.lstrip("*")
        if len(digest) == 64 and all(c in "0123456789abcdefABCDEF" for c in digest):
            result[name] = digest.lower()
    return result


class GitHubReleaseSource:
    RELEASES_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases"
    LATEST_URL = f"{RELEASES_URL}/latest"
    RECENT_COUNT = 30
    ALLOWED_HOSTS = frozenset(
        {
            "api.github.com",
            "github.com",
            "objects.githubusercontent.com",
            "release-assets.githubusercontent.com",
        }
    )
    MAX_REDIRECTS = 5

    def __init__(
        self, *, transport: httpx.BaseTransport | None = None, timeout_s: float = 30.0
    ) -> None:
        self._client = httpx.Client(
            follow_redirects=False,
            timeout=timeout_s,
            transport=transport,
            headers={"User-Agent": f"FrameFlow/{__version__}"},
        )

    def _check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in self.ALLOWED_HOSTS:
            raise ToolUpdateFailed("Refusing to download from an untrusted location")

    def _open(self, url: str, **headers: str) -> httpx.Response:
        current = url
        for _ in range(self.MAX_REDIRECTS + 1):
            self._check(current)
            try:
                request = self._client.build_request("GET", current, headers=headers)
                response = self._client.send(request, stream=True)
            except httpx.HTTPError as exc:
                raise ToolUpdateFailed("Could not reach GitHub releases") from exc
            if response.is_redirect:
                location = response.headers.get("location")
                response.close()
                if not location:
                    raise ToolUpdateFailed("Release redirect had no location")
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                response.close()
                raise ToolUpdateFailed(f"GitHub returned HTTP {response.status_code}")
            return response
        raise ToolUpdateFailed("Too many redirects while downloading the release")

    def _json(self, url: str) -> object:
        response = self._open(url, Accept="application/vnd.github+json")
        try:
            response.read()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ToolUpdateFailed("GitHub returned an invalid release description") from exc
        finally:
            response.close()

    def latest(self) -> Release:
        return self._release(self._json(self.LATEST_URL))

    def by_version(self, version: str) -> Release:
        """The release tagged ``version``; the caller has checked that it looks like a version."""
        release = self._release(self._json(f"{self.RELEASES_URL}/tags/{quote(version, safe='')}"))
        if release.version != version:
            raise ToolUpdateFailed("GitHub returned a different release")
        return release

    def recent(self) -> list[Release]:
        """The newest published stable releases, newest first."""
        data = self._json(f"{self.RELEASES_URL}?per_page={self.RECENT_COUNT}")
        if not isinstance(data, list):
            raise ToolUpdateFailed("GitHub returned an invalid release list")
        return [
            self._release(item)
            for item in data
            if isinstance(item, dict)
            and isinstance(item.get("tag_name"), str)
            and not item.get("draft")
            and not item.get("prerelease")
        ]

    @staticmethod
    def _release(data: object) -> Release:
        if not isinstance(data, dict):
            raise ToolUpdateFailed("GitHub returned an invalid release description")
        tag = data.get("tag_name")
        assets: dict[str, str] = {}
        for item in data.get("assets") or []:
            if isinstance(item, dict):
                name, link = item.get("name"), item.get("browser_download_url")
                if isinstance(name, str) and isinstance(link, str):
                    assets[name] = link
        if not isinstance(tag, str):
            raise ToolUpdateFailed("The release has no version tag")
        published = data.get("published_at")
        return Release(
            version=tag,
            assets=assets,
            published_at=published if isinstance(published, str) else None,
        )

    def fetch(self, url: str, dest: Path, *, cancel: CancelToken, max_bytes: int) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{new_id()}.part")
        response = self._open(url)
        try:
            total = 0
            with open(tmp, "xb") as out:
                for chunk in response.iter_bytes(1024 * 1024):
                    cancel.raise_if_cancelled()
                    total += len(chunk)
                    if total > max_bytes:
                        raise ToolUpdateFailed("The downloaded file is larger than allowed")
                    out.write(chunk)
            os.replace(tmp, dest)
        except httpx.HTTPError as exc:
            raise ToolUpdateFailed("The download was interrupted") from exc
        finally:
            response.close()
            tmp.unlink(missing_ok=True)
