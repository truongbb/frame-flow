"""Bilibili URL recognition and canonicalization."""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qs

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.sources.ytdlp_adapter import YtDlpAdapter
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

HOSTS = frozenset({"bilibili.com", "www.bilibili.com", "m.bilibili.com"})
SHORT_HOSTS = frozenset({"b23.tv", "www.b23.tv"})
# Optional language prefix (for example /en/video/...) is accepted and dropped.
VIDEO_PATH = re.compile(r"^/(?:[a-z]{2}/)?video/(BV[0-9A-Za-z]{10}|av\d+)/?$")
SHORT_PATH = re.compile(r"^/([0-9A-Za-z]{4,16})/?$")


def parse_bilibili_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    if host in SHORT_HOSTS:
        m = SHORT_PATH.match(url.path)
        if m is None:
            return None
        return SourceReference(Platform.bilibili, f"https://b23.tv/{m.group(1)}", None)
    if host not in HOSTS:
        return None
    m = VIDEO_PATH.match(url.path)
    if m is None:
        return None
    video_id = m.group(1)
    page = 1
    raw_p = parse_qs(url.query).get("p", [])
    if raw_p and re.fullmatch(r"[0-9]{1,5}", raw_p[0]) and int(raw_p[0]) > 0:
        page = int(raw_p[0])
    ref = f"https://www.bilibili.com/video/{video_id}"
    pid = video_id
    if page > 1:
        ref += f"?p={page}"
        pid = f"{video_id}_p{page}"
    return SourceReference(Platform.bilibili, ref, pid)


class BilibiliAdapter(YtDlpAdapter):
    """Bilibili through yt-dlp; the isolation point for Bilibili-specific flags."""

    def __init__(
        self, *, tool: YtDlpTool, credentials: CredentialStore, ffmpeg: FfmpegTools
    ) -> None:
        super().__init__(Platform.bilibili, tool=tool, credentials=credentials, ffmpeg=ffmpeg)
