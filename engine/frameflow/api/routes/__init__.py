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
    settings,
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
    tools.router,
]


def register_routers(app: FastAPI) -> None:
    for router in ROUTERS:
        app.include_router(router)
