"""Creation of translate/tts jobs and handler registration (startup hook in Task 11)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.localization import LocalizationJobInput, SegmentRef
from frameflow.domain.source import SourceVideo
from frameflow.jobs.handlers import register_handler
from frameflow.jobs.service import create_job

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


def _create(
    tx: Transaction,
    kind: Literal["translate", "tts"],
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None,
) -> Job:
    inp = LocalizationJobInput(
        kind=kind,
        source_video_id=source.id,
        scope="auto" if segment_refs is None else "explicit",
        segment_refs=list(segment_refs or []),
    )
    value = inp.model_dump(mode="json")
    job = create_job(
        tx,
        kind=JobKind(kind),
        project_id=source.project_id,
        source_video_id=source.id,
        input_snapshot_hash=sha256_json(value),
        next_job_id=next_job_id,
    )
    set_job_input(tx, job.id, value)
    return job


def create_translate_job(
    tx: Transaction,
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None = None,
) -> Job:
    """Created state; refs None -> auto scope (pending + stale, resolved once per job)."""
    return _create(
        tx, "translate", source=source, segment_refs=segment_refs, next_job_id=next_job_id
    )


def create_tts_job(
    tx: Transaction,
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None = None,
) -> Job:
    """refs None -> auto synthesis scope; refs [] -> refit/reassemble from cached audio only."""
    return _create(tx, "tts", source=source, segment_refs=segment_refs, next_job_id=next_job_id)


def register_localization_handlers() -> None:
    from frameflow.media.localization.translate_handler import handle_translate

    register_handler(JobKind.translate, handle_translate)
    from frameflow.media.localization.tts_handler import handle_tts

    register_handler(JobKind.tts, handle_tts)


def install_localization(ctx: AppContext) -> None:
    """STARTUP_HOOKS entry (R5): default runtime unless one is configured, then handlers.

    A missing FFmpeg is reported by the tts handler (FFMPEG_UNAVAILABLE), not at startup.
    """
    from frameflow.media.localization.audio import FfmpegAudioOps
    from frameflow.media.tools import resolve_ffmpeg_tools
    from frameflow.providers.registry import default_registry
    from frameflow.providers.runtime import (
        LocalizationRuntime,
        configure_localization_runtime,
        localization_runtime_configured,
    )

    if not localization_runtime_configured():
        configure_localization_runtime(
            LocalizationRuntime(
                registry=default_registry(),
                keystore=ctx.keystore,
                audio=FfmpegAudioOps(resolve_ffmpeg_tools(ctx.settings)),
            )
        )
    register_localization_handlers()
    from frameflow.media.localization.provider_settings import seed_default_providers

    seed_default_providers(ctx.db)
