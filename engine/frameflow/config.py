"""Immutable per-launch loopback sidecar settings."""

import os
from dataclasses import dataclass
from pathlib import Path

from frameflow.domain.enums import Platform
from frameflow.errors import ConfigInvalid


@dataclass(frozen=True)
class SidecarSettings:
    app_data_dir: Path
    api_token: str
    allowed_origins: tuple[str, ...]
    port: int = 0
    ffmpeg_dir: Path | None = None
    log_level: str = "INFO"
    bundled_tools_dir: Path | None = None
    disabled_platforms: frozenset[Platform] = frozenset()
    models_dir: Path | None = None  # defaults to <app-data>/models (R2)

    run_job_worker: bool = False
    # <resources>/runtime/isolated in the packaged app: hashed locks of engines that run in
    # their own package folder (VieNeu-TTS). None in development.
    isolated_runtime_dir: Path | None = None
    ai_recap_studio: bool = False

    def __post_init__(self) -> None:
        if not self.app_data_dir.is_absolute() or len(self.api_token) < 32:
            raise ConfigInvalid(
                "Absolute app data and a launch token of at least 32 characters required"
            )
        if not 0 <= self.port <= 65535:
            raise ConfigInvalid("Invalid sidecar port")
        if self.ffmpeg_dir is not None and not self.ffmpeg_dir.is_absolute():
            raise ConfigInvalid("FFmpeg directory must be absolute")
        if self.bundled_tools_dir is not None and not self.bundled_tools_dir.is_absolute():
            raise ConfigInvalid("Bundled tools directory must be absolute")
        if Platform.local in self.disabled_platforms:
            raise ConfigInvalid("Local file import cannot be disabled")
        if self.models_dir is None:
            object.__setattr__(self, "models_dir", self.app_data_dir / "models")
        elif not self.models_dir.is_absolute():
            raise ConfigInvalid("Models directory must be absolute")
        if self.isolated_runtime_dir is not None and not self.isolated_runtime_dir.is_absolute():
            raise ConfigInvalid("Isolated runtime directory must be absolute")

    @property
    def models_path(self) -> Path:
        """models_dir, always set after construction."""
        assert self.models_dir is not None
        return self.models_dir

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
        tools = os.environ.get("FRAMEFLOW_BUNDLED_TOOLS_DIR")
        disabled = _parse_platforms(os.environ.get("FRAMEFLOW_DISABLED_PLATFORMS", ""))
        models = os.environ.get("FRAMEFLOW_MODELS_DIR")
        isolated = os.environ.get("FRAMEFLOW_ISOLATED_RUNTIME_DIR")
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
            Path(tools) if tools else None,
            disabled,
            Path(models) if models else None,
            # M5 contract: the sidecar runs its job worker unless FRAMEFLOW_JOB_WORKER=0. Neither
            # the desktop shell nor the bundled runtime sets it, so a "0" default left the
            # installed app with every job queued and none running.
            run_job_worker=os.environ.get("FRAMEFLOW_JOB_WORKER", "1") != "0",
            isolated_runtime_dir=Path(isolated) if isolated else None,
            ai_recap_studio=os.environ.get("FRAMEFLOW_AI_RECAP_STUDIO", "").strip().lower()
            in {"1", "true", "yes", "on"},
        )


def _parse_platforms(value: str) -> frozenset[Platform]:
    result: set[Platform] = set()
    for item in value.split(","):
        name = item.strip().lower()
        if not name:
            continue
        try:
            platform = Platform(name)
        except ValueError as exc:
            raise ConfigInvalid(
                f"Unknown platform in FRAMEFLOW_DISABLED_PLATFORMS: {name}"
            ) from exc
        if platform == Platform.local:
            raise ConfigInvalid("Local file import cannot be disabled")
        result.add(platform)
    return frozenset(result)


def recap_enabled(settings: SidecarSettings) -> bool:
    return settings.ai_recap_studio
