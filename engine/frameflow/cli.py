"""Headless job processing with the sidecar's exact startup/lock lifecycle."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from frameflow.api import app as app_module
from frameflow.api.capabilities import CapabilityProbes
from frameflow.api.context import AppContext
from frameflow.api.routes.projects import validate_root
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.presets import list_presets
from frameflow.db.repositories.projects import insert_project, list_projects
from frameflow.db.repositories.sources import get_source_video, list_sources_by_batch
from frameflow.domain.enums import JobState
from frameflow.domain.project import Project
from frameflow.domain.time import SystemClock
from frameflow.domain.types import new_id
from frameflow.errors import FrameFlowError, ProjectRootInvalid
from frameflow.jobs.chains import render_ready_sources, start_batch
from frameflow.jobs.cleanup import enqueue_cleanup_if_due
from frameflow.jobs.events import EventPublisher
from frameflow.jobs.service import cancel_job
from frameflow.jobs.worker import JobWorker, default_job_concurrency
from frameflow.media.render import RENDERER_VERSION
from frameflow.media.render.encoder import ffmpeg_version
from frameflow.media.sources.base import SourceInput
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.services.intake import create_batch_from_inputs
from frameflow.services.source_view import compute_source_review


def default_worker_factory(ctx: AppContext) -> JobWorker:
    return JobWorker(
        ctx.db,
        app_data_dir=ctx.settings.app_data_dir,
        clock=ctx.clock,
        max_concurrency=default_job_concurrency(),
    )


def build_cli_context(app_data_dir: Path) -> AppContext:
    import secrets

    ffmpeg = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
    settings = SidecarSettings(
        app_data_dir.resolve(),
        secrets.token_urlsafe(32),
        (),
        ffmpeg_dir=Path(ffmpeg) if ffmpeg else None,
        run_job_worker=False,
    )
    clock = SystemClock()
    publisher = EventPublisher(clock)
    return AppContext(
        settings,
        Database(settings.db_path, publisher=publisher, clock=clock),
        publisher,
        clock,
        CapabilityProbes(),
    )


def _app_data() -> Path:
    from frameflow.__main__ import _default_app_data

    return Path(os.environ.get("FRAMEFLOW_APP_DATA", str(_default_app_data())))


def _project(ctx: AppContext, directory: Path) -> Project:
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ProjectRootInvalid() from exc
    root = validate_root(str(directory.resolve()), ctx.settings.app_data_dir)
    for project in list_projects(ctx.db.connection()):
        if Path(project.root_path) == root:
            return project
    for name in ("sources", "work", "assets", "snapshots", "previews", "outputs"):
        (root / name).mkdir(exist_ok=True)
    with ctx.db.transaction() as tx:
        return insert_project(
            tx,
            Project(
                id=new_id(),
                name=root.name,
                root_path=str(root),
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


def _startup(ctx: AppContext) -> bool:
    for hook in app_module.STARTUP_HOOKS:
        hook(ctx)
    if ctx.worker_lock is None:
        print("another FrameFlow worker (desktop app or CLI) is running", file=sys.stderr)
        return False
    return True


def _shutdown(ctx: AppContext) -> None:
    try:
        for hook in app_module.SHUTDOWN_HOOKS:
            hook(ctx)
    finally:
        ctx.db.close()


def _parser(command: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"frameflow {command}")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--app-data", type=Path)
    return parser


def run_command(
    argv: Sequence[str],
    *,
    stdout: TextIO = sys.stdout,
    worker_factory: Callable[[AppContext], JobWorker] | None = None,
) -> int:
    parser = _parser("run")
    parser.add_argument("--preset", required=True)
    parser.add_argument("--render-ready", action="store_true")
    parser.add_argument("--timeout-s", type=float)
    parser.add_argument("inputs", nargs="+")
    args = parser.parse_args(list(argv))
    ctx = build_cli_context(args.app_data or _app_data())
    worker = None
    source_ids: set[str] = set()
    try:
        if not _startup(ctx):
            return 3
        project = _project(ctx, args.project)
        presets = list_presets(ctx.db.connection())
        preset = next((p for p in presets if p.name == args.preset), None)
        if preset is None:
            print("Unknown preset. Available: " + ", ".join(p.name for p in presets), file=stdout)
            return 2
        inputs = [
            SourceInput(
                kind="url" if value.startswith(("http://", "https://")) else "file", value=value
            )
            for value in args.inputs
        ]
        intake = create_batch_from_inputs(
            ctx.db,
            project=project,
            inputs=inputs,
            preset_id=preset.id,
            app_data_dir=ctx.settings.app_data_dir,
            disabled_platforms=ctx.settings.disabled_platforms,
        )
        for item in intake.items:
            if item.outcome != "created":
                print(
                    f"{args.inputs[item.index]}\t{item.outcome}\t{item.message or ''}", file=stdout
                )
        with ctx.db.transaction() as tx:
            start_batch(tx, batch_id=intake.batch.id, project_id=project.id)
        worker = (worker_factory or default_worker_factory)(ctx)
        ctx.worker = worker
        sources = list_sources_by_batch(ctx.db.connection(), intake.batch.id)
        source_ids = {source.id for source in sources}

        def done() -> bool:
            return not any(
                j.state in (JobState.queued, JobState.running)
                for source in sources
                for j in list_jobs(ctx.db.connection(), source_video_id=source.id)
            )

        worker.run_until_idle(until=done, timeout_s=args.timeout_s)
        failed = False
        for old in sources:
            source = get_source_video(ctx.db.connection(), old.id)
            assert source is not None
            review = compute_source_review(ctx.db.connection(), source)
            print(f"{source.source_ref}\t{review.state}\t{','.join(review.reasons)}", file=stdout)
            failed |= review.state == "failed"
        if args.render_ready:
            renderer = {
                "renderer_version": RENDERER_VERSION,
                "ffmpeg_version": ffmpeg_version(resolve_ffmpeg_tools(ctx.settings)),
            }
            results = render_ready_sources(
                ctx.db, project=project, batch_id=intake.batch.id, renderer=renderer
            )
            worker.run_until_idle(until=done, timeout_s=args.timeout_s)
            for result in results:
                source = get_source_video(ctx.db.connection(), result.source_id)
                job = get_job(ctx.db.connection(), result.job_id) if result.job_id else None
                artifact = (
                    get_artifact(ctx.db.connection(), job.output_artifact_id)
                    if job and job.output_artifact_id
                    else None
                )
                if job and job.state == "completed" and artifact:
                    print(
                        f"{source.source_ref if source else result.source_id}\trendered\t{Path(project.root_path) / artifact.path}",
                        file=stdout,
                    )
                else:
                    failed = True
                    print(
                        f"{result.source_id}\trender_failed\t{result.error_code or (job.error_code if job else '')}",
                        file=stdout,
                    )
        return 1 if failed else 0
    except KeyboardInterrupt:
        # A synchronous worker clears its published token while unwinding the
        # interrupted handler. Its durable running attempt still needs closing.
        interrupted = [
            j.id
            for j in list_jobs(ctx.db.connection(), state=JobState.running)
            if j.source_video_id in source_ids
        ]
        jid = (
            worker.current_job_id
            if worker and worker.current_job_id
            else next(iter(interrupted), None)
        )
        if worker and jid:
            with ctx.db.transaction() as tx:
                cancel_job(tx, jid)
                tx.after_commit(lambda: worker.request_cancel(jid))
        print("cancelled", file=stdout)
        return 130
    except ProjectRootInvalid as exc:
        print(exc.message, file=stdout)
        return 2
    except (FrameFlowError, TimeoutError) as exc:
        print(str(exc), file=stdout)
        return 1
    finally:
        _shutdown(ctx)


def cleanup_command(argv: Sequence[str], *, stdout: TextIO = sys.stdout) -> int:
    args = _parser("cleanup").parse_args(list(argv))
    ctx = build_cli_context(args.app_data or _app_data())
    try:
        if not _startup(ctx):
            return 3
        project = _project(ctx, args.project)
        with ctx.db.transaction() as tx:
            enqueue_cleanup_if_due(tx, project.id)
        worker = default_worker_factory(ctx)
        ctx.worker = worker
        worker.run_until_idle()
        jobs = [
            j
            for j in list_jobs(ctx.db.connection())
            if j.project_id == project.id and j.kind == "cleanup"
        ]
        return 1 if any(j.state == "failed" for j in jobs) else 0
    except (FrameFlowError, OSError) as exc:
        print(str(exc), file=stdout)
        return 2
    finally:
        _shutdown(ctx)
