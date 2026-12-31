import asyncio
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, TypeAdapter
from starlette.middleware.cors import CORSMiddleware

from frameflow.ai.coordinator import start_ai_coordinator, stop_ai_coordinator
from frameflow.ai.media_bridge import install_ai_media
from frameflow.api.capabilities import CapabilityProbes
from frameflow.api.context import AppContext
from frameflow.api.errors import ErrorEnvelope, domain_error_handler, validation_error_handler
from frameflow.api.middleware import (
    ErrorBoundaryMiddleware,
    OriginGuardMiddleware,
    RequestIdMiddleware,
    TokenAuthMiddleware,
)
from frameflow.api.routes import register_routers
from frameflow.api.routes.events import EventAuthenticatedMessage, JobEventMessage
from frameflow.api.schemas.library import (
    SubtitleStyleLibraryCreate,
    SubtitleStyleLibraryUpdate,
    WatermarkLibraryCreate,
    WatermarkLibraryUpdate,
)
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
from frameflow.domain.job import JobEvent
from frameflow.domain.time import SystemClock
from frameflow.errors import ErrorCode, FrameFlowError
from frameflow.jobs.cleanup import cleanup_recap_scratch
from frameflow.jobs.events import EventPublisher
from frameflow.jobs.recap_runtime import start_recap_worker_hook, stop_recap_worker_hook
from frameflow.jobs.runtime import (
    acquire_worker_and_recover_hook,
    start_job_worker_hook,
    stop_job_worker_hook,
)
from frameflow.media.localization.jobs import install_localization
from frameflow.media.render.handlers import install_render_handlers
from frameflow.media.setup import install_media_services_hook
from frameflow.media.sources.services import (
    install_baseline_ytdlp_hook,
    register_source_handlers_hook,
)
from frameflow.media.sources.thumbnail_repair import stop_thumbnail_repairs
from frameflow.process_tree import terminate_descendants
from frameflow.services.auto_mode import start_auto_mode_hook, stop_auto_mode_hook

_schema_models: list[type[BaseModel]] = [
    ErrorEnvelope,
    # Sent as the multipart ``data`` field of the library create/update routes.
    WatermarkLibraryCreate,
    WatermarkLibraryUpdate,
    SubtitleStyleLibraryCreate,
    SubtitleStyleLibraryUpdate,
    JobEvent,
    EventAuthenticatedMessage,
    JobEventMessage,
]


def register_openapi_schema(model: type[BaseModel]) -> None:
    if model not in _schema_models:
        _schema_models.append(model)


def run_migrations(ctx: AppContext) -> None:
    migrate(ctx.db)


# Startup hooks are non-destructive; anything that removes files or fails live work
# belongs in frameflow.jobs.handlers.RECOVERY_HOOKS (run under the worker lock, R18).
STARTUP_HOOKS: list[Callable[[AppContext], None]] = [
    run_migrations,
    install_baseline_ytdlp_hook,
    register_source_handlers_hook,
    install_media_services_hook,
    install_localization,
    install_ai_media,
    install_render_handlers,
    acquire_worker_and_recover_hook,
    start_job_worker_hook,
    lambda ctx: cleanup_recap_scratch(ctx.settings.app_data_dir) if ctx.settings.run_job_worker else None,
    start_recap_worker_hook,
    start_ai_coordinator,
    start_auto_mode_hook,
]

SHUTDOWN_HOOKS: list[Callable[[AppContext], None]] = [stop_auto_mode_hook, stop_thumbnail_repairs, stop_recap_worker_hook, stop_ai_coordinator, stop_job_worker_hook]


def create_app(
    settings: SidecarSettings,
    *,
    context: AppContext | None = None,
    extra_routers: Sequence[APIRouter] = (),
) -> FastAPI:
    own_context = context is None
    if context is None:
        settings.app_data_dir.mkdir(parents=True, exist_ok=True)
        clock = SystemClock()
        publisher = EventPublisher(clock)
        context = AppContext(
            settings,
            Database(settings.db_path, publisher=publisher, clock=clock),
            publisher,
            clock,
            CapabilityProbes(),
        )
    ctx = context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ctx.publisher.bind_loop(asyncio.get_running_loop())
        for hook in STARTUP_HOOKS:
            hook(ctx)
        probe_thread = threading.Thread(target=ctx.probes.run, args=(settings,), daemon=True)
        probe_thread.start()
        callback = getattr(app.state, "ready_callback", None)
        if callback:
            callback()
        try:
            yield
        finally:
            try:
                for hook in SHUTDOWN_HOOKS:
                    hook(ctx)
                # FFmpeg, yt-dlp and worker children must not outlive the engine (M8).
                await asyncio.to_thread(terminate_descendants, grace_s=3.0)
            finally:
                if own_context:
                    ctx.db.close()

    app = FastAPI(
        title="FrameFlow local API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.context = ctx
    app.add_exception_handler(FrameFlowError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_middleware(ErrorBoundaryMiddleware)
    app.add_middleware(TokenAuthMiddleware, token=settings.api_token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-FrameFlow-Project"],
        expose_headers=["X-Request-ID"],
        allow_credentials=False,
    )
    app.add_middleware(OriginGuardMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(RequestIdMiddleware)
    register_routers(app)
    for router in extra_routers:
        app.include_router(router)
    original_openapi = app.openapi

    def openapi() -> dict[str, object]:
        schema = original_openapi()
        schemas = schema.setdefault("components", {}).setdefault("schemas", {})
        for model in _schema_models:
            generated = model.model_json_schema(ref_template="#/components/schemas/{model}")
            for name, value in generated.pop("$defs", {}).items():
                schemas[name] = value
            schemas[model.__name__] = generated
        schemas["ErrorCode"] = TypeAdapter(ErrorCode).json_schema()
        return schema

    app.openapi = openapi  # type: ignore[method-assign]  # FastAPI documented OpenAPI override
    return app
