"""render / preview_render job handlers and their STARTUP_HOOKS installer (R5)."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.snapshots import get_render_snapshot, insert_render_snapshot
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobKind
from frameflow.errors import (
    DependenciesStale,
    ErrorCode,
    FfmpegUnavailable,
    FrameFlowError,
    NotFound,
)
from frameflow.jobs.cleanup import cleanup_handler
from frameflow.jobs.handlers import HandlerOutcome, JobContext, JobHandler, register_handler
from frameflow.logging.redaction import redact
from frameflow.media.render.encoder import EncoderChoice, ffmpeg_version, select_encoder
from frameflow.media.render.execute import RenderRuntime, render_config_hash, run_render
from frameflow.media.tools import FfmpegTools, resolve_ffmpeg_tools
from frameflow.services.render import (
    build_snapshot_body,
    get_render_job_input,
    prepare_render_inputs,
)

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)

__all__ = [
    "install_render_handlers",
    "make_preview_render_handler",
    "make_render_handler",
    "render_config_hash",
    "resolve_render_runtime",
]


def _renderer(runtime: RenderRuntime) -> dict[str, str]:
    from frameflow.media.render import RENDERER_VERSION

    if runtime.ffmpeg_version is None:
        raise FfmpegUnavailable()
    return {"renderer_version": RENDERER_VERSION, "ffmpeg_version": runtime.ffmpeg_version}


def make_render_handler(runtime: RenderRuntime) -> JobHandler:
    def handle(ctx: JobContext) -> HandlerOutcome:
        conn = ctx.db.connection()
        inp = get_render_job_input(conn, ctx.job.id)
        if inp is None or inp.snapshot_id is None:
            raise NotFound("The render job has no snapshot")
        snapshot = get_render_snapshot(conn, inp.snapshot_id)
        if snapshot is None:
            raise NotFound("Render snapshot not found")
        result = run_render(ctx, runtime, snapshot, purpose="final")
        return HandlerOutcome("completed", output_artifact_id=result.video.id)

    return handle


def make_preview_render_handler(runtime: RenderRuntime) -> JobHandler:
    def handle(ctx: JobContext) -> HandlerOutcome:
        from frameflow.media.render.execute import _fence

        conn = ctx.db.connection()
        inp = get_render_job_input(conn, ctx.job.id)
        if inp is None:
            raise NotFound("The preview job has no input")
        snapshot_id = inp.snapshot_id
        if snapshot_id is None:
            # A chain preview (R3): freeze the current editor state when the job runs.
            renderer = _renderer(runtime)
            project = get_project(conn, ctx.job.project_id or "")
            if project is None or ctx.job.source_video_id is None:
                raise NotFound("Project or source not found")
            prepared = prepare_render_inputs(ctx.db, project)
            try:
                with ctx.db.transaction() as tx:
                    _fence(ctx, tx.conn)
                    source = get_source_video(tx.conn, ctx.job.source_video_id)
                    if source is None:
                        raise NotFound("Source not found")
                    body = build_snapshot_body(
                        tx.conn,
                        project=project,
                        source_id=source.id,
                        expected_editor_revision=source.editor_revision,
                        voice_artifact_ids=None,
                        prepared=prepared,
                        renderer=renderer,
                    )
                    snap = insert_render_snapshot(
                        tx, project_id=project.id, source_video_id=source.id, body=body
                    )
                    set_job_input(tx, ctx.job.id, {"snapshot_id": snap.id, "purpose": "preview"})
            except DependenciesStale as exc:
                raw = (exc.details or {}).get("affected_ids", [])
                affected = raw if isinstance(raw, list) else []
                return HandlerOutcome(
                    "waiting_review",
                    error_code=ErrorCode.DEPENDENCIES_STALE,
                    error_detail="Preview blocked by: " + ", ".join(str(a) for a in affected),
                )
            snapshot_id = snap.id
        snapshot = get_render_snapshot(ctx.db.connection(), snapshot_id)
        if snapshot is None:
            raise NotFound("Render snapshot not found")
        result = run_render(ctx, runtime, snapshot, purpose="preview")
        return HandlerOutcome("completed", output_artifact_id=result.video.id)

    return handle


_encoder_cache: dict[tuple[str, int, int], EncoderChoice] = {}
_encoder_lock = threading.Lock()


def _select_encoder_cached(tools: FfmpegTools, ctx: AppContext) -> EncoderChoice:
    """Encoder probe once per FFmpeg binary per process (it runs real encodes)."""
    import os

    from frameflow.media.render.encoder import ENCODER_ENV

    ffmpeg, _ = tools.require()
    st = ffmpeg.stat()
    key = (f"{ffmpeg}|{os.environ.get(ENCODER_ENV, '')}", st.st_mtime_ns, st.st_size)
    with _encoder_lock:
        cached = _encoder_cache.get(key)
    if cached is not None:
        return cached
    choice = select_encoder(tools, ctx.settings.app_data_dir / "tmp" / "encoder-probe")
    with _encoder_lock:
        _encoder_cache[key] = choice
    return choice


def resolve_render_runtime(ctx: AppContext) -> RenderRuntime:
    """FFmpeg tools, version and a probed encoder; failures leave fields None (logged)."""
    tools = resolve_ffmpeg_tools(ctx.settings)
    version: str | None = None
    encoder: EncoderChoice | None = None
    try:
        version = ffmpeg_version(tools)
    except FrameFlowError as exc:
        log.warning("Render runtime: FFmpeg unavailable: %s", redact(exc.message))
    if version is not None:
        try:
            encoder = _select_encoder_cached(tools, ctx)
        except (FrameFlowError, OSError) as exc:
            log.warning("Render runtime: no working encoder: %s", redact(str(exc)))
    return RenderRuntime(tools=tools, encoder=encoder, ffmpeg_version=version)


def install_render_handlers(ctx: AppContext) -> None:
    """STARTUP_HOOKS entry (R5): register render, preview_render and cleanup handlers."""
    runtime = resolve_render_runtime(ctx)
    register_handler(JobKind.render, make_render_handler(runtime))
    register_handler(JobKind.preview_render, make_preview_render_handler(runtime))
    register_handler(JobKind.cleanup, cleanup_handler)
    ctx.probes.set_selected_encoder_probe(
        lambda: runtime.encoder.name if runtime.encoder is not None else None
    )
