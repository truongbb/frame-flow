"""Shared source services: adapters, credentials, managed yt-dlp and FFmpeg paths."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceAdapter
from frameflow.media.sources.credentials import CredentialStore
from frameflow.media.tools import FfmpegTools
from frameflow.tools.releases import ReleaseSource
from frameflow.tools.ytdlp import YtDlpTool

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


@dataclass(frozen=True)
class SourceServices:
    app_data_dir: Path
    ffmpeg: FfmpegTools
    tool: YtDlpTool
    credentials: CredentialStore
    releases: ReleaseSource
    disabled_platforms: frozenset[Platform]


def adapter_for(platform: Platform, services: SourceServices) -> SourceAdapter:
    platform = Platform(platform)
    if platform == Platform.local:
        from frameflow.media.sources.local import LocalFileAdapter

        return LocalFileAdapter()
    tool, credentials, ffmpeg = services.tool, services.credentials, services.ffmpeg
    if platform == Platform.bilibili:
        from frameflow.media.sources.bilibili import BilibiliAdapter

        return BilibiliAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)
    if platform == Platform.douyin:
        from frameflow.media.sources.douyin import DouyinAdapter

        return DouyinAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)
    from frameflow.media.sources.rednote import RedNoteAdapter

    return RedNoteAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)


def get_source_services(ctx: AppContext) -> SourceServices:
    """Build the default services once and cache them on the app context."""
    if isinstance(ctx.source_services, SourceServices):
        return ctx.source_services
    from frameflow.media.tools import resolve_ffmpeg_tools
    from frameflow.tools.releases import GitHubReleaseSource

    settings = ctx.settings
    services = SourceServices(
        app_data_dir=settings.app_data_dir,
        ffmpeg=resolve_ffmpeg_tools(settings),
        tool=YtDlpTool(settings.app_data_dir),
        credentials=CredentialStore(ctx.db, settings.app_data_dir, ctx.keystore),
        releases=GitHubReleaseSource(),
        disabled_platforms=settings.disabled_platforms,
    )
    ctx.source_services = services
    return services
