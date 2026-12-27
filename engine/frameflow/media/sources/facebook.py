"""Facebook URL recognition and canonicalization (public videos and reels)."""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qs

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.sources.ytdlp_adapter import FULL_HD_ARGS, YtDlpAdapter
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

HOSTS = frozenset(
    {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "web.facebook.com",
        "mbasic.facebook.com",
    }
)
SHORT_HOSTS = frozenset({"fb.watch", "www.fb.watch"})
VIDEO_ID = re.compile(r"^\d{6,25}$")
REEL_PATH = re.compile(r"^/reel/(\d{6,25})/?$")
PAGE_VIDEO_PATH = re.compile(r"^/([\w.-]{1,100})/videos/(?:[^/]{1,300}/)?(\d{6,25})/?$")
SHARE_PATH = re.compile(r"^/share/([rv])/([0-9A-Za-z_-]{4,32})/?$")
SHORT_PATH = re.compile(r"^/([0-9A-Za-z_-]{4,32})/?$")


def parse_facebook_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    if host in SHORT_HOSTS:
        m = SHORT_PATH.match(url.path)
        return (
            SourceReference(Platform.facebook, f"https://fb.watch/{m.group(1)}/", None)
            if m
            else None
        )
    if host not in HOSTS:
        return None
    if m := REEL_PATH.match(url.path):
        return SourceReference(
            Platform.facebook, f"https://www.facebook.com/reel/{m.group(1)}", m.group(1)
        )
    if m := SHARE_PATH.match(url.path):
        return SourceReference(
            Platform.facebook, f"https://www.facebook.com/share/{m.group(1)}/{m.group(2)}/", None
        )
    if m := PAGE_VIDEO_PATH.match(url.path):
        video_id = m.group(2)
    elif url.path.rstrip("/") in ("/watch", "/watch/live", "/video.php"):
        video_id = parse_qs(url.query).get("v", [""])[0]
    else:
        return None
    if not VIDEO_ID.match(video_id):
        return None
    return SourceReference(
        Platform.facebook, f"https://www.facebook.com/watch/?v={video_id}", video_id
    )


class FacebookAdapter(YtDlpAdapter):
    """Facebook through yt-dlp; the isolation point for Facebook-specific flags."""

    extra_args = FULL_HD_ARGS

    def __init__(
        self, *, tool: YtDlpTool, credentials: CredentialStore, ffmpeg: FfmpegTools
    ) -> None:
        super().__init__(Platform.facebook, tool=tool, credentials=credentials, ffmpeg=ffmpeg)
