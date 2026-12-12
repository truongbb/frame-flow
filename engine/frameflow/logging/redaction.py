"""Redact secrets before formatting log messages and exception traces."""

import logging
import re
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

_secrets: set[str] = set()
_lock = threading.Lock()


def register_secret(value: str) -> None:
    if value:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    with _lock:
        values = sorted(_secrets, key=len, reverse=True)
    for value in values:
        text = text.replace(value, "[REDACTED]")
    text = re.sub(r"(?im)(Authorization:\s*)(?:Bearer\s+)?[^\r\n]+", r"\1Bearer [REDACTED]", text)
    text = re.sub(r"(?i)Bearer\s+[^\s\"',;]+", "Bearer [REDACTED]", text)
    text = re.sub(r"(?im)((?:Set-)?Cookie:\s*)[^\r\n]+", r"\1[REDACTED]", text)
    text = re.sub(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*", r"\1?[REDACTED]", text)
    key = r"(?:api[_-]?key|token|ticket|secret|password|cookie|signature|sig|x-amz-[a-z-]+)"
    text = re.sub(
        r'(?i)(["\']?' + key + r'["\']?\s*[:=]\s*["\']?)([^"\'\s,}&]+)', r"\1[REDACTED]", text
    )
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + "".join(traceback.format_exception(*record.exc_info))
            record.exc_info = None
            record.exc_text = None
        record.msg = redact(message)
        record.args = ()
        return True


def configure_logging(app_data_dir: Path, level: str = "INFO") -> None:
    directory = app_data_dir / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(
            directory / "sidecar.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        ),
    ]
    for handler in handlers:
        handler.addFilter(RedactingFilter())
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=level, handlers=handlers, force=True)
