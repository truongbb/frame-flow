"""Source adapter running the managed standalone yt-dlp through argv."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Sequence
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
    "--no-color",
    "--socket-timeout",
    "20",
    # Ride out brief connection drops inside one run; a whole failed run is retried by the
    # worker with a backoff (jobs/policy.py).
    "--retries",
    "5",
    "--fragment-retries",
    "10",
    "--extractor-retries",
    "3",
)

# Sites that also offer 4K: take Full HD (by the short side, so portrait videos keep theirs) and,
# at that size, the codecs that need no conversion to play.
FULL_HD_ARGS = ("--no-plugin-dirs", "-S", "res:1080,vcodec:h264,acodec:aac")

PROGRESS_PREFIX = "frameflow-progress:"


def _bytes(value: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return ""


def report_download_progress(ctx: JobContext, line: str) -> None:
    if not line.startswith(PROGRESS_PREFIX):
        return
    try:
        data = json.loads(line[len(PROGRESS_PREFIX) :])
        if not isinstance(data, dict):
            return

        def number(key: str) -> float:
            n = data.get(key)
            return (
                float(n)
                if not isinstance(n, bool)
                and isinstance(n, (int, float))
                and math.isfinite(n)
                and n > 0
                else 0
            )

        downloaded = number("downloaded_bytes")
        total = number("total_bytes") or number("total_bytes_estimate")
        speed, eta = number("speed"), number("eta")
        message = f"Downloading · {_bytes(downloaded)}"
        if total:
            message += f" / {_bytes(total)}"
        if speed:
            message += f" · {_bytes(speed)}/s"
        if eta:
            message += f" · {int(eta)}s remaining"
        ctx.progress(0.15 + 0.55 * min(downloaded / total, 1) if total else 0.15, message)
    except (ValueError, TypeError, OverflowError):
        return  # Ignore ordinary stdout and malformed progress, never expose URLs/cookies.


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
    format_selector = "bv*+ba/b"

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
        self,
        ctx: JobContext,
        args: list[str],
        ref: SourceReference,
        *,
        timeout_s: float | None,
        on_output_line: Callable[[str], None] | None = None,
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
            cp = ctx.run_subprocess(argv, timeout_s=timeout_s, on_output_line=on_output_line)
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
        if info.get("is_live") or info.get("live_status") == "is_upcoming":
            raise SourceFailureError(
                ErrorCode.SOURCE_UNAVAILABLE,
                "This is a live stream",
                suggestion="Add the video after the stream has ended.",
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
                "--progress",
                "--newline",
                "--progress-delta",
                "1",
                "--progress-template",
                f"download:{PROGRESS_PREFIX}%(progress)j",
                "--concurrent-fragments",
                "4",
                "--no-mtime",
                "-f",
                self.format_selector,
                "--merge-output-format",
                "mp4/mkv",
                "--write-thumbnail",
                "--convert-thumbnails",
                "jpg",
                "--ffmpeg-location",
                str(ffmpeg),
                "-o",
                str(dest_dir / "original.%(ext)s"),
                "--print",
                "after_move:filepath",
            ],
            ref,
            timeout_s=None,
            on_output_line=lambda line: report_download_progress(ctx, line),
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
        thumbnail = dest_dir / "original.jpg"
        return DownloadedSource(
            path=resolved, ext=ext, sha256=_sha256(resolved), size_bytes=resolved.stat().st_size,
            thumbnail_path=thumbnail if thumbnail.is_file() else None,
        )
