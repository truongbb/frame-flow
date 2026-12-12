"""Source adapter running the managed standalone yt-dlp through argv."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from frameflow.domain.enums import Platform
from frameflow.errors import ErrorCode, SourceFailureError
from frameflow.jobs.handlers import JobContext
from frameflow.media.sources.base import DownloadedSource, SourceMetadata, SourceReference
from frameflow.media.sources.credentials import CredentialStore, TemporaryCookies
from frameflow.media.sources.errors import classify_ytdlp_failure, failure_detail
from frameflow.media.tools import FfmpegTools
from frameflow.tools.ytdlp import YtDlpTool

ALLOWED_DOWNLOAD_EXTENSIONS = frozenset({"mp4", "mkv", "webm", "flv", "mov", "m4v"})
INSPECT_TIMEOUT_S = 180.0
COMMON_ARGS = (
    "--ignore-config",
    "--no-playlist",
    "--no-warnings",
    "--no-progress",
    "--no-cache-dir",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _seconds_to_ms(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d * 1000).quantize(Decimal(1), ROUND_HALF_UP))


class YtDlpAdapter:
    """One platform behind yt-dlp; subclasses add site-specific flags."""

    extra_args: Sequence[str] = ("--no-plugin-dirs",)

    def __init__(
        self,
        platform: Platform,
        *,
        tool: YtDlpTool,
        credentials: CredentialStore,
        ffmpeg: FfmpegTools,
    ) -> None:
        self.platform = Platform(platform)
        self.tool = tool
        self.credentials = credentials
        self.ffmpeg = ffmpeg
        self.config_id = f"ytdlp:{self.platform.value}:v1"

    def _cookie_args(self, cookies: TemporaryCookies | None) -> list[str]:
        return ["--cookies", str(cookies.path)] if cookies is not None else []

    def _run(
        self, ctx: JobContext, args: list[str], ref: SourceReference, *, timeout_s: float | None
    ) -> str:
        install = self.tool.require_active(ctx.db.connection())
        with self.credentials.temporary_cookie_file(self.platform) as cookies:
            argv = self.tool.argv(
                install,
                *COMMON_ARGS,
                *self.extra_args,
                *args,
                *self._cookie_args(cookies),
                "--",
                ref.source_ref,
            )
            cp = ctx.run_subprocess(argv, timeout_s=timeout_s)
            stderr = cp.stderr.decode("utf-8", "replace")
            # Scrub this invocation's cookie values (every length) before any reporting.
            safe_stderr = cookies.redact(stderr) if cookies is not None else stderr
        if cp.returncode != 0:
            failure = classify_ytdlp_failure(stderr, had_cookies=cookies is not None)
            detail = failure_detail(safe_stderr)
            if cookies is not None and failure.code == ErrorCode.SOURCE_AUTH_REQUIRED:
                self.credentials.record_result(
                    self.platform, success=False, failure_code=ErrorCode.SOURCE_AUTH_REQUIRED
                )
            raise SourceFailureError(
                failure.code,
                f"{failure.message}: {detail}" if detail else failure.message,
                suggestion=failure.suggestion,
            )
        if cookies is not None:
            self.credentials.record_result(self.platform, success=True)
        return cp.stdout.decode("utf-8", "replace")

    def inspect(self, ref: SourceReference, ctx: JobContext) -> SourceMetadata:
        stdout = self._run(
            ctx, ["--dump-single-json", "--skip-download"], ref, timeout_s=INSPECT_TIMEOUT_S
        )
        try:
            info = json.loads(stdout)
        except json.JSONDecodeError:
            info = None
        if (
            not isinstance(info, dict)
            or info.get("_type") == "playlist"
            or not isinstance(info.get("id"), (str, int))
        ):
            raise SourceFailureError(
                ErrorCode.SOURCE_EXTRACTOR_FAILED,
                "yt-dlp did not describe a single video",
                suggestion="Update yt-dlp in Settings and retry.",
            )
        title = info.get("title")
        return SourceMetadata(
            platform=self.platform,
            platform_source_id=str(info["id"]),
            title=str(title)[:500] if isinstance(title, str) and title else None,
            duration_ms=_seconds_to_ms(info.get("duration")),
        )

    def download(self, ref: SourceReference, ctx: JobContext, dest_dir: Path) -> DownloadedSource:
        ffmpeg, _ = self.ffmpeg.require()
        dest_dir.mkdir(parents=True, exist_ok=True)
        stdout = self._run(
            ctx,
            [
                "--no-mtime",
                "-f",
                "bv*+ba/b",
                "--merge-output-format",
                "mp4/mkv",
                "--ffmpeg-location",
                str(ffmpeg),
                "-o",
                str(dest_dir / "original.%(ext)s"),
                "--print",
                "after_move:filepath",
            ],
            ref,
            timeout_s=None,
        )
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        bad = SourceFailureError(
            ErrorCode.SOURCE_EXTRACTOR_FAILED,
            "yt-dlp did not produce a usable video file",
            suggestion="Update yt-dlp in Settings and retry.",
        )
        if not lines:
            raise bad
        output = Path(lines[-1])
        try:
            resolved = output.resolve(strict=True)
        except (OSError, RuntimeError):
            raise bad from None
        ext = resolved.suffix.lower().lstrip(".")
        if (
            not resolved.is_relative_to(dest_dir.resolve())
            or not resolved.is_file()
            or ext not in ALLOWED_DOWNLOAD_EXTENSIONS
        ):
            raise bad
        return DownloadedSource(
            path=resolved, ext=ext, sha256=_sha256(resolved), size_bytes=resolved.stat().st_size
        )
