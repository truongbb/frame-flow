from fastapi import FastAPI

from . import (
    ai_connections,
    ai_runs,
    assets,
    batches,
    editor,
    events,
    jobs,
    localization,
    media,
    presets,
    projects,
    recap,
    render,
    settings,
    setup,
    sources,
    system,
    tools,
    voices,
    workflow, recap_jobs,
)

ROUTERS = [
    ai_connections.router,
    ai_runs.router,
    system.router,
    events.router,
    projects.router,
    recap.router,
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
    workflow.router, recap_jobs.router,
]


def register_routers(app: FastAPI) -> None:
    for router in ROUTERS:
        app.include_router(router)
