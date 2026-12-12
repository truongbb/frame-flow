"""The resolved, pinned input of an extract job (stored in jobs.input_json)."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, model_validator

from frameflow.domain.enums import ExtractionModeField
from frameflow.domain.hashing import sha256_json
from frameflow.domain.render import PinnedArtifact
from frameflow.domain.types import DomainModel, NormalizedRect, Sha256Hex, UUIDStr
from frameflow.media.models.registry import PinnedModel


class ExtractJobInput(DomainModel):
    extraction_id: UUIDStr
    source_video_id: UUIDStr
    source_hash: Sha256Hex
    config_revision: int = Field(gt=0)
    mode: ExtractionModeField
    region: NormalizedRect | None
    sample_fps: float = Field(gt=0, le=10)
    ocr_merge_gap_ms: int = Field(ge=0)  # same bound as the persisted ExtractionConfig
    asr_model_id: str | None
    ocr_model_id: str | None
    source_artifact: PinnedArtifact
    asr_input_artifact: PinnedArtifact | None
    asr_input_kind: Literal["source", "vocals"] | None
    asr_audio_index: int | None = Field(default=None, ge=0)
    asr_source_start_ms: int = 0
    models: dict[str, PinnedModel]  # keys "asr"/"ocr" when used

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.asr_input_artifact is None) != (self.asr_input_kind is None):
            raise ValueError("ASR input artifact and kind go together")
        for key, model in self.models.items():
            if key not in ("asr", "ocr"):
                raise ValueError("Unknown model area")
            expected = self.asr_model_id if key == "asr" else self.ocr_model_id
            if model.model_id != expected:
                raise ValueError("Pinned model does not match the selected model")
        return self


class ResolvedExtractInput(DomainModel):
    schema_version: Literal[1] = 1
    resolved_input: ExtractJobInput
    resolved_input_hash: Sha256Hex

    @model_validator(mode="after")
    def hash_matches(self) -> Self:
        if self.resolved_input_hash != sha256_json(self.resolved_input):
            raise ValueError("Resolved input hash mismatch")
        return self

    @classmethod
    def of(cls, value: ExtractJobInput) -> ResolvedExtractInput:
        return cls(resolved_input=value, resolved_input_hash=sha256_json(value))
