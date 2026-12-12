"""Douyin URL recognition and canonicalization."""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qs

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.sources.ytdlp_adapter import YtDlpAdapter
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

HOSTS = frozenset({"douyin.com", "www.douyin.com", "iesdouyin.com", "www.iesdouyin.com"})
SHORT_HOST = "v.douyin.com"
VIDEO_PATH = re.compile(r"^/(?:share/)?video/(\d{15,21})/?$")
MODAL_ID = re.compile(r"^\d{15,21}$")
SHORT_PATH = re.compile(r"^/([0-9A-Za-z_-]{4,16})/?$")


def parse_douyin_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    if host == SHORT_HOST:
        m = SHORT_PATH.match(url.path)
        if m is None:
            return None
        return SourceReference(Platform.douyin, f"https://v.douyin.com/{m.group(1)}/", None)
    if host not in HOSTS:
        return None
    m = VIDEO_PATH.match(url.path)
    video_id = m.group(1) if m else None
    if video_id is None:
        modal = parse_qs(url.query).get("modal_id", [])
        if modal and MODAL_ID.match(modal[0]):
            video_id = modal[0]
    if video_id is None:
        return None
    return SourceReference(Platform.douyin, f"https://www.douyin.com/video/{video_id}", video_id)


class DouyinAdapter(YtDlpAdapter):
    """Douyin through yt-dlp; the isolation point for Douyin-specific flags."""

    def __init__(
        self, *, tool: YtDlpTool, credentials: CredentialStore, ffmpeg: FfmpegTools
    ) -> None:
        super().__init__(Platform.douyin, tool=tool, credentials=credentials, ffmpeg=ffmpeg)
