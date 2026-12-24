"""Startup wiring for M3: model registry, extraction/separation/install handlers, probes."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING, Literal

from frameflow.domain.enums import JobKind
from frameflow.jobs.handlers import RECOVERY_HOOKS, register_handler
from frameflow.media.extraction.backends import BackendRegistry, default_backend_registry
from frameflow.media.extraction.handler import ExtractHandler
from frameflow.media.extraction.service import fail_interrupted_extractions
from frameflow.media.models.catalog import MODEL_CATALOG, ModelSpec
from frameflow.media.models.handler import ModelInstallHandler
from frameflow.media.models.install import Downloader, HttpsDownloader
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.separation.handler import SeparateHandler
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.media.tts_local.vieneu_runtime import clean_vieneu_staging, ensure_vieneu_runtime
from frameflow.services.model_removal import clean_staging

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


def clean_model_staging(ctx: AppContext) -> None:
    """Recovery hook (R18): clear model staging left by a crash."""
    clean_staging(ctx.settings.models_path, ctx.db)


def install_media_services(
    ctx: AppContext,
    *,
    catalog: Sequence[ModelSpec] = MODEL_CATALOG,
    backends: BackendRegistry | None = None,
    downloader: Downloader | None = None,
) -> ModelRegistry:
    """Registers handlers and probes; registers (never runs) the recovery hooks."""
    tools = resolve_ffmpeg_tools(ctx.settings)  # missing binaries fail jobs via require_ffmpeg
    registry = ModelRegistry(ctx.settings.models_path, catalog, db=ctx.db)
    ctx.model_registry = registry
    backends = backends or default_backend_registry()
    register_handler(
        JobKind.extract, ExtractHandler(tools=tools, registry=registry, backends=backends)
    )
    register_handler(
        JobKind.separate, SeparateHandler(tools=tools, registry=registry, backends=backends)
    )
    register_handler(
        JobKind.model_install,
        ModelInstallHandler(
            registry,
            downloader or HttpsDownloader(),
            runtime_installers={
                "vieneu": lambda cancel: ensure_vieneu_runtime(ctx.settings, cancel)
            },
        ),
    )
    areas: tuple[Literal["ocr", "asr", "separation"], ...] = ("ocr", "asr", "separation")
    for area in areas:
        ctx.probes.register_backend_probe(area, partial(backends.availability, area, registry))
    ctx.probes.set_models_provider(registry.list_states)
    for hook in (clean_model_staging, clean_vieneu_staging, fail_interrupted_extractions):
        if hook not in RECOVERY_HOOKS:
            RECOVERY_HOOKS.append(hook)
    return registry


def install_media_services_hook(ctx: AppContext) -> None:
    install_media_services(ctx)
