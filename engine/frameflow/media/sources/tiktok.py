"""TikTok URL recognition and canonicalization."""

from __future__ import annotations

import re
from urllib.parse import SplitResult

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.sources.ytdlp_adapter import FULL_HD_ARGS, YtDlpAdapter
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

HOSTS = frozenset({"tiktok.com", "www.tiktok.com", "m.tiktok.com"})
SHORT_HOSTS = frozenset({"vm.tiktok.com", "vt.tiktok.com"})
VIDEO_PATH = re.compile(r"^/@([\w.-]{0,64})/video/(\d{15,21})/?$")
SHORT_PATH = re.compile(r"^/([0-9A-Za-z_-]{4,16})/?$")
SHARE_PATH = re.compile(r"^/t/([0-9A-Za-z_-]{4,16})/?$")


def parse_tiktok_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    if host in SHORT_HOSTS:
        m = SHORT_PATH.match(url.path)
        return (
            SourceReference(Platform.tiktok, f"https://{host}/{m.group(1)}/", None) if m else None
        )
    if host not in HOSTS:
        return None
    if m := SHARE_PATH.match(url.path):
        return SourceReference(Platform.tiktok, f"https://www.tiktok.com/t/{m.group(1)}/", None)
    m = VIDEO_PATH.match(url.path)
    if m is None:
        return None
    # TikTok finds the video by its number; an empty name in a shared link becomes "_".
    user, video_id = m.group(1) or "_", m.group(2)
    return SourceReference(
        Platform.tiktok, f"https://www.tiktok.com/@{user}/video/{video_id}", video_id
    )


class TikTokAdapter(YtDlpAdapter):
    """TikTok through yt-dlp; the isolation point for TikTok-specific flags."""

    extra_args = FULL_HD_ARGS

    def __init__(
        self, *, tool: YtDlpTool, credentials: CredentialStore, ffmpeg: FfmpegTools
    ) -> None:
        super().__init__(Platform.tiktok, tool=tool, credentials=credentials, ffmpeg=ffmpeg)
