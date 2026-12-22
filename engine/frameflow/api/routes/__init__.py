from fastapi import FastAPI

from . import (
    assets,
    batches,
    editor,
    events,
    jobs,
    localization,
    media,
    presets,
    projects,
    render,
    runtime,
    settings,
    setup,
    sources,
    system,
    tools,
)

ROUTERS = [
    system.router,
    events.router,
    projects.router,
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
    runtime.router,
]


def register_routers(app: FastAPI) -> None:
    for router in ROUTERS:
        app.include_router(router)
