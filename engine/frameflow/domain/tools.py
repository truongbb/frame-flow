from __future__ import annotations

from typing import Literal

from frameflow.domain.types import DomainModel, RelPath, Sha256Hex, UtcTimestamp, UUIDStr


class ToolInstall(DomainModel):
    id: UUIDStr
    tool: Literal["yt-dlp"]
    version: str
    sha256: Sha256Hex
    path: RelPath
    installed_at: UtcTimestamp
    is_active: bool
