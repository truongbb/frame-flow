"""Output manifest written beside a final render (no settings, keys or cookies)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from frameflow.domain.artifact import VoiceArtifact
from frameflow.domain.render import PinnedArtifact, RenderSnapshot, trim_window
from frameflow.media.render.encoder import EncoderChoice
from frameflow.media.render.subtitles import to_output_ms

MANIFEST_SCHEMA_VERSION = 1


def _pin(p: PinnedArtifact) -> dict[str, str]:
    return {"artifact_id": p.artifact_id, "sha256": p.sha256}


def build_output_manifest(
    snapshot: RenderSnapshot,
    *,
    voices: Sequence[VoiceArtifact],
    encoder: EncoderChoice,
    ffmpeg_version: str,
    outputs: Mapping[str, str],
    source_duration_ms: int | None = None,
) -> dict[str, object]:
    body = snapshot.body
    spec = body.render_spec
    pins = {p.artifact_id: p for p in body.voice_artifacts}
    images = {w.image_artifact_id for w in spec.watermarks if w.image_artifact_id}
    music = spec.audio.music_artifact_id
    speed = spec.transform.speed
    kept = (
        trim_window(spec.transform, source_duration_ms) if source_duration_ms is not None else None
    )
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "snapshot_id": snapshot.id,
        "snapshot_sha256": snapshot.canonical_sha256,
        "source": _pin(body.source_artifact),
        "extraction_id": body.extraction_id,
        "editor_revision": body.editor_revision,
        "segments": [{"id": s.id, "content_hash": s.content_hash} for s in body.segments],
        "voices": [
            {
                "artifact_id": v.artifact_id,
                "sha256": pins[v.artifact_id].sha256 if v.artifact_id in pins else None,
                "provider": v.provider,
                "model": v.model,
                "voice": v.voice,
            }
            for v in voices
        ],
        "voice_track": _pin(body.voice_track) if body.voice_track else None,
        "fonts": [_pin(a) for a in body.assets if a.artifact_id not in images | {music}],
        "images": [_pin(a) for a in body.assets if a.artifact_id in images],
        "music": [_pin(a) for a in body.assets if a.artifact_id == music],
        "separation": [_pin(a) for a in body.separation],
        "speed": {
            "factor": speed,
            "source_duration_ms": source_duration_ms,
            "output_duration_ms": to_output_ms(kept[1] - kept[0], speed) if kept else None,
        },
        "trim": {"start_ms": kept[0], "end_ms": kept[1]} if kept else None,
        "renderer": {
            "renderer_version": body.renderer.get("renderer_version"),
            "ffmpeg_version": ffmpeg_version,
            "encoder": encoder.name,
        },
        "outputs": dict(outputs),
    }
