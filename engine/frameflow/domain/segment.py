from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Self

from pydantic import Field, model_validator

from frameflow.domain.enums import (
    ReviewStatus,
    ReviewStatusField,
    TranslationStatus,
    TranslationStatusField,
)
from frameflow.domain.hashing import sha256_json
from frameflow.domain.types import DomainModel, Ms, PositiveMs, Sha256Hex, UtcTimestamp, UUIDStr
from frameflow.errors import ValidationFailed


def segment_content_hash(
    source_text: str, translated_text: str | None, start_ms: int, end_ms: int, voice_enabled: bool
) -> str:
    return sha256_json(
        {
            "source_text": source_text,
            "translated_text": translated_text,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "voice_enabled": voice_enabled,
        }
    )


class Segment(DomainModel):
    id: UUIDStr
    extraction_id: UUIDStr
    source_video_id: UUIDStr
    ordinal: Ms
    start_ms: Ms
    end_ms: PositiveMs
    source_text: str
    translated_text: str | None = None
    source_confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    translation_status: TranslationStatusField = TranslationStatus.pending
    review_status: ReviewStatusField = ReviewStatus.untouched
    content_hash: Sha256Hex
    voice_enabled: bool = True
    # Null identifies the main dialogue region; additional confirmed caption
    # regions use a stable track id (for example ``track_2``).
    region_id: str | None = None
    updated_at: UtcTimestamp
    deleted_at: UtcTimestamp | None = None
    # Sticky manual-edit provenance (R30): review-status changes never clear it.
    user_edited_at: UtcTimestamp | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.start_ms >= self.end_ms:
            raise ValueError("Invalid interval")
        if self.content_hash != segment_content_hash(
            self.source_text, self.translated_text, self.start_ms, self.end_ms, self.voice_enabled
        ):
            raise ValueError("Content hash mismatch")
        return self


class SegmentResultUpdate(DomainModel):
    translated_text: str | None = None
    translation_status: TranslationStatusField | None = None
    review_status: ReviewStatusField | None = None


def validate_active_segments(segments: Sequence[Segment], duration_ms: int | None) -> None:
    errors = {}
    previous_by_region: dict[str | None, Segment] = {}
    for i, s in enumerate(segments):
        if s.deleted_at is not None:
            continue
        previous = previous_by_region.get(s.region_id)
        if previous and s.start_ms < previous.end_ms:
            errors[f"segments[{i}].start_ms"] = ["Segments overlap"]
        if duration_ms is not None and s.end_ms > duration_ms:
            errors[f"segments[{i}].end_ms"] = ["Exceeds source duration"]
        previous_by_region[s.region_id] = s
    if errors:
        raise ValidationFailed("Invalid segments", field_errors=errors)
