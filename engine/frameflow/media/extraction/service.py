"""Extraction requests, deferred chain jobs and activation review.

Pins (source artifact, ASR input artifact, exact model generation and weight hashes)
are prepared outside write transactions; transactions only re-check pointers and
write rows.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from frameflow.db.connection import Transaction
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import get_artifact, get_artifact_by_path
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import (
    get_extraction,
    get_extraction_config,
    get_pending_extraction,
    insert_extraction,
    mark_interrupted_extractions,
)
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.segments import list_user_edited_segment_ids
from frameflow.db.repositories.sources import (
    get_source_video,
    get_source_video_for_project,
    set_active_extraction,
)
from frameflow.domain.enums import (
    ArtifactStatus,
    ExtractionMode,
    ExtractionStatus,
    JobKind,
    JobState,
    SourceStatus,
)
from frameflow.domain.extraction import Extraction, ExtractionConfig
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.render import PinnedArtifact
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    DependenciesStale,
    EditsWouldBeReplaced,
    InvalidStateTransition,
    ModelNotInstalled,
    NotFound,
    RevisionConflict,
    SourceHashMismatch,
    SourceNotReady,
)
from frameflow.jobs.service import create_job, enqueue_job, transition_job
from frameflow.media.extraction.inputs import ExtractJobInput, ResolvedExtractInput

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.media.models.registry import ModelRegistry

__all__ = [
    "ActivationResult",
    "ExtractJobInput",
    "activate_extraction",
    "build_extraction_view",
    "create_chain_extract_job",
    "deferred_input_hash",
    "enqueue_extraction",
    "fail_interrupted_extractions",
    "prepare_extract_input",
    "publish_deferred_input",
    "require_downloaded",
    "resolve_models",
    "source_pin",
]

ASR_MODES = (ExtractionMode.asr, ExtractionMode.hybrid)
OCR_MODES = (ExtractionMode.ocr, ExtractionMode.hybrid)


def resolve_models(
    config: ExtractionConfig, registry: ModelRegistry
) -> tuple[str | None, str | None]:
    """(asr_model_id, ocr_model_id) for the mode; each must be installed (never downloads)."""
    asr = ocr = None
    if config.mode in ASR_MODES:
        asr = config.asr_model_id or registry.default_model_id("asr")
        if asr is None:
            raise ModelNotInstalled(model_id="asr", status="not_installed")
        registry.require_installed(asr)
    if config.mode in OCR_MODES:
        ocr = config.ocr_model_id or registry.default_model_id("ocr")
        if ocr is None:
            raise ModelNotInstalled(model_id="ocr", status="not_installed")
        registry.require_installed(ocr)
    return asr, ocr


def require_downloaded(source: SourceVideo) -> tuple[str, str]:
    if (
        source.source_status != SourceStatus.downloaded
        or source.source_path is None
        or source.source_hash is None
    ):
        raise SourceNotReady()
    return source.source_path, source.source_hash


def source_pin(conn: sqlite3.Connection, source: SourceVideo) -> PinnedArtifact:
    path, source_hash = require_downloaded(source)
    artifact = get_artifact_by_path(conn, source.project_id, path)
    if artifact is None or artifact.status != ArtifactStatus.ready:
        raise ArtifactMissing("The downloaded source file is not registered")
    if artifact.sha256 != source_hash:
        raise SourceHashMismatch()
    return PinnedArtifact(artifact_id=artifact.id, sha256=artifact.sha256)


def _vocals_pin(conn: sqlite3.Connection, source: SourceVideo) -> PinnedArtifact | None:
    ids = source.separation_artifact_ids
    if ids is None or ids.vocals_artifact_id is None:
        return None
    artifact = get_artifact(conn, ids.vocals_artifact_id)
    if artifact is None or artifact.status != ArtifactStatus.ready:
        return None
    return PinnedArtifact(artifact_id=artifact.id, sha256=artifact.sha256)


def prepare_extract_input(
    conn: sqlite3.Connection,
    source: SourceVideo,
    config: ExtractionConfig,
    registry: ModelRegistry,
    *,
    extraction_id: str | None = None,
) -> ExtractJobInput:
    """Outside-transaction preflight: pins source, ASR input and model generations.

    For an original-source ASR input the dialogue stream is chosen from the pinned
    file itself (same bytes, same choice on every attempt), so no stream index is
    frozen here.
    """
    pinned_source = source_pin(conn, source)
    asr_model_id, ocr_model_id = resolve_models(config, registry)
    models = {}
    if asr_model_id:
        models["asr"] = registry.pin(asr_model_id)
    if ocr_model_id:
        models["ocr"] = registry.pin(ocr_model_id)
    asr_artifact: PinnedArtifact | None = None
    asr_kind: str | None = None
    if config.mode in ASR_MODES:
        vocals = _vocals_pin(conn, source)
        asr_artifact, asr_kind = (vocals, "vocals") if vocals else (pinned_source, "source")
    assert source.source_hash is not None
    return ExtractJobInput(
        extraction_id=extraction_id or new_id(),
        source_video_id=source.id,
        source_hash=source.source_hash,
        config_revision=config.revision,
        mode=config.mode,
        region=config.region,
        sample_fps=config.sample_fps,
        ocr_merge_gap_ms=config.ocr_merge_gap_ms,
        asr_model_id=asr_model_id,
        ocr_model_id=ocr_model_id,
        source_artifact=pinned_source,
        asr_input_artifact=asr_artifact,
        asr_input_kind=asr_kind,  # type: ignore[arg-type]
        asr_audio_index=None,
        asr_source_start_ms=0,
        models=models,
    )


def _recheck_pins(tx: Transaction, source: SourceVideo, inp: ExtractJobInput) -> None:
    """In-transaction: the prepared pins still match the current source pointers."""
    if source.source_hash != inp.source_hash:
        raise SourceHashMismatch()
    if source_pin(tx.conn, source) != inp.source_artifact:
        raise SourceHashMismatch()
    if inp.asr_input_kind == "vocals" and _vocals_pin(tx.conn, source) != inp.asr_input_artifact:
        raise RevisionConflict(
            "The separated vocals changed", current_revision=source.editor_revision
        )


def _insert_linked_extraction(tx: Transaction, inp: ExtractJobInput, job_id: str) -> Extraction:
    return insert_extraction(
        tx,
        Extraction(
            id=inp.extraction_id,
            source_video_id=inp.source_video_id,
            mode=inp.mode,
            region=inp.region,
            config_revision=inp.config_revision,
            status=ExtractionStatus.queued,
            created_at=tx.now_iso,
            job_id=job_id,
        ),
    )


def _supersede_waiting_reviews(tx: Transaction, source_video_id: str, keep_job_id: str) -> None:
    rows = tx.conn.execute(
        "SELECT id FROM jobs WHERE kind='extract' AND source_video_id=? "
        "AND state='waiting_review' AND id<>?",
        (source_video_id, keep_job_id),
    ).fetchall()
    for (job_id,) in rows:
        transition_job(tx, job_id, JobState.cancelled, step="superseded", message="Superseded")


def enqueue_extraction(
    tx: Transaction,
    *,
    source_video_id: str,
    expected_config_revision: int,
    source_hash: str,
    prepared_input: ExtractJobInput,
    next_job_id: str | None = None,
    enqueue: bool = True,
) -> tuple[Job, Extraction]:
    source = get_source_video(tx.conn, source_video_id)
    if source is None:
        raise NotFound("Source not found")
    config = get_extraction_config(tx.conn, source_video_id)
    if config is None or config.revision != expected_config_revision:
        raise RevisionConflict(current_revision=config.revision if config else 0)
    require_downloaded(source)
    if source_hash != source.source_hash:
        raise SourceHashMismatch()
    if (
        prepared_input.source_video_id != source.id
        or prepared_input.config_revision != config.revision
        or prepared_input.mode != config.mode
    ):
        raise RevisionConflict(current_revision=config.revision)
    _recheck_pins(tx, source, prepared_input)
    resolved = ResolvedExtractInput.of(prepared_input)
    job = create_job(
        tx,
        kind=JobKind.extract,
        project_id=source.project_id,
        source_video_id=source.id,
        input_snapshot_hash=resolved.resolved_input_hash,
        next_job_id=next_job_id,
    )
    extraction = _insert_linked_extraction(tx, prepared_input, job.id)
    set_job_input(tx, job.id, resolved.model_dump(mode="json"))
    _supersede_waiting_reviews(tx, source.id, job.id)
    return (enqueue_job(tx, job.id) if enqueue else job), extraction


def deferred_input_hash(source_video_id: str, config_revision: int | None = None) -> str:
    """Identity of a deferred chain extract; a per-source Start pins the config revision it checked."""
    value: dict[str, object] = {
        "kind": "extract",
        "source_video_id": source_video_id,
        "deferred": True,
    }
    if config_revision is not None:
        value["config_revision"] = config_revision
    return sha256_json(value)


def create_chain_extract_job(
    tx: Transaction,
    *,
    source_video_id: str,
    next_job_id: str | None,
    expected_config_revision: int | None = None,
) -> Job:
    """A chain step whose input is frozen on its first attempt (state created, no input).

    With ``expected_config_revision`` the first attempt only freezes that config revision: a later
    settings edit fails the step (DEPENDENCIES_STALE) instead of silently changing the extraction.
    """
    source = get_source_video(tx.conn, source_video_id)
    if source is None:
        raise NotFound("Source not found")
    return create_job(
        tx,
        kind=JobKind.extract,
        project_id=source.project_id,
        source_video_id=source.id,
        input_snapshot_hash=deferred_input_hash(source.id, expected_config_revision),
        next_job_id=next_job_id,
    )


def publish_deferred_input(
    tx: Transaction,
    *,
    job_id: str,
    prepared_input: ExtractJobInput,
    input_snapshot_hash: str | None = None,
) -> ResolvedExtractInput:
    """In the fenced first-attempt transaction: link the Extraction and freeze the input."""
    source = get_source_video(tx.conn, prepared_input.source_video_id)
    config = get_extraction_config(tx.conn, prepared_input.source_video_id)
    if source is None:
        raise NotFound("Source not found")
    if config is None or config.revision != prepared_input.config_revision:
        raise RevisionConflict(current_revision=config.revision if config else 0)
    if input_snapshot_hash is not None and input_snapshot_hash not in (
        deferred_input_hash(source.id),
        deferred_input_hash(source.id, config.revision),
    ):
        raise DependenciesStale(
            "Extraction settings changed after Start; start the video again",
            field_errors={"extraction_config": ["Changed after Start"]},
        )
    require_downloaded(source)
    _recheck_pins(tx, source, prepared_input)
    resolved = ResolvedExtractInput.of(prepared_input)
    _insert_linked_extraction(tx, prepared_input, job_id)
    set_job_input(tx, job_id, resolved.model_dump(mode="json"))
    return resolved


@dataclass(frozen=True)
class ActivationResult:
    source_video_id: str
    active_extraction_id: str
    editor_revision: int


def activate_extraction(
    tx: Transaction,
    *,
    project_id: str,
    source_video_id: str,
    extraction_id: str,
    expected_active_extraction_id: str | None,
    expected_editor_revision: int,
    replace_edited: bool,
) -> ActivationResult:
    source = get_source_video_for_project(tx.conn, source_video_id, project_id)
    if source is None:
        raise NotFound("Source not found")
    extraction = get_extraction(tx.conn, extraction_id)
    if extraction is None or extraction.source_video_id != source.id:
        raise NotFound("Extraction not found")
    if (
        extraction.status not in (ExtractionStatus.complete, ExtractionStatus.no_content)
        or source.active_extraction_id == extraction.id
    ):
        raise InvalidStateTransition("This extraction cannot be activated")
    revision = cas_editor_revision(
        tx,
        source.id,
        expected_editor_revision=expected_editor_revision,
        expected_active_extraction_id=expected_active_extraction_id,
    )
    if source.active_extraction_id is not None and not replace_edited:
        edited = list_user_edited_segment_ids(tx.conn, source.active_extraction_id)
        if edited:
            raise EditsWouldBeReplaced(edited_segment_ids=edited)  # rolls back the CAS
    set_active_extraction(tx, source.id, extraction.id)
    from frameflow.domain.render import MaskKeyframe
    from frameflow.domain.types import NormalizedRect
    from frameflow.media.extraction.cover import expand_subtitle_cover

    raw_bounds = extraction.confidence_summary.get("subtitle_bounds")
    if isinstance(raw_bounds, dict):
        raw_frames = extraction.confidence_summary.get("subtitle_keyframes", [])
        frames = (
            tuple(MaskKeyframe.model_validate(k) for k in raw_frames)
            if isinstance(raw_frames, list)
            else ()
        )
        expand_subtitle_cover(
            tx,
            source.id,
            NormalizedRect.model_validate(raw_bounds),
            frames,
        )
    if source.batch_id:
        bump_batch_revision(tx, source.batch_id)
    job = get_job(tx.conn, extraction.job_id) if extraction.job_id else None
    if job is not None and job.state == JobState.waiting_review:
        if extraction.status == ExtractionStatus.complete:
            transition_job(
                tx,
                job.id,
                JobState.completed,
                output_artifact_id=extraction.result_artifact_id,
                message="Activated",
            )
        else:  # manual fallback: an empty active set, the chain stops here
            transition_job(
                tx, job.id, JobState.cancelled, step="manual_fallback", message="Manual fallback"
            )
    return ActivationResult(source.id, extraction.id, revision)


def fail_interrupted_extractions(ctx: AppContext) -> None:
    """RECOVERY_HOOKS entry (R18): runs only under the worker lock."""
    with ctx.db.transaction() as tx:
        mark_interrupted_extractions(tx)


def build_extraction_view(
    conn: sqlite3.Connection, source: SourceVideo
) -> tuple[ExtractionConfig | None, Extraction | None]:
    return get_extraction_config(conn, source.id), get_pending_extraction(conn, source.id)
