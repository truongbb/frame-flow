"""Per-source Start (plan B §4.4): run the rest of the pipeline for one set-up video."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import (
    get_extraction,
    get_extraction_config,
    get_pending_extraction,
)
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.localization import (
    get_effective_provider_config,
    get_localization_run,
)
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project, list_sources_by_batch
from frameflow.db.repositories.workflow import (
    effective_mode,
    get_source_workflow_state,
    set_workflow_blocked,
)
from frameflow.domain.enums import ArtifactStatus, AutoRunUntil, ExtractionMode, JobKind, JobState
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.localization import ProviderRole
from frameflow.domain.source import SourceVideo
from frameflow.domain.voice_engine import is_clone_adapter
from frameflow.domain.workflow import WorkflowMode
from frameflow.errors import (
    DependenciesStale,
    FrameFlowError,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.jobs.chains import build_chain, chain_kinds_for_source
from frameflow.jobs.service import cancel_job
from frameflow.media.extraction.service import (
    ASR_MODES,
    prepare_extract_input,
    require_downloaded,
)
from frameflow.media.localization.voice_engine import effective_localization_settings
from frameflow.services.source_view import SourceSummary, build_source_summary, live_jobs
from frameflow.services.workflow_start import (
    BLOCKED_AI_CONFIG,
    active_run_id,
    has_ai_run,
    mark_handoff,
    start_run_now,
)

if TYPE_CHECKING:
    import sqlite3

    from frameflow.media.models.registry import ModelRegistry

StartUntil = Literal["translated", "voiced", "preview_rendered"]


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


def _superseded_localization(job: Job) -> bool:
    return (
        job.kind in (JobKind.translate, JobKind.tts, JobKind.preview_render)
        and job.state == JobState.waiting_review
        and job.error_code in ("DEPENDENCIES_STALE", "TTS_OVERFLOW")
    )


def _active_job_ids(
    conn: sqlite3.Connection, source_id: str, *, restart_translation: bool = False
) -> list[str]:
    jobs = list_jobs(conn, source_video_id=source_id)
    if restart_translation:
        jobs = [job for job in jobs if not _superseded_localization(job)]
    return [j.id for j in live_jobs(jobs)]


def _check_voice_setup(conn: sqlite3.Connection, source: SourceVideo) -> None:
    settings = effective_localization_settings(conn, source)
    if settings is None:
        return  # _check reports the missing setup.
    config = get_effective_provider_config(conn, settings.voice.provider, ProviderRole.tts)
    if config is not None and is_clone_adapter(config.adapter):
        voice = settings.voice
        artifact = (
            get_artifact(conn, voice.reference_artifact_id) if voice.reference_artifact_id else None
        )
        if (
            not voice.reference_text
            or not voice.reference_sha256
            or artifact is None
            or artifact.project_id != source.project_id
            or artifact.status != ArtifactStatus.ready
        ):
            raise DependenciesStale(
                "Local voice needs a saved reference clip. Choose a 3–15 second clip and its transcript in Video setup, then save before starting.",
                field_errors={
                    "localization_settings.voice.reference_artifact_id": [
                        "Save a reference voice before starting"
                    ]
                },
            )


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


def _start_chain(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    expected_extraction_config_revision: int | None,
    until: StartUntil,
    registry: ModelRegistry,
    after_commit: Callable[[], None] | None = None,
    start_from: Literal["download", "extract", "translate", "tts"] | None = None,
    handoff: WorkflowMode | None = None,
) -> SourceStartResult:
    """Create extract → translate → voice (→ preview) for one source, at most once at a time.

    The extract input is frozen now from the checked config revision, so later setup edits never
    change a started extraction. Exception: when the chain separates the music first and the mode
    transcribes speech, the extract step stays deferred so it can pin the vocals separation makes;
    it is still bound to the checked config revision and fails (DEPENDENCIES_STALE) if it changed.

    ``handoff`` (AI modes only; None for manual) marks the new chain's last job so its
    completion queues that mode's AI run.
    """
    conn = db.connection()
    source = get_source_video_for_project(conn, source_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    # Repeated clicks are idempotent: an active chain is returned before any check or model pin.
    restart_translation = start_from == "translate"
    active = _active_job_ids(conn, source.id, restart_translation=restart_translation)
    if active:
        return SourceStartResult(False, active)
    if start_from == "download":
        if source.editor_revision != expected_editor_revision:
            raise RevisionConflict(current_revision=source.editor_revision)
        if source.source_status == "downloaded":
            return SourceStartResult(False, [])
        with db.transaction() as tx:
            current = get_source_video_for_project(tx.conn, source.id, project_id)
            if current is None:
                raise NotFound("Source not found")
            active = _active_job_ids(tx.conn, current.id)
            if active:
                return SourceStartResult(False, active)
            if current.editor_revision != expected_editor_revision:
                raise RevisionConflict(current_revision=current.editor_revision)
            jobs = build_chain(tx, current, [JobKind.download, JobKind.proxy], None)
            if handoff is not None:
                _handoff(tx, current.id, jobs, handoff)
            if current.batch_id:
                bump_batch_revision(tx, current.batch_id)
            if after_commit:
                tx.after_commit(after_commit)
            return SourceStartResult(True, [j.id for j in jobs])
    config = get_extraction_config(conn, source.id)
    _check(
        source,
        config,
        expected_editor_revision=expected_editor_revision,
        expected_extraction_config_revision=expected_extraction_config_revision,
    )
    assert config is not None
    if until != "translated":
        _check_voice_setup(conn, source)
    spec = get_render_spec(conn, source.id)
    kinds = chain_kinds_for_source(
        source,
        until="translated" if until == "translated" else AutoRunUntil(until),
        render_spec=spec.value if spec else None,
        separation_ready=_separation_ready(conn, source),
    )
    if start_from in ("translate", "tts"):
        if start_from == "tts" and until == "translated":
            raise ValidationFailed("Voice generation must run until voice or preview is ready")
        if get_pending_extraction(conn, source.id) is not None:
            raise DependenciesStale(
                "Approve the new subtitles in Subtitle extraction before continuing"
            )
        extraction = (
            get_extraction(conn, source.active_extraction_id)
            if source.active_extraction_id
            else None
        )
        if extraction is None or extraction.status != "complete":
            raise DependenciesStale("Extract and review subtitles before continuing")
        kinds = kinds[kinds.index(JobKind(start_from)) :]
    defer_extract = JobKind.separate in kinds and config.mode in ASR_MODES
    prepared = (
        None
        if defer_extract or JobKind.extract not in kinds
        else prepare_extract_input(conn, source, config, registry)
    )
    with db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source.id, project_id)
        if current is None:
            raise NotFound("Source not found")
        active = _active_job_ids(tx.conn, current.id, restart_translation=restart_translation)
        if active:
            return SourceStartResult(False, active)
        _check(
            current,
            get_extraction_config(tx.conn, current.id),
            expected_editor_revision=expected_editor_revision,
            expected_extraction_config_revision=expected_extraction_config_revision,
        )
        if until != "translated":
            _check_voice_setup(tx.conn, current)
        if restart_translation:
            if get_pending_extraction(tx.conn, current.id) is not None:
                raise DependenciesStale(
                    "Approve the new subtitles in Subtitle extraction before continuing"
                )
            for job in list_jobs(tx.conn, source_video_id=current.id):
                if _superseded_localization(job):
                    cancel_job(tx, job.id)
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
        # Every Start is a new attempt (manual included): clear a stale "AI config missing";
        # an AI hand-off re-checks the config when the chain ends.
        set_workflow_blocked(tx, current.id, None)
        if handoff is not None:
            _handoff(tx, current.id, jobs, handoff)
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)  # the batch view shows the new chain
        if after_commit is not None:
            tx.after_commit(after_commit)
        return SourceStartResult(True, [j.id for j in jobs])


def _handoff(tx: Transaction, source_id: str, jobs: list[Job], mode: WorkflowMode) -> None:
    mark_handoff(tx, jobs[-1].id, mode)
    set_workflow_blocked(tx, source_id, None)  # a new attempt; the hand-off re-checks the config


def _mode_for(conn: sqlite3.Connection, source_id: str) -> WorkflowMode:
    try:
        return effective_mode(conn, source_id)
    except NotFound:
        return WorkflowMode.manual  # the manual path reports the missing source as before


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
    start_from: Literal["download", "extract", "translate", "tts"] | None = None,
) -> SourceStartResult:
    """Start one source by its effective workflow mode (spec §5.2).

    manual: today's chain, unchanged. ai_review: the chain up to translate, then an AI run.
    ai_auto: download/proxy only (what is not done yet), then an AI run; a source that is
    already downloaded with a proxy gets its run at once. Stage reruns are refused in AI modes.
    """
    mode = _mode_for(db.connection(), source_id)
    if mode == WorkflowMode.manual:
        return _start_chain(
            db,
            project_id=project_id,
            source_id=source_id,
            expected_editor_revision=expected_editor_revision,
            expected_extraction_config_revision=expected_extraction_config_revision,
            until=until,
            registry=registry,
            after_commit=after_commit,
            start_from=start_from,
        )
    if start_from in ("extract", "translate", "tts"):
        raise ValidationFailed("Ask the AI to continue instead")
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
        # Only ai_auto continues from the download on its own; ai_review needs setup first.
        return _start_chain(
            db,
            project_id=project_id,
            source_id=source_id,
            expected_editor_revision=expected_editor_revision,
            expected_extraction_config_revision=expected_extraction_config_revision,
            until=until,
            registry=registry,
            after_commit=after_commit,
            start_from="download",
            handoff=WorkflowMode.ai_auto if mode == WorkflowMode.ai_auto else None,
        )
    if mode == WorkflowMode.ai_review and (
        _translated_active_extraction(conn, source) or _blocked_after_translation(conn, source)
    ):
        # Spec §5.6: the AI continues on the active extraction; no new extract → translate.
        return _start_ai_review_run(
            db,
            project_id=project_id,
            source_id=source.id,
            expected_editor_revision=expected_editor_revision,
        )
    if mode == WorkflowMode.ai_review:
        # Voice is not checked: the chain stops at translate and the AI does TTS and preview.
        return _start_chain(
            db,
            project_id=project_id,
            source_id=source_id,
            expected_editor_revision=expected_editor_revision,
            expected_extraction_config_revision=expected_extraction_config_revision,
            until="translated",
            registry=registry,
            after_commit=after_commit,
            handoff=WorkflowMode.ai_review,
        )
    return _start_ai_auto(
        db,
        project_id=project_id,
        source_id=source.id,
        expected_editor_revision=expected_editor_revision,
        after_commit=after_commit,
    )


def _translated_active_extraction(conn: sqlite3.Connection, source: SourceVideo) -> bool:
    """The active extraction already has translated cues (spec §5.6)."""
    if source.active_extraction_id is None:
        return False
    return any(
        (segment.translated_text or "").strip()
        for segment in list_active_segments(conn, source.active_extraction_id)
    )


def _blocked_after_translation(conn: sqlite3.Connection, source: SourceVideo) -> bool:
    """ai_review hand-off was blocked by a missing AI config after translate had finished.

    Only a translate job that ran on the current active extraction counts: after a
    re-extraction the old translation no longer describes the active cues.
    """
    _, _, blocked = get_source_workflow_state(conn, source.id)
    if blocked != BLOCKED_AI_CONFIG or source.active_extraction_id is None:
        return False
    for job in list_jobs(conn, source_video_id=source.id):
        if job.kind != JobKind.translate or job.state != JobState.completed:
            continue
        frozen = get_localization_run(conn, job.id)
        if frozen is not None and frozen.get("active_extraction_id") == source.active_extraction_id:
            return True
    return False


def _start_ai_review_run(
    db: Database, *, project_id: str, source_id: str, expected_editor_revision: int
) -> SourceStartResult:
    """Queue the AI run directly (clearing any block) instead of rebuilding extract/translate."""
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
        run_id = start_run_now(tx, current, WorkflowMode.ai_review)  # AIConfigMissing rolls back
        if run_id is None:
            return SourceStartResult(False, [], ai_run_id=active_run_id(tx.conn, current.id))
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)
        return SourceStartResult(True, [], ai_run_id=run_id)


def _start_ai_auto(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    after_commit: Callable[[], None] | None,
) -> SourceStartResult:
    """ai_auto needs only a downloaded source: no extraction config, region or voice."""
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
        if current.proxy_path is None:
            jobs = build_chain(tx, current, [JobKind.proxy], None)
            _handoff(tx, current.id, jobs, WorkflowMode.ai_auto)
            if current.batch_id:
                bump_batch_revision(tx, current.batch_id)
            if after_commit is not None:
                tx.after_commit(after_commit)
            return SourceStartResult(True, [j.id for j in jobs])
        # Nothing left for code to do: queue the run now (AIConfigMissing rolls back).
        run_id = start_run_now(tx, current, WorkflowMode.ai_auto)
        if run_id is None:
            return SourceStartResult(False, [], ai_run_id=active_run_id(tx.conn, current.id))
        if current.batch_id:
            bump_batch_revision(tx, current.batch_id)
        return SourceStartResult(True, [], ai_run_id=run_id)


def _ready_to_start(conn: sqlite3.Connection, summary: SourceSummary) -> bool:
    """manual/ai_review: today's setup status (voice is checked at Start, and ai_review skips
    it); ai_auto: downloaded with nothing running or waiting and no AI run yet."""
    if summary.effective_workflow_mode != WorkflowMode.ai_auto:
        return summary.setup_status == "ready_to_start"
    return summary.setup_status in ("needs_setup", "ready_to_start") and not has_ai_run(
        conn, summary.source.id
    )


def start_ready_sources(
    db: Database,
    *,
    project_id: str,
    batch_id: str,
    until: StartUntil,
    registry: ModelRegistry,
    after_commit: Callable[[], None] | None = None,
) -> list[ReadyStartResult]:
    """Start every ready source of the batch, each by its effective workflow mode."""
    conn = db.connection()
    results: list[ReadyStartResult] = []
    for source in list_sources_by_batch(conn, batch_id):
        if source.project_id != project_id:
            continue
        if not _ready_to_start(conn, build_source_summary(conn, source)):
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
            results.append(
                ReadyStartResult(
                    source.id, result.started, result.job_ids, ai_run_id=result.ai_run_id
                )
            )
    return results
