"""Creation of translate/tts jobs and handler registration (startup hook in Task 11)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.db.repositories.workflow import effective_voice_engine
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
        voice_engine=effective_voice_engine(tx.conn, source.id) if kind == "tts" else None,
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
    install_local_resources(ctx)
    from frameflow.providers.tts_f5 import F5Runtime, configure_f5_runtime

    configure_f5_runtime(F5Runtime(models=ctx.model_registry))
    from frameflow.providers.tts_vizip import VizipRuntime, configure_vizip_runtime

    configure_vizip_runtime(VizipRuntime(models=ctx.model_registry))
    from frameflow.media.tts_local.vieneu_runtime import vieneu_lock_path
    from frameflow.providers.tts_vieneu import VieneuRuntime, configure_vieneu_runtime
    configure_vieneu_runtime(VieneuRuntime(
        models=ctx.model_registry, app_data_dir=ctx.settings.app_data_dir,
        lock=vieneu_lock_path(ctx.settings),
    ))
    from frameflow.jobs.handlers import RECOVERY_HOOKS

    if sweep_ollama_aliases not in RECOVERY_HOOKS:
        RECOVERY_HOOKS.append(sweep_ollama_aliases)


def install_local_resources(ctx: AppContext) -> None:
    """Unload configured and used Ollama endpoints before any in-process heavy load."""
    from frameflow.db.repositories.localization import list_provider_configs
    from frameflow.media.local_resources import local_resources
    from frameflow.providers.runtime import current_localization_runtime
    from frameflow.providers.translation_ollama import ADAPTER, OllamaDaemon, base_url_of

    runtime = current_localization_runtime()

    def remember_configured() -> None:
        for config in list_provider_configs(ctx.db.connection()):
            if config.adapter == ADAPTER:
                runtime.remember_ollama_endpoint(base_url_of(config))

    remember_configured()

    def unload_all() -> None:
        # Read current settings each time: the app can change ports without restarting.
        # Used frozen configs are remembered by the builder, independent of settings.
        remember_configured()
        for url in sorted(runtime.ollama_endpoints()):
            try:
                OllamaDaemon(url).unload_all()
            except Exception:
                # One stopped daemon must not prevent unloading the remaining endpoints.
                logging.getLogger(__name__).debug("Ollama unload request failed", exc_info=True)

    policy = local_resources()
    if policy.ollama_unload is None:
        policy.ollama_unload = unload_all


LIVE_JOB_STATES = ("created", "queued", "running")


def sweep_ollama_aliases(ctx: AppContext) -> None:
    """Recovery hook (R18): delete frameflow-* Ollama aliases whose job is not live."""
    from frameflow.db.repositories.localization import list_provider_configs
    from frameflow.providers.translation_ollama import (
        ADAPTER,
        base_url_of,
        sweep_job_aliases,
    )

    conn = ctx.db.connection()
    placeholders = ",".join("?" for _ in LIVE_JOB_STATES)
    live = {
        row[0]
        for row in conn.execute(
            f"SELECT id FROM jobs WHERE state IN ({placeholders})", LIVE_JOB_STATES
        )
    }
    urls = {base_url_of(c) for c in list_provider_configs(conn) if c.adapter == ADAPTER}
    for url in sorted(urls):
        sweep_job_aliases(live, url)
