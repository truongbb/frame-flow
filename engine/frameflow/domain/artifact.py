from __future__ import annotations

from frameflow.domain.enums import (
    ArtifactKindField,
    ArtifactStatus,
    ArtifactStatusField,
    VoiceArtifactStatusField,
)
from frameflow.domain.types import DomainModel, Ms, RelPath, Sha256Hex, UtcTimestamp, UUIDStr


class Artifact(DomainModel):
    id: UUIDStr
    project_id: UUIDStr
    source_video_id: UUIDStr | None
    kind: ArtifactKindField
    path: RelPath
    sha256: Sha256Hex
    size_bytes: Ms
    producer_step: str
    producer_config_hash: Sha256Hex
    status: ArtifactStatusField = ArtifactStatus.ready
    created_at: UtcTimestamp


class VoiceArtifact(DomainModel):
    id: UUIDStr
    segment_id: UUIDStr
    artifact_id: UUIDStr
    provider: str
    model: str
    voice: str
    input_hash: Sha256Hex
    config_hash: Sha256Hex
    path: RelPath
    duration_ms: Ms
    status: VoiceArtifactStatusField
    created_at: UtcTimestamp
    # M4: unresolved overflow after fitting (render blocked) and the serialized fit plan.
    overflow_ms: Ms = 0
    fit: dict[str, object] | None = None
