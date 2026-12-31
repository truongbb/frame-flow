"""Per-source Start: hand a downloaded video to the AI (the only workflow).

A Start never builds the extract/translate/voice pipeline itself: the AI run does that, using
whatever the user already set up. A source that is not downloaded (or has no proxy) first gets
its download/proxy chain, whose last job carries a hand-off marker that queues the AI run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project, list_sources_by_batch
from frameflow.db.repositories.workflow import set_workflow_blocked
from frameflow.domain.enums import JobKind
from frameflow.domain.job import Job
from frameflow.domain.source import SourceVideo
from frameflow.errors import DependenciesStale, FrameFlowError, NotFound, RevisionConflict
from frameflow.jobs.chains import build_chain
from frameflow.media.extraction.service import require_downloaded
from frameflow.services.source_view import SourceSummary, build_source_summary, live_jobs
from frameflow.services.workflow_start import (
    active_run_id,
    has_ai_run,
    mark_handoff,
    start_run_now,
)

if TYPE_CHECKING:
    import sqlite3


# Where a restart begins. "preview" never queues an AI run (see start_preview); "translate" is
# today's full run; "voice" is a run that treats the translation as approved.
AiStartFrom = Literal["download", "translate", "voice"]


@dataclass(frozen=True)
class SourceStartResult:
    started: bool
    job_ids: list[str]
    ai_run_id: str | None = None


@dataclass(frozen=True)
class ReadyStartResult:
    source_id: str
    started: bool
    job_ids: list[str]
    error_code: str | None = None
    ai_run_id: str | None = None


def _active_job_ids(conn: sqlite3.Connection, source_id: str) -> list[str]:
    return [j.id for j in live_jobs(list_jobs(conn, source_video_id=source_id))]


def _handoff(tx: Transaction, source_id: str, jobs: list[Job]) -> None:
    mark_handoff(tx, jobs[-1].id)
    set_workflow_blocked(tx, source_id, None)  # a new attempt; the hand-off re-checks the config


def start_source(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    after_commit: Callable[[], None] | None = None,
    start_from: AiStartFrom | None = None,
) -> SourceStartResult:
    """Start one source: download/proxy only if still missing, then the AI run.

    A source that is already downloaded with a proxy gets its run at once. Repeated clicks
    are idempotent: running jobs or an active AI run are returned instead of starting again.
    """
    conn = db.connection()
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    active = _active_job_ids(conn, source.id)
    if active:
        return SourceStartResult(False, active)
    run_id = active_run_id(conn, source.id)
    if run_id is not None:
        return SourceStartResult(False, [], ai_run_id=run_id)
    if start_from == "download":
        return _start_download(
            db,
            project_id=project_id,
            source_id=source.id,
            expected_editor_revision=expected_editor_revision,
            after_commit=after_commit,
        )
    return _start_ai(
        db,
        project_id=project_id,
        source_id=source.id,
        expected_editor_revision=expected_editor_revision,
        after_commit=after_commit,
        voice_only=start_from == "voice",
    )


def start_preview(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    enqueue: Callable[[], str],
) -> SourceStartResult:
    """Re-render the preview from the current voice, without an AI run.

    Same idempotency as start_source: running jobs or an active run are returned instead.
    ``enqueue`` creates the preview render job (it raises DependenciesStale when the voice or
    translation is stale) and returns its id.
    """
    conn = db.connection()
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    active = _active_job_ids(conn, source.id)
    if active:
        return SourceStartResult(False, active)
    run_id = active_run_id(conn, source.id)
    if run_id is not None:
        return SourceStartResult(False, [], ai_run_id=run_id)
    return SourceStartResult(True, [enqueue()])


def _start_download(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    after_commit: Callable[[], None] | None,
) -> SourceStartResult:
    with db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source_id, project_id)
        if current is None:
            raise NotFound("Source not found")
        active = _active_job_ids(tx.conn, current.id)
        if active:
            return SourceStartResult(False, active)
        if current.editor_revision != expected_editor_revision:
            raise RevisionConflict(current_revision=current.editor_revision)
        if current.source_status == "downloaded":
            return SourceStartResult(False, [])
        jobs = build_chain(tx, current, [JobKind.download, JobKind.proxy], None)
        _handoff(tx, current.id, jobs)
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)
        if after_commit is not None:
            tx.after_commit(after_commit)
        return SourceStartResult(True, [j.id for j in jobs])


def _start_ai(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    after_commit: Callable[[], None] | None,
    voice_only: bool = False,
) -> SourceStartResult:
    """The AI needs only a downloaded source: no extraction config, region or voice.

    ``voice_only`` restarts at the voice step: the subtitles must already be translated.
    """
    with db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source_id, project_id)
        if current is None:
            raise NotFound("Source not found")
        active = _active_job_ids(tx.conn, current.id)
        if active:
            return SourceStartResult(False, active)
        if current.editor_revision != expected_editor_revision:
            raise RevisionConflict(
                current_revision=current.editor_revision,
                current_active_extraction_id=current.active_extraction_id,
            )
        require_downloaded(current)
        if voice_only:
            _require_translation(tx.conn, current)
        if current.proxy_path is None:
            jobs = build_chain(tx, current, [JobKind.proxy], None)
            _handoff(tx, current.id, jobs)
            if current.batch_id:
                bump_batch_revision(tx, current.batch_id)
            if after_commit is not None:
                tx.after_commit(after_commit)
            return SourceStartResult(True, [j.id for j in jobs])
        # Nothing left for code to do: queue the run now (AIConfigMissing rolls back).
        run_id = start_run_now(tx, current, start_from="voice" if voice_only else None)
        if run_id is None:
            return SourceStartResult(False, [], ai_run_id=active_run_id(tx.conn, current.id))
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)
        return SourceStartResult(True, [], ai_run_id=run_id)


def _require_translation(conn: sqlite3.Connection, source: SourceVideo) -> None:
    """A voice restart needs every active subtitle already translated (and a proxy to render).

    It also needs the subtitles to still describe the subtitle box: when the user moved the box
    after extraction, the subtitles must be read again, which only a run from Translate does.
    """
    from frameflow.ai import setup_tools
    from frameflow.db.repositories.render_specs import get_render_spec

    spec = get_render_spec(conn, source.id)
    if setup_tools.subtitle_region_changed(conn, source, spec.value if spec else None):
        raise DependenciesStale(
            "Vùng phụ đề đã đổi, cần chạy lại từ bước Dịch (subtitle box changed: "
            "run again from the Translate step)."
        )
    segments = (
        list_active_segments(conn, source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    if not segments or any(not (s.translated_text or "").strip() for s in segments):
        raise DependenciesStale(
            "The subtitles are not fully translated yet. Run the translation step first."
        )
    if source.proxy_path is None:
        raise DependenciesStale("The editing proxy is missing. Run the full workflow instead.")


def _ready_to_start(conn: sqlite3.Connection, summary: SourceSummary) -> bool:
    """Downloaded with nothing running or waiting and no AI run yet."""
    return summary.setup_status == "ready_to_start" and not has_ai_run(conn, summary.source.id)


def start_ready_sources(
    db: Database,
    *,
    project_id: str,
    batch_id: str,
    after_commit: Callable[[], None] | None = None,
) -> list[ReadyStartResult]:
    """Start every ready source of the batch."""
    conn = db.connection()
    results: list[ReadyStartResult] = []
    for source in list_sources_by_batch(conn, batch_id):
        if source.project_id != project_id:
            continue
        if not _ready_to_start(conn, build_source_summary(conn, source)):
            continue
        try:
            result = start_source(
                db,
                project_id=project_id,
                source_id=source.id,
                expected_editor_revision=source.editor_revision,
                after_commit=after_commit,
            )
        except FrameFlowError as exc:
            results.append(ReadyStartResult(source.id, False, [], str(exc.code)))
        else:
            results.append(
                ReadyStartResult(
                    source.id, result.started, result.job_ids, ai_run_id=result.ai_run_id
                )
            )
    return results
