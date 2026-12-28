"""Read-only TTS adapter, frozen inputs and fenced recap WAV publication."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from sqlite3 import Connection
from typing import TYPE_CHECKING, Any, cast

import httpx
from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.db.repositories.localization import list_provider_configs
from frameflow.db.repositories.recap import (
    insert_narration,
    insert_recap_artifact,
    update_recap_item_status,
)
from frameflow.db.repositories.voices import list_voices
from frameflow.db.rows import decode
from frameflow.domain.enums import RecapItemStatus, RecapNarrationStatus
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.domain.preset import FittingOptions, VoiceSettings
from frameflow.domain.recap import RecapArtifact, RecapNarration
from frameflow.domain.types import new_id
from frameflow.errors import FrameFlowError, NotFound, ValidationFailed
from frameflow.jobs.recap_handlers import RecapHandlerOutcome, UnknownProviderOutcome
from frameflow.media.localization.fitting import plan_fit, raw_tts_key
from frameflow.media.localization.wav import (
    TrackEntry,
    assemble_voice_track,
    read_wav_info,
    wav_duration_ms,
    write_fitted,
)
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.media.voice_reference import reference_is_usable
from frameflow.providers.base import ReferenceVoice, TTSRequest
from frameflow.providers.errors import ProviderOutcomeUnknown
from frameflow.providers.runtime import (
    adapter_spec_for,
    build_tts_for_config,
    current_localization_runtime,
    localization_runtime_configured,
    read_provider_key,
    require_available,
)
from frameflow.security.paths import resolve_project_path
from frameflow.services.recap.jobs import enqueue_recap_stage, require_enabled, retry_recap_job
from frameflow.services.recap.scripts import require_approved_script
from frameflow.services.voices import safe_voice_file

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.db.connection import Transaction


class RecapVoice(ApiModel):
    voice_id: str
    label: str
    provider_id: str
    local: bool
    available: bool


class NarrationRequest(ApiModel):
    script_id: str = Field(min_length=1)
    voice_id: str = Field(min_length=1)
    speed: float = Field(default=1.0, ge=0.8, le=1.2, allow_inf_nan=False)
    pitch: float = Field(default=0.0, ge=-6, le=6, allow_inf_nan=False)
    volume: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)
    allow_cloud: bool = False


@dataclass(frozen=True)
class NarrationAdapter:
    voice: RecapVoice
    config: ProviderConfig
    native_id: str
    reference: ReferenceVoice | None

    def identity(self) -> str:
        reference = self.reference
        settings = VoiceSettings(
            provider=self.config.provider_id,
            voice_id=self.native_id,
            reference_artifact_id=self.voice.voice_id.split(":")[-1] if reference else None,
            reference_text=reference.transcript if reference else None,
            reference_sha256=reference.sha256 if reference else None,
        )
        return raw_tts_key(text="", config=self.config, voice=settings)


def _catalog(ctx: Any, selected: str | None = None) -> Any:
    if not localization_runtime_configured():
        return
    conn = ctx.db.connection()
    adapters = {s.adapter for s in current_localization_runtime().registry.narration_adapters()}
    for config in list_provider_configs(conn):
        if config.role != ProviderRole.tts or config.adapter not in adapters:
            continue
        if selected and not selected.startswith(config.provider_id + ":"):
            continue
        try:
            spec = adapter_spec_for(config, ProviderRole.tts)
        except FrameFlowError:
            continue
        cap = spec.capabilities
        # Never expose a local reference file to a network adapter.
        if cap.requires_reference and not cap.local:
            continue
        try:
            require_available(spec, config)
            ready = not cap.requires_key or bool(read_provider_key(config.provider_id))
        except Exception:  # noqa: BLE001 - a failed model probe disables this provider only
            ready = False
        references = list_voices(conn) if cap.requires_reference else [None]
        for native in cap.voices:
            for asset in references:
                key = f"{config.provider_id}:{native.voice_id}"
                if asset:
                    key += ":" + asset.id
                if selected and selected != key:
                    continue
                reference = None
                if asset:
                    path = safe_voice_file(Path(ctx.settings.app_data_dir), asset)
                    if path and reference_is_usable(path) and sha256_file(path) == asset.sha256:
                        reference = ReferenceVoice(
                            path=str(path), sha256=asset.sha256, transcript=asset.transcript
                        )
                voice = RecapVoice(
                    voice_id=key,
                    label=asset.name if asset else native.label,
                    provider_id=config.provider_id,
                    local=cap.local,
                    available=ready and (not asset or reference is not None),
                )
                yield NarrationAdapter(voice, config, native.voice_id, reference)


def list_recap_voices(project: Any, *, ctx: AppContext) -> list[RecapVoice]:
    return [adapter.voice for adapter in _catalog(ctx)]


def current_narration(ctx: AppContext, item_id: str) -> RecapNarration:
    row = (
        ctx.db.connection()
        .execute(
            """SELECT * FROM recap_narrations WHERE recap_item_id=? AND status='ready'
        ORDER BY rowid DESC LIMIT 1""",
            (item_id,),
        )
        .fetchone()
    )
    if not row:
        raise NotFound("Narration not found")
    narration = decode(RecapNarration, row)
    if narration is None:
        raise NotFound("Narration not found")
    require_approved_script(ctx, item_id, narration.script_id)
    return narration


def _inputs(
    ctx: AppContext, item_id: str, request: NarrationRequest, preview: bool
) -> tuple[Any, NarrationAdapter, list[dict[str, Any]], str]:
    item = (
        ctx.db.connection()
        .execute(
            """SELECT i.*,p.project_id,pr.root_path FROM recap_items i
        JOIN recap_projects p ON p.id=i.recap_project_id JOIN projects pr ON pr.id=p.project_id
        WHERE i.id=?""",
            (item_id,),
        )
        .fetchone()
    )
    if not item:
        raise NotFound("Recap item not found")
    script = require_approved_script(ctx, item_id, request.script_id)
    adapter = next(_catalog(ctx, request.voice_id), None)
    if not adapter or not adapter.voice.available:
        raise ValidationFailed(
            "Choose an available voice and install its model or configure its key"
        )
    if not adapter.voice.local and not request.allow_cloud:
        raise ValidationFailed(
            "Consent required to send the approved narration text to this provider"
        )
    metadata = cast(dict[str, Any], script.scene_segments)
    segments = cast(list[dict[str, Any]], metadata["segments"])
    digest = sha256_json(
        {
            "version": 1,
            "segments": segments,
            "text": script.text,
            "duration": item["duration_ms"],
            "transcript": metadata.get("transcript_sha256"),
            "options": request.model_dump(exclude={"script_id", "allow_cloud"}),
            "voice": adapter.identity(),
            "preview": preview,
        }
    )
    return item, adapter, segments, digest


def _queue(
    ctx: AppContext, item_id: str, script_id: str, voice_id: str, options: Any, preview: bool
) -> Any:
    require_enabled(ctx)
    values = options.model_dump() if isinstance(options, NarrationRequest) else dict(options or {})
    request = NarrationRequest.model_validate(
        {**values, "script_id": script_id, "voice_id": voice_id}
    )
    with ctx.db.transaction() as tx:
        item, _, _, digest = _inputs(ctx, item_id, request, preview)
        rid = item["recap_project_id"]
        payload = {"request": request.model_dump(), "preview": preview, "digest": digest}
        job = enqueue_recap_stage(
            tx, item["project_id"], rid, item_id, "narration", sha256_json(payload)
        )
        tx.conn.execute(
            "UPDATE recap_projects SET settings_json=json_set(settings_json,?,json(?)) WHERE id=?",
            (f"$.narration_inputs.{job.id}", json.dumps(payload), rid),
        )
    if job.status in ("cancelled", "failed"):
        return retry_recap_job(ctx, rid, job.id)
    return job


def preview_narration(
    item_id: str, script_id: str, voice_id: str, options: Any = None, *, ctx: AppContext
) -> Any:
    return _queue(ctx, item_id, script_id, voice_id, options, True)


def synthesize_narration(
    item_id: str, script_id: str, voice_id: str, options: Any = None, *, ctx: AppContext
) -> Any:
    return _queue(ctx, item_id, script_id, voice_id, options, False)


class RewriteRequired(Exception):
    """The reviewed scene cannot be made to fit without cutting speech."""


def _generate(
    ctx: Any,
    adapter: NarrationAdapter,
    segments: list[dict[str, Any]],
    request: NarrationRequest,
    duration: int,
    output: Path,
) -> None:
    audio = current_localization_runtime().audio
    audio.ensure_available()
    provider = build_tts_for_config(adapter.config)
    opts = FittingOptions(max_speed=min(1.2, 1.2 / request.speed), allow_gap_borrow=False)
    entries = []
    for index, segment in enumerate(segments):
        current = (
            ctx.db.connection()
            .execute("SELECT revision FROM recap_items WHERE id=?", (ctx.job.item_id,))
            .fetchone()
        )
        if current is None or current[0] != ctx.job.input_revision:
            raise ValidationFailed("Narration input changed while synthesizing")
        ctx.cancel.raise_if_cancelled()
        require_approved_script(ctx.app, ctx.job.item_id, request.script_id)
        config = adapter.config
        start, end = segment["start_ms"], segment["end_ms"]
        tts = TTSRequest(
            provider_id=config.provider_id,
            adapter=config.adapter,
            model=config.model,
            options=config.options,
            voice_id=adapter.native_id,
            text=segment["text"],
            reference=adapter.reference,
        )
        key = (
            sha256_json([ctx.job.id, index])
            if provider.capabilities.supports_idempotency_key
            else None
        )
        try:
            result = provider.synthesize(tts, idempotency_key=key, cancel=ctx.cancel)
        except (ProviderOutcomeUnknown, httpx.TransportError):
            raise UnknownProviderOutcome() from None
        ctx.cancel.raise_if_cancelled()
        raw = ctx.work_dir / f"provider-{index}.{result.container}"
        raw.write_bytes(result.data)
        wav = ctx.work_dir / f"normalized-{index}.wav"
        audio.normalize(raw, wav, run=ctx.run_subprocess)
        if request.pitch or request.volume != 1:
            # Pitch in semitones. Compensate the changed rate with pitch-preserving tempo.
            factor = 2 ** (request.pitch / 12)
            adjusted = ctx.work_dir / f"adjusted-{index}.wav"
            ffmpeg, _ = resolve_ffmpeg_tools(ctx.app.settings).require()
            filters = f"asetrate={round(48000 * factor)},aresample=48000,atempo={1 / factor:.9f},volume={request.volume}"
            if ctx.run_subprocess(
                [
                    str(ffmpeg),
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-i",
                    str(wav),
                    "-af",
                    filters,
                    "-c:a",
                    "pcm_s16le",
                    str(adjusted),
                ]
            ).returncode:
                raise ValidationFailed("Voice adjustment failed")
            wav = adjusted
        ms = wav_duration_ms(read_wav_info(wav))
        if ms < 1:
            raise ValidationFailed("Empty provider audio")
        fit = plan_fit(
            raw_ms=round(ms / request.speed),
            start_ms=start,
            end_ms=end,
            borrow_limit_ms=end,
            options=opts,
        )
        if fit.kind == "overflow":
            raise RewriteRequired(segment["scene_id"])
        speed = request.speed * fit.speed
        if speed != 1:
            stretched = ctx.work_dir / f"stretch-{index}.wav"
            audio.time_stretch(wav, stretched, speed, run=ctx.run_subprocess)
            wav = stretched
        fitted = ctx.work_dir / f"fitted-{index}.wav"
        try:
            write_fitted(wav, fitted, target_ms=end - start)
        except ValueError as exc:
            raise RewriteRequired(segment["scene_id"]) from exc
        entries.append(TrackEntry(start_ms=start, path=fitted))
    ctx.cancel.raise_if_cancelled()
    assemble_voice_track(entries, duration_ms=duration, dst=output)


def _cached(conn: Connection, item: Any, kind: str, prefix: str) -> RecapArtifact | None:
    for row in conn.execute(
        """SELECT * FROM recap_artifacts WHERE project_id=? AND recap_project_id=? AND item_id=?
        AND kind=? AND status='ready' AND rel_path GLOB ? ORDER BY rowid DESC""",
        (item["project_id"], item["recap_project_id"], item["id"], kind, prefix + "*.wav"),
    ):
        artifact = decode(RecapArtifact, row)
        if artifact is None:
            continue
        path = resolve_project_path(Path(item["root_path"]), artifact.rel_path)
        if path.is_file() and sha256_file(path) == artifact.sha256:
            return artifact
    return None


def handle_narration(ctx: Any) -> RecapHandlerOutcome:
    job = ctx.job
    conn = ctx.db.connection()
    rid, pid, iid = job.recap_project_id, job.project_id, job.item_id

    def frozen() -> tuple[NarrationRequest, bool, Any, NarrationAdapter, list[dict[str, Any]], str]:
        row = conn.execute(
            "SELECT settings_json FROM recap_projects WHERE project_id=? AND id=?", (pid, rid)
        ).fetchone()
        payload = json.loads(row[0])["narration_inputs"][job.id]
        if sha256_json(payload) != job.input_hash:
            raise ValidationFailed("Narration input changed")
        request = NarrationRequest.model_validate(payload["request"])
        preview = payload["preview"]
        item, adapter, segments, digest = _inputs(ctx.app, iid, request, preview)
        if (
            digest != payload["digest"]
            or item["recap_project_id"] != rid
            or item["project_id"] != pid
        ):
            raise ValidationFailed("Narration source or voice changed")
        return request, preview, item, adapter, segments, digest

    request, preview, item, adapter, segments, digest = frozen()
    kind = "narration_preview" if preview else "narration"
    prefix = f"recap/{rid}/items/{iid}/{kind}/{digest}-"
    cached = _cached(conn, item, kind, prefix)
    output = ctx.work_dir / "track.wav"
    if not cached:
        if preview:
            first = segments[0]
            segments = [dict(first, start_ms=0, end_ms=first["end_ms"] - first["start_ms"])]
        try:
            _generate(
                ctx,
                adapter,
                segments,
                request,
                segments[0]["end_ms"] if preview else item["duration_ms"],
                output,
            )
        except RewriteRequired as exc:
            message = (
                f"Shorten scene {exc} and approve the revised script before synthesizing again."
            )

            def review(tx: Transaction) -> None:
                frozen()
                if preview:
                    return
                update_recap_item_status(
                    tx,
                    pid,
                    rid,
                    iid,
                    RecapItemStatus.needs_review,
                    error_code="rewrite_required",
                    error_message=message,
                )

            return RecapHandlerOutcome(
                "needs_review", error_code="rewrite_required", publish=review
            )
        aid = new_id()
        artifact = RecapArtifact(
            id=aid,
            project_id=pid,
            recap_project_id=rid,
            item_id=iid,
            kind=kind,
            rel_path=f"{prefix}{aid}.wav",
            sha256=sha256_file(output),
            size_bytes=output.stat().st_size,
        )
    else:
        artifact = cached

    def publish(tx: Transaction) -> None:
        frozen()
        ctx.cancel.raise_if_cancelled()
        dest = resolve_project_path(Path(item["root_path"]), artifact.rel_path)
        if dest.resolve() != Path(item["root_path"]).resolve() / artifact.rel_path:
            raise ValidationFailed("Unsafe recap audio path")
        if not cached:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as target, output.open("rb") as source:
                tx.on_rollback(lambda: dest.unlink(missing_ok=True))
                shutil.copyfileobj(source, target)
            insert_recap_artifact(tx, artifact)
        elif not dest.is_file() or sha256_file(dest) != artifact.sha256:
            raise ValidationFailed("Cached audio changed")
        ctx.cancel.raise_if_cancelled()
        if preview:
            return
        if tx.conn.execute(
            """SELECT 1 FROM recap_narrations WHERE recap_item_id=? AND script_id=?
                           AND audio_artifact_id=? AND status='ready'""",
            (iid, request.script_id, artifact.id),
        ).fetchone():
            if item["status"] != "rendered" and (
                item["status"] != "narrated" or item["error_code"] or item["error_message"]
            ):
                update_recap_item_status(tx, pid, rid, iid, RecapItemStatus.narrated)
            return
        for table in ("recap_narrations", "recap_renders"):
            tx.conn.execute(f"UPDATE {table} SET status='stale' WHERE recap_item_id=?", (iid,))
        tx.conn.execute(
            "UPDATE recap_timelines SET status='stale' WHERE recap_project_id=?", (rid,)
        )
        insert_narration(
            tx,
            pid,
            rid,
            RecapNarration(
                id=new_id(),
                recap_item_id=iid,
                script_id=request.script_id,
                voice_id=request.voice_id,
                audio_artifact_id=artifact.id,
                speed=request.speed,
                pitch=request.pitch,
                volume=request.volume,
                duration_ms=item["duration_ms"],
                status=RecapNarrationStatus.ready,
                config_hash=digest,
            ),
        )
        tx.conn.execute(
            "UPDATE recap_items SET status='narrated',error_code=NULL,error_message=NULL WHERE id=?",
            (iid,),
        )

    return RecapHandlerOutcome(checkpoint={"artifact_id": artifact.id}, publish=publish)
