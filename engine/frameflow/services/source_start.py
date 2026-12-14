"""Per-source Start (plan B §4.4): run the rest of the pipeline for one set-up video."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.sources import get_source_video_for_project, list_sources_by_batch
from frameflow.domain.enums import ArtifactStatus, AutoRunUntil, ExtractionMode, JobKind
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_json
from frameflow.domain.source import SourceVideo
from frameflow.errors import DependenciesStale, FrameFlowError, NotFound, RevisionConflict
from frameflow.jobs.chains import build_chain, chain_kinds_for_source
from frameflow.media.extraction.service import (
    ASR_MODES,
    prepare_extract_input,
    require_downloaded,
)
from frameflow.services.source_view import build_source_summary, live_jobs

if TYPE_CHECKING:
    import sqlite3

    from frameflow.media.models.registry import ModelRegistry

StartUntil = Literal["voiced", "preview_rendered"]


@dataclass(frozen=True)
class SourceStartResult:
    started: bool
    job_ids: list[str]


@dataclass(frozen=True)
class ReadyStartResult:
    source_id: str
    started: bool
    job_ids: list[str]
    error_code: str | None = None


def _check(
    source: SourceVideo,
    config: ExtractionConfig | None,
    *,
    expected_editor_revision: int,
    expected_extraction_config_revision: int | None,
) -> None:
    config_revision = config.revision if config else None
    if (
        source.editor_revision != expected_editor_revision
        or config_revision != expected_extraction_config_revision
    ):
        raise RevisionConflict(
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
            current_extraction_config_revision=config_revision,
        )
    require_downloaded(source)
    errors: dict[str, list[str]] = {}
    if source.localization_settings is None:
        errors["localization_settings"] = ["Save the video setup before starting"]
    if config is None:
        errors["extraction_config"] = ["Save the video setup before starting"]
    elif config.mode in (ExtractionMode.ocr, ExtractionMode.hybrid) and config.region is None:
        errors["extraction_region"] = ["Draw the subtitle box before starting"]
    if errors:
        raise DependenciesStale("Source setup is incomplete", field_errors=errors)


def _active_job_ids(conn: sqlite3.Connection, source_id: str) -> list[str]:
    return [j.id for j in live_jobs(list_jobs(conn, source_video_id=source_id))]


def _separation_ready(conn: sqlite3.Connection, source: SourceVideo) -> bool:
    ids = source.separation_artifact_ids
    if ids is None:
        return False
    wanted = [
        ids.background_artifact_id,
        *([ids.vocals_artifact_id] if ids.vocals_artifact_id else []),
    ]
    for artifact_id in wanted:
        artifact = get_artifact(conn, artifact_id)
        if artifact is None or artifact.status != ArtifactStatus.ready:
            return False
    return True


def start_source(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    expected_extraction_config_revision: int | None,
    until: StartUntil,
    registry: ModelRegistry,
    after_commit: Callable[[], None] | None = None,
) -> SourceStartResult:
    """Create extract → translate → voice (→ preview) for one source, at most once at a time.

    The extract input is frozen now from the checked config revision, so later setup edits never
    change a started extraction. Exception: when the chain separates the music first and the mode
    transcribes speech, the extract step stays deferred so it can pin the vocals separation makes;
    it is still bound to the checked config revision and fails (DEPENDENCIES_STALE) if it changed.
    """
    conn = db.connection()
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    # Repeated clicks are idempotent: an active chain is returned before any check or model pin.
    active = _active_job_ids(conn, source.id)
    if active:
        return SourceStartResult(False, active)
    config = get_extraction_config(conn, source.id)
    _check(
        source,
        config,
        expected_editor_revision=expected_editor_revision,
        expected_extraction_config_revision=expected_extraction_config_revision,
    )
    assert config is not None
    spec = get_render_spec(conn, source.id)
    kinds = chain_kinds_for_source(
        source,
        until=AutoRunUntil(until),
        render_spec=spec.value if spec else None,
        separation_ready=_separation_ready(conn, source),
    )
    defer_extract = JobKind.separate in kinds and config.mode in ASR_MODES
    prepared = None if defer_extract else prepare_extract_input(conn, source, config, registry)
    with db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source.id, project_id)
        if current is None:
            raise NotFound("Source not found")
        active = _active_job_ids(tx.conn, current.id)
        if active:
            return SourceStartResult(False, active)
        _check(
            current,
            get_extraction_config(tx.conn, current.id),
            expected_editor_revision=expected_editor_revision,
            expected_extraction_config_revision=expected_extraction_config_revision,
        )
        jobs = build_chain(
            tx,
            current,
            kinds,
            None,
            prepared_extract=prepared,
            # A deferred extract (separation first) may only freeze the revision checked here.
            deferred_config_revision=config.revision if defer_extract else None,
        )
        if get_job_input(tx.conn, jobs[0].id) is None:
            # Diagnostics only. A head that owns a typed input (a frozen extract or a
            # separation) is never touched: those inputs forbid extra keys.
            chain_key = sha256_json(
                {
                    "chain": "source-start",
                    "source_id": current.id,
                    "extraction_config_revision": config.revision,
                    "editor_revision": current.editor_revision,
                    "until": until,
                }
            )
            set_job_input(tx, jobs[0].id, {"source_start_chain_key": chain_key})
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)  # the batch view shows the new chain
        if after_commit is not None:
            tx.after_commit(after_commit)
        return SourceStartResult(True, [j.id for j in jobs])


def start_ready_sources(
    db: Database,
    *,
    project_id: str,
    batch_id: str,
    until: StartUntil,
    registry: ModelRegistry,
    after_commit: Callable[[], None] | None = None,
) -> list[ReadyStartResult]:
    """Start every source of the batch whose setup status is ``ready_to_start``."""
    conn = db.connection()
    results: list[ReadyStartResult] = []
    for source in list_sources_by_batch(conn, batch_id):
        if source.project_id != project_id:
            continue
        if build_source_summary(conn, source).setup_status != "ready_to_start":
            continue
        config = get_extraction_config(conn, source.id)
        try:
            result = start_source(
                db,
                project_id=project_id,
                source_id=source.id,
                expected_editor_revision=source.editor_revision,
                expected_extraction_config_revision=config.revision if config else None,
                until=until,
                registry=registry,
                after_commit=after_commit,
            )
        except FrameFlowError as exc:
            results.append(ReadyStartResult(source.id, False, [], str(exc.code)))
        else:
            results.append(ReadyStartResult(source.id, result.started, result.job_ids))
    return results
