"""Bounded, redacted logs attributed to one video and worker attempt."""

from __future__ import annotations

import json
import logging
import threading
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from frameflow.domain.time import SystemClock, format_utc
from frameflow.logging.redaction import redact

if TYPE_CHECKING:
    from frameflow.jobs.context import WorkerJobContext

MAX_BYTES = 2 * 1024 * 1024


def _path(app_data: Path, source_id: str) -> Path:
    return app_data / "logs" / "videos" / f"{UUID(source_id)}.jsonl"


class _VideoFormatter(logging.Formatter):
    def __init__(self, ctx: WorkerJobContext) -> None:
        super().__init__()
        self.ctx = ctx

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + "".join(traceback.format_exception(*record.exc_info))
        return json.dumps({
            "id": uuid4().hex,
            "timestamp": format_utc(SystemClock().now()),
            "job_id": self.ctx.job.id,
            "kind": str(self.ctx.job.kind),
            "attempt": self.ctx.attempt.attempt_number,
            "level": record.levelname,
            "message": redact(message)[:16_000],
        }, ensure_ascii=False)


class _VideoHandler(RotatingFileHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # Do not print unredacted record arguments if diagnostic storage fails.
        pass


@contextmanager
def video_log_scope(ctx: WorkerJobContext) -> Iterator[None]:
    if ctx.job.source_video_id is None:
        yield
        return
    handler: RotatingFileHandler | None = None
    logger = logging.getLogger("frameflow")
    try:
        path = _path(ctx.app_data_dir, ctx.job.source_video_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = _VideoHandler(path, maxBytes=MAX_BYTES, backupCount=1, encoding="utf-8")
        handler.setFormatter(_VideoFormatter(ctx))
        owner_thread = threading.get_ident()
        handler.addFilter(lambda record: record.thread == owner_thread)
        logger.addHandler(handler)
    except OSError:
        # Diagnostic storage must not prevent processing a video.
        if handler is not None:
            handler.close()
            handler = None
    try:
        logging.getLogger(__name__).info("Started %s · attempt %s", ctx.job.kind, ctx.attempt.attempt_number)
        yield
    finally:
        if handler is not None:
            logger.removeHandler(handler)
            handler.close()


def write_video_log(ctx: WorkerJobContext, level: int, message: str) -> None:
    """Append one line to the video's log outside a ``video_log_scope`` (best effort)."""
    if ctx.job.source_video_id is None:
        return
    try:
        path = _path(ctx.app_data_dir, ctx.job.source_video_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = _VideoHandler(path, maxBytes=MAX_BYTES, backupCount=1, encoding="utf-8")
    except OSError:
        return
    try:
        handler.setFormatter(_VideoFormatter(ctx))
        handler.handle(logging.LogRecord("frameflow.jobs.worker", level, __file__, 0, message, None, None))
    finally:
        handler.close()


def read_video_logs(app_data: Path, source_id: str, *, limit: int = 300) -> tuple[list[dict[str, Any]], bool]:
    path = _path(app_data, source_id)
    entries: list[dict[str, Any]] = []
    truncated = path.with_suffix(".jsonl.1").exists()
    for file in (path.with_suffix(".jsonl.1"), path):
        try:
            with file.open("rb") as stream:
                size = file.stat().st_size
                if size > MAX_BYTES:
                    stream.seek(size - MAX_BYTES)
                    stream.readline()
                    truncated = True
                for line in stream:
                    try:
                        row = json.loads(line)
                        keys = ("id", "timestamp", "job_id", "kind", "level", "message")
                        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in keys) or type(row.get("attempt")) is not int:
                            continue
                        row = {key: row[key] for key in (*keys, "attempt")}
                        row["message"] = redact(str(row["message"]))
                        entries.append(row)
                    except (ValueError, TypeError):
                        continue  # A concurrent writer may not have finished its last line.
        except FileNotFoundError:
            continue
    return list(reversed(entries[-limit:])), truncated or len(entries) > limit
