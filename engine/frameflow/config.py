"""Immutable per-launch loopback sidecar settings."""

import os
from dataclasses import dataclass
from pathlib import Path

from frameflow.errors import ConfigInvalid


@dataclass(frozen=True)
class SidecarSettings:
    app_data_dir: Path
    api_token: str
    allowed_origins: tuple[str, ...]
    port: int = 0
    ffmpeg_dir: Path | None = None
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not self.app_data_dir.is_absolute() or len(self.api_token) < 32:
            raise ConfigInvalid(
                "Absolute app data and a launch token of at least 32 characters required"
            )
        if not 0 <= self.port <= 65535:
            raise ConfigInvalid("Invalid sidecar port")
        if self.ffmpeg_dir is not None and not self.ffmpeg_dir.is_absolute():
            raise ConfigInvalid("FFmpeg directory must be absolute")

    @property
    def db_path(self) -> Path:
        return self.app_data_dir / "frameflow.db"

    @classmethod
    def from_env(cls) -> "SidecarSettings":
        token = os.environ.pop("FRAMEFLOW_API_TOKEN", "")
        root = os.environ.get("FRAMEFLOW_APP_DATA", "")
        if not root:
            raise ConfigInvalid("FRAMEFLOW_APP_DATA is required")
        try:
            port = int(os.environ.get("FRAMEFLOW_SIDECAR_PORT", "0"))
        except ValueError as exc:
            raise ConfigInvalid("Invalid sidecar port") from exc
        ffmpeg = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
        return cls(
            Path(root),
            token,
            tuple(
                x.strip()
                for x in os.environ.get(
                    "FRAMEFLOW_ALLOWED_ORIGINS",
                    "tauri://localhost,http://tauri.localhost,https://tauri.localhost",
                ).split(",")
                if x.strip()
            ),
            port,
            Path(ffmpeg) if ffmpeg else None,
            os.environ.get("FRAMEFLOW_LOG_LEVEL", "INFO"),
        )
