"""Shared source services: adapters, credentials, managed yt-dlp and FFmpeg paths."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.domain.enums import JobKind, Platform
from frameflow.domain.hashing import sha256_json
from frameflow.domain.source import SourceVideo
from frameflow.jobs.handlers import RECOVERY_HOOKS, HandlerOutcome, JobContext, register_handler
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
    if platform == Platform.tiktok:
        from frameflow.media.sources.tiktok import TikTokAdapter

        return TikTokAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)
    if platform == Platform.facebook:
        from frameflow.media.sources.facebook import FacebookAdapter

        return FacebookAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)
    if platform == Platform.youtube:
        from frameflow.media.sources.youtube import YouTubeAdapter

        return YouTubeAdapter(tool=tool, credentials=credentials, ffmpeg=ffmpeg)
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


def source_job_input_hash(kind: JobKind, source: SourceVideo) -> str:
    """Input identity for download/proxy jobs (used by M5's chain builder)."""
    return sha256_json(
        {
            "kind": JobKind(kind).value,
            "source_id": source.id,
            "platform": source.platform,
            "source_ref": source.source_ref,
        }
    )


def register_source_handlers(services: SourceServices) -> None:
    from frameflow.media.sources.download_job import handle_download
    from frameflow.media.sources.proxy_job import handle_proxy
    from frameflow.tools.update import handle_tool_update

    def download(ctx: JobContext) -> HandlerOutcome:
        return handle_download(ctx, services=services)

    def tool_update(ctx: JobContext) -> HandlerOutcome:
        return handle_tool_update(ctx, tool=services.tool, releases=services.releases)

    def proxy(ctx: JobContext) -> HandlerOutcome:
        return handle_proxy(ctx, services=services)

    register_handler(JobKind.download, download)
    register_handler(JobKind.proxy, proxy)
    register_handler(JobKind.tool_update, tool_update)


def _run_tool(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
    from frameflow.jobs.handlers import CancelToken
    from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

    return run_cancellable_subprocess(argv, cancel=CancelToken(), timeout_s=30)


def install_baseline_ytdlp_hook(ctx: AppContext) -> None:
    """Startup hook: copy the bundled yt-dlp on first launch (non-destructive)."""
    from frameflow.tools.ytdlp import install_baseline_ytdlp

    services = get_source_services(ctx)
    install_baseline_ytdlp(ctx.db, services.tool, ctx.settings.bundled_tools_dir, run=_run_tool)


def register_source_handlers_hook(ctx: AppContext) -> None:
    register_source_handlers(get_source_services(ctx))


def scrub_credentials_hook(ctx: AppContext) -> None:
    """Recovery hook (R18/R22): removes orphaned plaintext cookie files under the lock."""
    from frameflow.media.sources.credentials import scrub_credential_tmp

    scrub_credential_tmp(ctx.settings.app_data_dir)


def _register_recovery_hooks() -> None:
    from frameflow.media.sources.download_job import mark_interrupted_downloads

    for hook in (scrub_credentials_hook, mark_interrupted_downloads):
        if hook not in RECOVERY_HOOKS:
            RECOVERY_HOOKS.append(hook)


_register_recovery_hooks()
