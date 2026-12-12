"""Official yt-dlp GitHub releases, fetched over an allow-listed HTTPS redirect chain."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from frameflow import __version__
from frameflow.domain.types import new_id
from frameflow.errors import ToolUpdateFailed
from frameflow.jobs.handlers import CancelToken


@dataclass(frozen=True)
class Release:
    version: str
    assets: Mapping[str, str]  # asset name -> https download URL


class ReleaseSource(Protocol):
    def latest(self) -> Release: ...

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
    LATEST_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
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

    def latest(self) -> Release:
        response = self._open(self.LATEST_URL, Accept="application/vnd.github+json")
        try:
            response.read()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ToolUpdateFailed("GitHub returned an invalid release description") from exc
        finally:
            response.close()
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
        return Release(version=tag, assets=assets)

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
