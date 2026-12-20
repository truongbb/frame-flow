"""Helpers shared by the translate and tts handlers."""

from __future__ import annotations

import sqlite3
from typing import Any

from frameflow.db.repositories.job_inputs import get_job_input, without_handoff
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.db.repositories.localization import get_provider_config
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.localization import LocalizationJobInput, ProviderConfig
from frameflow.domain.source import SourceVideo
from frameflow.errors import ErrorCode, NotFound
from frameflow.jobs.handlers import HandlerOutcome, JobContext


def load_job_input(ctx: JobContext) -> LocalizationJobInput:
    stored = get_job_input(ctx.db.connection(), ctx.job.id)
    if stored is None:
        raise NotFound("Localization job input not found")
    # A workflow chain's last translate job also carries the AI hand-off marker.
    return LocalizationJobInput.model_validate(without_handoff(stored))


def load_source(conn: sqlite3.Connection, source_video_id: str) -> SourceVideo:
    source = get_source_video(conn, source_video_id)
    if source is None:
        raise NotFound("Source not found")
    return source


def fence(ctx: JobContext, conn: sqlite3.Connection) -> None:
    check_attempt_fence(
        conn,
        job_id=ctx.job.id,
        attempt_id=ctx.attempt.id,
        input_snapshot_hash=ctx.job.input_snapshot_hash,
    )


def config_identity(config: ProviderConfig | dict[str, Any] | None) -> dict[str, Any] | None:
    """Semantic identity of a provider config (updated_at is not part of it)."""
    if config is None:
        return None
    data = config.model_dump(mode="json") if isinstance(config, ProviderConfig) else dict(config)
    data.pop("updated_at", None)
    return data


def current_config_identity(conn: sqlite3.Connection, provider_id: str) -> dict[str, Any] | None:
    return config_identity(get_provider_config(conn, provider_id))


def outcome_json(outcome: HandlerOutcome) -> dict[str, object]:
    return {
        "state": outcome.state,
        "error_code": outcome.error_code.value if outcome.error_code else None,
        "output_artifact_id": outcome.output_artifact_id,
    }


def outcome_from(value: object) -> HandlerOutcome:
    assert isinstance(value, dict)
    code = value.get("error_code")
    return HandlerOutcome(
        state=value["state"],
        error_code=ErrorCode(code) if code else None,
        output_artifact_id=value.get("output_artifact_id"),
    )


def stale_outcome(affected: list[str]) -> HandlerOutcome:
    detail = "Inputs changed while the job ran; request a new job"
    if affected:
        detail += f" (affected: {', '.join(sorted(set(affected))[:20])})"
    return HandlerOutcome("waiting_review", ErrorCode.DEPENDENCIES_STALE, error_detail=detail)
