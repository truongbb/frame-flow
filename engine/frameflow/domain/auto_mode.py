"""Persistent opt-in settings and the public unattended-work status."""

from pydantic import BaseModel, ConfigDict, Field


class AutoModeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    max_concurrent_videos: int = Field(default=10, ge=1, le=50, strict=True)
    allow_connection_switch: bool = False
    time_limit_hours: float = Field(default=3, ge=0.25, le=24, allow_inf_nan=False)


class AutoModeCounts(BaseModel):
    running: int = 0
    queued: int = 0
    waiting_quota: int = 0
    gave_up: int = 0
    needs_human: int = 0


class AutoModeItem(BaseModel):
    id: str
    source_id: str
    project_id: str
    state: str
    detail: str | None = None
    started_at: str
    next_attempt_at: str | None = None


class AutoModeActionView(BaseModel):
    id: str
    at: str
    source_id: str | None = None
    project_id: str | None = None
    action: str
    detail: str | None = None


class AutoModeStatus(BaseModel):
    settings: AutoModeSettings
    counts: AutoModeCounts
    next_resume_at: str | None = None
    recent_actions: list[AutoModeActionView]
    items: list[AutoModeItem]
