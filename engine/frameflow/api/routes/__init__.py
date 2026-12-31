from fastapi import FastAPI

from . import (
    ai_connections,
    ai_quota,
    ai_runs,
    assets,
    attention,
    auto_mode,
    batches,
    editor,
    events,
    jobs,
    library_from_source,
    localization,
    media,
    presets,
    projects,
    recap,
    recap_jobs,
    render,
    settings,
    setup,
    source_library,
    sources,
    subtitle_style_library,
    system,
    tools,
    voices,
    watermark_library,
    workflow,
)

ROUTERS = [
    ai_connections.router,
    ai_quota.router,
    ai_runs.router,
    system.router,
    events.router,
    projects.router,
    attention.router,
    auto_mode.router,
    recap.router,
    # Before presets and the library routers: its literal /from-source paths must never be taken
    # by a /{id} route.
    library_from_source.router,
    presets.router,
    batches.router,
    jobs.router,
    sources.router,
    editor.router,
    localization.router,
    render.router,
    media.router,
    assets.router,
    settings.router,
    setup.router,
    tools.router,
    voices.router,
    watermark_library.router,
    subtitle_style_library.router,
    source_library.router,
    workflow.router, recap_jobs.router,
]


def register_routers(app: FastAPI) -> None:
    for router in ROUTERS:
        app.include_router(router)
