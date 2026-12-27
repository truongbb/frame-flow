"""YouTube URL recognition and canonicalization (videos and Shorts, never playlists)."""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qs

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.sources.ytdlp_adapter import FULL_HD_ARGS, YtDlpAdapter
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
SHORT_HOST = "youtu.be"
VIDEO_ID = re.compile(r"^[0-9A-Za-z_-]{11}$")
VIDEO_PATH = re.compile(r"^/(?:shorts|live|embed|v)/([0-9A-Za-z_-]{11})/?$")


def parse_youtube_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    video_id = ""
    if host == SHORT_HOST:
        video_id = url.path.strip("/")
    elif host not in HOSTS:
        return None
    elif url.path.rstrip("/") == "/watch":
        video_id = parse_qs(url.query).get("v", [""])[0]
    elif m := VIDEO_PATH.match(url.path):
        video_id = m.group(1)
    if not VIDEO_ID.match(video_id):
        return None
    return SourceReference(
        Platform.youtube, f"https://www.youtube.com/watch?v={video_id}", video_id
    )


class YouTubeAdapter(YtDlpAdapter):
    """YouTube through yt-dlp; the isolation point for YouTube-specific flags."""

    extra_args = FULL_HD_ARGS

    def __init__(
        self, *, tool: YtDlpTool, credentials: CredentialStore, ffmpeg: FfmpegTools
    ) -> None:
        super().__init__(Platform.youtube, tool=tool, credentials=credentials, ffmpeg=ffmpeg)
