"""Effective voice settings per video and the readiness of each voice-clone engine."""

from __future__ import annotations

import sqlite3
from typing import Literal

from frameflow.db.repositories.localization import get_provider_config
from frameflow.db.repositories.workflow import effective_voice_engine
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import DomainModel
from frameflow.domain.voice_engine import (
    ENGINE_LABELS,
    ENGINE_MODEL_IDS,
    ENGINE_ORDER,
    VoiceEngine,
    VoiceEngineField,
    apply_voice_engine,
)
from frameflow.errors import ErrorCode
from frameflow.providers.runtime import current_localization_runtime

EngineStatus = Literal["ready", "not_installed", "unavailable"]


class VoiceEngineStatus(DomainModel):
    engine: VoiceEngineField
    label: str
    provider_id: str
    model_id: str
    status: EngineStatus
    detail: str | None = None


def effective_localization_settings(
    conn: sqlite3.Connection, source: SourceVideo, *, engine: VoiceEngine | None = None
) -> LocalizationSettings | None:
    """The source's settings with a clone voice switched to its effective engine."""
    settings = source.localization_settings
    if settings is None:
        return None
    chosen = engine or effective_voice_engine(conn, source.id)
    return settings.model_copy(update={"voice": apply_voice_engine(settings.voice, chosen)})


def _status(conn: sqlite3.Connection, engine: VoiceEngine) -> VoiceEngineStatus:
    label = ENGINE_LABELS[engine]
    config = get_provider_config(conn, engine.value)

    def make(status: EngineStatus, detail: str | None, model_id: str) -> VoiceEngineStatus:
        return VoiceEngineStatus(
            engine=engine,
            label=label,
            provider_id=engine.value,
            model_id=model_id,
            status=status,
            detail=detail,
        )

    if config is None:
        return make(
            "unavailable",
            f"Provider {engine.value} was removed in Settings → Providers",
            ENGINE_MODEL_IDS[engine],
        )
    model_id = config.model if config.model and config.model != "default" else None
    model_id = model_id or ENGINE_MODEL_IDS[engine]
    try:
        spec = current_localization_runtime().registry.get(config.adapter)
    except KeyError:
        return make("unavailable", f"Adapter {config.adapter} is not available", model_id)
    if spec.availability is None:
        return make("ready", None, model_id)
    try:
        availability = spec.availability(config)
    except Exception:  # noqa: BLE001 - a failing probe reads as unavailable
        return make("unavailable", "Probe failed", model_id)
    if availability.available:
        return make("ready", None, model_id)
    if availability.reason == ErrorCode.LOCAL_MODEL_MISSING:
        return make("not_installed", availability.detail, model_id)
    return make("unavailable", availability.detail, model_id)


def voice_engine_statuses(conn: sqlite3.Connection) -> list[VoiceEngineStatus]:
    return [_status(conn, engine) for engine in ENGINE_ORDER]
