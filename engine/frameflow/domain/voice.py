"""A reference voice in the app-wide voice library."""

from typing import Annotated

from pydantic import Field

from frameflow.domain.types import DomainModel, Ms, RelPath, Sha256Hex, UtcTimestamp, UUIDStr


class Voice(DomainModel):
    id: UUIDStr
    name: Annotated[str, Field(min_length=1, max_length=120)]
    rel_path: RelPath
    sha256: Sha256Hex
    size_bytes: Ms
    transcript: Annotated[str, Field(min_length=1, max_length=500)]
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
