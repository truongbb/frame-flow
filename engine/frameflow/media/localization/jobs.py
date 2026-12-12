"""Creation of translate/tts jobs and handler registration (startup hook in Task 11)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.localization import LocalizationJobInput, SegmentRef
from frameflow.domain.source import SourceVideo
from frameflow.jobs.handlers import register_handler
from frameflow.jobs.service import create_job


def _create(
    tx: Transaction,
    kind: Literal["translate", "tts"],
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None,
) -> Job:
    inp = LocalizationJobInput(
        kind=kind,
        source_video_id=source.id,
        scope="auto" if segment_refs is None else "explicit",
        segment_refs=list(segment_refs or []),
    )
    value = inp.model_dump(mode="json")
    job = create_job(
        tx,
        kind=JobKind(kind),
        project_id=source.project_id,
        source_video_id=source.id,
        input_snapshot_hash=sha256_json(value),
        next_job_id=next_job_id,
    )
    set_job_input(tx, job.id, value)
    return job


def create_translate_job(
    tx: Transaction,
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None = None,
) -> Job:
    """Created state; refs None -> auto scope (pending + stale, resolved once per job)."""
    return _create(
        tx, "translate", source=source, segment_refs=segment_refs, next_job_id=next_job_id
    )


def create_tts_job(
    tx: Transaction,
    *,
    source: SourceVideo,
    segment_refs: Sequence[SegmentRef] | None,
    next_job_id: str | None = None,
) -> Job:
    """refs None -> auto synthesis scope; refs [] -> refit/reassemble from cached audio only."""
    return _create(tx, "tts", source=source, segment_refs=segment_refs, next_job_id=next_job_id)


def register_localization_handlers() -> None:
    from frameflow.media.localization.translate_handler import handle_translate

    register_handler(JobKind.translate, handle_translate)
    import importlib

    try:  # Task 10 adds the tts handler
        tts = importlib.import_module("frameflow.media.localization.tts_handler")
    except ModuleNotFoundError:  # pragma: no cover
        return
    register_handler(JobKind.tts, tts.handle_tts)
