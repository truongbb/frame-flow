"""Validation for run-owned speech content."""

from pydantic import BaseModel, ConfigDict, Field


class SpeechUtterance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=100)
    segment_ids: list[str] = Field(min_length=1, max_length=100)
    spoken_text: str = Field(max_length=5000)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    seed_variant: int = Field(default=0, ge=0, le=99)
    voice_enabled: bool
