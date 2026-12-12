from __future__ import annotations

from frameflow.domain.types import DomainModel, PositiveMs, UtcTimestamp, UUIDStr


class Project(DomainModel):
    id: UUIDStr
    name: str
    root_path: str
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    schema_version: PositiveMs = 1
