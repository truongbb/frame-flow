"""A reference voice in the app-wide voice library."""

from typing import Annotated

from pydantic import Field

from frameflow.domain.types import DomainModel, Ms, Sha256Hex, UtcTimestamp, UUIDStr


class Voice(DomainModel):
    id: UUIDStr
    name: Annotated[str, Field(min_length=1, max_length=120)]
    # Not RelPath: a malformed stored path must not make the row unreadable. Readers go through
    # services.voices.safe_voice_file, which refuses anything outside presets/ and voices/.
    rel_path: Annotated[str, Field(min_length=1)]
    sha256: Sha256Hex
    size_bytes: Ms
    transcript: Annotated[str, Field(min_length=1, max_length=500)]
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
