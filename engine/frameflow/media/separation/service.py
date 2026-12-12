"""Separation requests and their frozen inputs."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, model_validator

from frameflow.db.connection import Transaction
from frameflow.db.repositories.job_inputs import set_job_input
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobKind, SeparationPolicy, SeparationPolicyField
from frameflow.domain.hashing import sha256_json
from frameflow.domain.job import Job
from frameflow.domain.render import PinnedArtifact
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import DomainModel, Sha256Hex, UUIDStr
from frameflow.errors import NotFound
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.models.registry import PinnedModel


class SeparateJobInput(DomainModel):
    source_video_id: UUIDStr
    policy: SeparationPolicyField
    model_id: str | None
    music_stream_index: int | None = Field(ge=0)
    source_hash: Sha256Hex | None = None
    source_artifact: PinnedArtifact | None = None
    model: PinnedModel | None = None
    dialogue_audio_index: int | None = None
    dialogue_source_start_ms: int = 0
    music_source_start_ms: int = 0
    sample_rate: int | None = Field(default=None, gt=0)
    frames: int | None = Field(default=None, ge=0)
    source_duration_ms: int | None = Field(default=None, ge=0)
    has_audio: bool = True
    resolved: bool = False

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.policy == SeparationPolicy.off:
            raise ValueError("Separation is off")
        if self.resolved:
            if self.source_hash is None or self.source_artifact is None:
                raise ValueError("A resolved input pins the source")
            if self.has_audio:
                if self.sample_rate is None or self.frames is None:
                    raise ValueError("A resolved input pins the reference length")
                if self.music_stream_index is None and self.model is None:
                    raise ValueError("A model separation pins the model generation")
                if self.music_stream_index is None and self.dialogue_audio_index is None:
                    raise ValueError("A model separation pins the dialogue stream")
        return self


class SeparateRequest(DomainModel):
    """Unresolved job input, stored until the first attempt freezes it."""

    schema_version: Literal[1] = 1
    request: SeparateJobInput


class SeparateInputEnvelope(DomainModel):
    schema_version: Literal[1] = 1
    resolved_input: SeparateJobInput
    resolved_input_hash: Sha256Hex
    # Outside the semantic hash: written once by the promoting attempt.
    promotion_outcome: dict[str, object] | None = None
    result_artifact_ids: list[UUIDStr] = Field(default_factory=list)

    @model_validator(mode="after")
    def hash_matches(self) -> Self:
        if not self.resolved_input.resolved:
            raise ValueError("Envelope holds a resolved input")
        if self.resolved_input_hash != sha256_json(self.resolved_input):
            raise ValueError("Resolved input hash mismatch")
        return self

    @classmethod
    def of(cls, value: SeparateJobInput) -> SeparateInputEnvelope:
        return cls(resolved_input=value, resolved_input_hash=sha256_json(value))


def create_separate_job(
    tx: Transaction,
    *,
    source_video_id: str,
    policy: SeparationPolicy,
    model_id: str | None = None,
    music_stream_index: int | None = None,
    next_job_id: str | None = None,
) -> Job:
    """State created; the input is frozen on the first attempt (it may precede download)."""
    source = get_source_video(tx.conn, source_video_id)
    if source is None:
        raise NotFound("Source not found")
    request = SeparateJobInput(
        source_video_id=source.id,
        policy=policy,
        model_id=model_id,
        music_stream_index=music_stream_index,
    )
    job = create_job(
        tx,
        kind=JobKind.separate,
        project_id=source.project_id,
        source_video_id=source.id,
        input_snapshot_hash=sha256_json(
            {"kind": "separate", "request": request.model_dump(mode="json")}
        ),
        next_job_id=next_job_id,
    )
    set_job_input(tx, job.id, SeparateRequest(request=request).model_dump(mode="json"))
    return job


def enqueue_separation(
    tx: Transaction, *, source: SourceVideo, model_id: str | None, music_stream_index: int | None
) -> Job:
    """A manual request: policy required, queued now."""
    job = create_separate_job(
        tx,
        source_video_id=source.id,
        policy=SeparationPolicy.required,
        model_id=model_id,
        music_stream_index=music_stream_index,
    )
    return enqueue_job(tx, job.id)
