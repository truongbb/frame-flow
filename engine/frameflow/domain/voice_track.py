"""Per-source assembled voice-track identity (R8, owned by M4)."""

from __future__ import annotations

from collections.abc import Sequence

from frameflow.domain.artifact import VoiceArtifact
from frameflow.domain.hashing import sha256_json
from frameflow.domain.segment import Segment
from frameflow.domain.types import DomainModel, UtcTimestamp, UUIDStr


class VoiceTrackRef(DomainModel):
    source_video_id: UUIDStr
    artifact_id: UUIDStr
    stale: bool
    updated_at: UtcTimestamp
    voice_engine: str | None = None


def voice_track_config_hash(segments: Sequence[Segment], voices: Sequence[VoiceArtifact]) -> str:
    """Identity of an assembled track: timing of every voice-enabled segment and its voice.

    Disabled segments contribute silence and are ignored. A voice-enabled segment without a
    voice raises KeyError.
    """
    by_segment = {v.segment_id: v for v in voices}
    rows = []
    for seg in segments:
        if not seg.voice_enabled:
            continue
        voice = by_segment[seg.id]
        rows.append([seg.id, seg.start_ms, seg.end_ms, voice.artifact_id])
    return sha256_json(sorted(rows))
