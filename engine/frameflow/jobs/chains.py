"""Preset auto-run chains, batch start and bulk render of ready sources (M5 Task 7).

A chain is a linked list of jobs (``next_job_id``) built last-to-first in ``created`` state;
only its head is enqueued. M1's ``transition_job`` enqueues the next job on ``completed``;
``waiting_review``/``failed`` stop the chain and a later successful retry resumes it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.batches import get_batch_for_project, update_batch
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.sources import get_source_video, list_sources_by_batch
from frameflow.domain.batch import Batch
from frameflow.domain.enums import (
    AutoRunUntil,
    BatchStatus,
    JobKind,
    JobState,
    MusicMode,
    SeparationPolicy,
    SourceStatus,
)
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.preset import Preset
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.source import SourceVideo
from frameflow.errors import (
    DependenciesStale,
    ErrorCode,
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
)
from frameflow.jobs.batch_status import refresh_batch_status
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.extraction.inputs import ExtractJobInput
from frameflow.media.extraction.service import create_chain_extract_job, enqueue_extraction
from frameflow.media.localization.jobs import create_translate_job, create_tts_job
from frameflow.media.separation.service import create_separate_job
from frameflow.media.sources.services import source_job_input_hash
from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
from frameflow.services.source_view import compute_source_review

CHAIN_ORDER: tuple[JobKind, ...] = (
    JobKind.download,
    JobKind.proxy,
    JobKind.separate,
    JobKind.extract,
    JobKind.translate,
    JobKind.tts,
    JobKind.preview_render,
)

_UNTIL: Mapping[AutoRunUntil | Literal["translated"], JobKind] = {
    AutoRunUntil.extracted: JobKind.extract,
    "translated": JobKind.translate,
    AutoRunUntil.voiced: JobKind.tts,
    AutoRunUntil.preview_rendered: JobKind.preview_render,
}
_ACTIVE = (JobState.queued, JobState.running, JobState.waiting_review)


def chain_kinds(applied_preset: Preset | None, *, source_status: SourceStatus) -> list[JobKind]:
    downloaded = source_status == SourceStatus.downloaded
    until = AutoRunUntil(applied_preset.auto_run_until) if applied_preset else AutoRunUntil.none
    if until == AutoRunUntil.none:
        # Decision: an already-downloaded source still gets its proxy step, so the source
        # always has one job and its review state leaves "pending".
        return [JobKind.proxy] if downloaded else [JobKind.download]
    assert applied_preset is not None
    if (
        applied_preset.extraction_defaults.mode in ("ocr", "hybrid")
        and applied_preset.extraction_defaults.region is None
    ):
        return [JobKind.proxy] if downloaded else [JobKind.download, JobKind.proxy]
    last = CHAIN_ORDER.index(_UNTIL[until])
    separate = applied_preset.separation in (
        SeparationPolicy.auto,
        SeparationPolicy.required,
    ) and (applied_preset.render_spec_defaults.audio.music_mode != MusicMode.original)
    kinds = [
        k
        for k in CHAIN_ORDER[: last + 1]
        if (k != JobKind.separate or separate) and (k != JobKind.download or not downloaded)
    ]
    return kinds


def chain_preview_input_hash(batch_id: str | None, source_id: str) -> str:
    return sha256_json(
        {"chain": 1, "batch_id": batch_id, "source_id": source_id, "kind": "preview_render"}
    )


def build_chain(
    tx: Transaction,
    source: SourceVideo,
    kinds: Sequence[JobKind],
    preset: Preset | None,
    *,
    prepared_extract: ExtractJobInput | None = None,
    deferred_config_revision: int | None = None,
) -> list[Job]:
    """Create the jobs last-to-first (state created) and enqueue only the head."""
    jobs: list[Job] = []
    next_id: str | None = None
    for kind in reversed(list(kinds)):
        if kind in (JobKind.download, JobKind.proxy):
            job = create_job(
                tx,
                kind=kind,
                project_id=source.project_id,
                source_video_id=source.id,
                input_snapshot_hash=source_job_input_hash(kind, source),
                next_job_id=next_id,
            )
        elif kind == JobKind.separate:
            job = create_separate_job(
                tx,
                source_video_id=source.id,
                policy=SeparationPolicy(preset.separation) if preset else SeparationPolicy.required,
                next_job_id=next_id,
            )
        elif kind == JobKind.extract:
            if prepared_extract is None:
                job = create_chain_extract_job(
                    tx,
                    source_video_id=source.id,
                    next_job_id=next_id,
                    expected_config_revision=deferred_config_revision,
                )
            else:
                job, _ = enqueue_extraction(
                    tx,
                    source_video_id=source.id,
                    expected_config_revision=prepared_extract.config_revision,
                    source_hash=prepared_extract.source_hash,
                    prepared_input=prepared_extract,
                    next_job_id=next_id,
                    enqueue=False,
                )
        elif kind == JobKind.translate:
            job = create_translate_job(tx, source=source, segment_refs=None, next_job_id=next_id)
        elif kind == JobKind.tts:
            job = create_tts_job(tx, source=source, segment_refs=None, next_job_id=next_id)
        elif kind == JobKind.preview_render:
            job = create_job(
                tx,
                kind=JobKind.preview_render,
                project_id=source.project_id,
                source_video_id=source.id,
                input_snapshot_hash=chain_preview_input_hash(source.batch_id, source.id),
                next_job_id=next_id,
            )
            set_job_input(tx, job.id, {"snapshot_id": None, "purpose": "preview"})
        else:  # pragma: no cover - CHAIN_ORDER is closed
            raise ValueError(f"{kind} is not a chain step")
        jobs.append(job)
        next_id = job.id
    jobs.reverse()
    if jobs:
        jobs[0] = enqueue_job(tx, jobs[0].id)
    return jobs


def chain_kinds_for_source(
    source: SourceVideo,
    *,
    until: AutoRunUntil | Literal["translated"],
    render_spec: RenderSpecValue | None = None,
    separation_ready: bool = False,
) -> list[JobKind]:
    """Per-source Start: the source's own state decides the steps; no preset is required.

    Download is never part of it (Start needs a downloaded source); proxy runs only when the
    source has none; separation runs when the chosen music mode needs it and none is ready.
    """
    separate = (
        render_spec is not None
        and render_spec.audio.music_mode != MusicMode.original
        and not separation_ready
    )
    last = CHAIN_ORDER.index(_UNTIL[until])
    return [
        k
        for k in CHAIN_ORDER[: last + 1]
        if k != JobKind.download
        and (k != JobKind.proxy or source.proxy_path is None)
        and (k != JobKind.separate or separate)
    ]


@dataclass(frozen=True)
class StartedSource:
    source_id: str
    job_ids: list[str]


@dataclass(frozen=True)
class SkippedSource:
    source_id: str
    reason: Literal["failed_import", "already_running"]


@dataclass(frozen=True)
class BatchStartResult:
    batch: Batch
    started: list[StartedSource] = field(default_factory=list)
    skipped: list[SkippedSource] = field(default_factory=list)


def start_batch(
    tx: Transaction, *, batch_id: str, project_id: str, download_only: bool = False
) -> BatchStartResult:
    batch = get_batch_for_project(tx.conn, batch_id, project_id)
    if batch is None:
        raise NotFound("Batch not found")
    if batch.status != BatchStatus.created:
        raise InvalidStateTransition("The batch has already been started")
    started: list[StartedSource] = []
    skipped: list[SkippedSource] = []
    for source in list_sources_by_batch(tx.conn, batch.id):
        if source.source_status == SourceStatus.failed:
            skipped.append(SkippedSource(source.id, "failed_import"))
            continue
        if any(j.state in _ACTIVE for j in list_jobs(tx.conn, source_video_id=source.id)):
            skipped.append(SkippedSource(source.id, "already_running"))
            continue
        kinds = chain_kinds(batch.applied_preset, source_status=SourceStatus(source.source_status))
        if download_only:
            kinds = (
                [JobKind.proxy]
                if source.source_status == SourceStatus.downloaded
                else [JobKind.download, JobKind.proxy]
            )
        jobs = build_chain(tx, source, kinds, batch.applied_preset)
        started.append(StartedSource(source.id, [j.id for j in jobs]))
    update_batch(tx, batch.id, status=BatchStatus.running, started_at=tx.now_iso)
    batch = refresh_batch_status(tx, batch.id)
    return BatchStartResult(batch, started, skipped)


@dataclass(frozen=True)
class RenderReadyItem:
    source_id: str
    snapshot_id: str | None
    job_id: str | None
    error_code: str | None
    affected_ids: list[str]


def render_ready_sources(
    db: Database,
    *,
    project: Project,
    batch_id: str,
    renderer: Mapping[str, str],
    source_ids: Sequence[str] | None = None,
    after_commit: Callable[[], None] | None = None,
) -> list[RenderReadyItem]:
    """One final render per ready source; a dependency failure never aborts the others."""
    conn = db.connection()
    batch = get_batch_for_project(conn, batch_id, project.id)
    if batch is None:
        raise NotFound("Batch not found")
    members = {s.id: s for s in list_sources_by_batch(conn, batch.id)}
    wanted = list(dict.fromkeys(source_ids)) if source_ids is not None else list(members)
    items: list[RenderReadyItem] = []
    ready: list[str] = []
    for sid in wanted:
        source = members.get(sid)
        if source is None:
            items.append(RenderReadyItem(sid, None, None, ErrorCode.NOT_FOUND, [sid]))
        elif compute_source_review(conn, source).state != "ready":
            items.append(RenderReadyItem(sid, None, None, ErrorCode.DEPENDENCIES_STALE, [sid]))
        else:
            ready.append(sid)
    if not ready:
        return items
    prepared = prepare_render_inputs(db, project)
    for sid in ready:
        try:
            with db.transaction() as tx:
                current = get_source_video(tx.conn, sid)
                if current is None:
                    raise NotFound("Source not found")
                snapshot, job = create_render_snapshot_and_job(
                    tx,
                    project=project,
                    source_id=sid,
                    expected_editor_revision=current.editor_revision,
                    voice_artifact_ids=None,
                    purpose="final",
                    prepared=prepared,
                    renderer=renderer,
                )
                refresh_batch_status(tx, batch.id)
                if after_commit is not None:
                    tx.after_commit(after_commit)
            items.append(RenderReadyItem(sid, snapshot.id, job.id, None, []))
        except DependenciesStale as exc:
            raw = (exc.details or {}).get("affected_ids", [])
            affected = [str(a) for a in raw] if isinstance(raw, list) else []
            items.append(RenderReadyItem(sid, None, None, ErrorCode.DEPENDENCIES_STALE, affected))
        except (RevisionConflict, NotFound) as exc:
            items.append(RenderReadyItem(sid, None, None, exc.code, []))
    order = {sid: i for i, sid in enumerate(wanted)}
    return sorted(items, key=lambda item: order.get(item.source_id, len(order)))
