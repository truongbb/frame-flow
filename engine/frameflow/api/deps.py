from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, cast

from fastapi import Depends, Header, Request
from pydantic import TypeAdapter, ValidationError

from frameflow.api.context import AppContext
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.repositories.projects import get_project
from frameflow.domain.project import Project
from frameflow.domain.time import Clock
from frameflow.domain.types import UUIDStr
from frameflow.errors import NotFound, ValidationFailed
from frameflow.jobs.events import EventPublisher

if TYPE_CHECKING:
    from frameflow.jobs.worker import JobWorker


def get_context(request: Request) -> AppContext:
    return cast(AppContext, request.app.state.context)


ContextDep = Annotated[AppContext, Depends(get_context)]


def get_db(ctx: ContextDep) -> Database:
    return ctx.db


def get_clock(ctx: ContextDep) -> Clock:
    return ctx.clock


def get_publisher(ctx: ContextDep) -> EventPublisher:
    return ctx.publisher


def get_settings(ctx: ContextDep) -> SidecarSettings:
    return ctx.settings


def require_project(
    ctx: ContextDep, x_frameflow_project: Annotated[str | None, Header()] = None
) -> Project:
    try:
        project_id = TypeAdapter(UUIDStr).validate_python(x_frameflow_project)
    except ValidationError as exc:
        raise ValidationFailed(
            "A valid project header is required",
            field_errors={"header.x-frameflow-project": ["Expected a project UUID"]},
        ) from exc
    project = get_project(ctx.db.connection(), project_id)
    if project is None:
        raise NotFound("Project not found")
    from frameflow.services.project_folder import require_available

    # A missing or moving folder leaves the project visible but unusable until reopened.
    require_available(project)
    return project


DbDep = Annotated[Database, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]
PublisherDep = Annotated[EventPublisher, Depends(get_publisher)]
SettingsDep = Annotated[SidecarSettings, Depends(get_settings)]
ProjectDep = Annotated[Project, Depends(require_project)]


def get_worker(request: Request) -> JobWorker | None:
    return get_context(request).worker


WorkerDep = Annotated["JobWorker | None", Depends(get_worker)]
