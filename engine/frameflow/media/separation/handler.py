"""separate job handler: aligned vocals/background stems, promoted under the fence."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from frameflow.db.repositories.artifacts import get_artifact, insert_artifact
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, SeparationPolicy
from frameflow.domain.hashing import sha256_file
from frameflow.domain.source import SeparationArtifacts
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    AttemptFenceRejected,
    ErrorCode,
    FrameFlowError,
    ModelNotInstalled,
    NotFound,
    SeparationOutputInvalid,
    SourceHashMismatch,
)
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.media.audio import extract_wav, normalize_wav, wav_info
from frameflow.media.extraction.backends import BackendRegistry
from frameflow.media.extraction.service import require_downloaded, source_pin
from frameflow.media.local_resources import heavy_model_scope
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.probe import MediaProbe, find_music_track, probe_media, select_dialogue_stream
from frameflow.media.separation.service import (
    SeparateInputEnvelope,
    SeparateJobInput,
    SeparateRequest,
)
from frameflow.media.tools import FfmpegTools, require_ffmpeg
from frameflow.security.paths import resolve_existing_project_file

STEM_MIN_RATIO = 0.9


def _outcome_json(outcome: HandlerOutcome) -> dict[str, object]:
    return {
        "state": outcome.state,
        "error_code": outcome.error_code.value if outcome.error_code else None,
        "output_artifact_id": outcome.output_artifact_id,
    }


def _outcome_from(value: dict[str, object]) -> HandlerOutcome:
    code = value.get("error_code")
    artifact = value.get("output_artifact_id")
    return HandlerOutcome(
        state=value["state"],  # type: ignore[arg-type]
        error_code=ErrorCode(str(code)) if code else None,
        output_artifact_id=str(artifact) if artifact else None,
    )


class SeparateHandler:
    """JobHandler for JobKind.separate."""

    def __init__(
        self,
        *,
        tools: FfmpegTools,
        registry: ModelRegistry,
        backends: BackendRegistry,
        probe: Callable[..., MediaProbe] = probe_media,
    ) -> None:
        self.tools = tools
        self.registry = registry
        self.backends = backends
        self.probe = probe

    # --- helpers --------------------------------------------------------------

    def _run(self, ctx: JobContext) -> Callable[..., Any]:
        def run(argv: list[str], *, timeout_s: float | None = None, **_: object) -> Any:
            return ctx.run_subprocess(argv, timeout_s=timeout_s)

        return run

    def _fence(self, ctx: JobContext) -> None:
        check_attempt_fence(
            ctx.db.connection(),
            job_id=ctx.job.id,
            attempt_id=ctx.attempt.id,
            input_snapshot_hash=ctx.job.input_snapshot_hash,
        )

    def _source_file(self, ctx: JobContext, pin_id: str, sha: str) -> Path:
        artifact = get_artifact(ctx.db.connection(), pin_id)
        if artifact is None or artifact.status != ArtifactStatus.ready:
            raise ArtifactMissing("The pinned source file is missing")
        try:
            path = resolve_existing_project_file(ctx.project_root, artifact.path)
        except FrameFlowError as exc:
            raise ArtifactMissing("The pinned source file is missing") from exc
        if artifact.sha256 != sha or sha256_file(path) != sha:
            raise SourceHashMismatch()
        return path

    # --- freeze ---------------------------------------------------------------

    def _resolve(self, ctx: JobContext, request: SeparateJobInput) -> SeparateJobInput:
        """Outside any write transaction: pin source, streams and model generation."""
        conn = ctx.db.connection()
        source = get_source_video(conn, request.source_video_id)
        if source is None:
            raise NotFound("Source not found")
        require_downloaded(source)
        pin = source_pin(conn, source)
        _, ffprobe = require_ffmpeg(self.tools)
        path = self._source_file(ctx, pin.artifact_id, pin.sha256)
        probe = self.probe(ffprobe, path, run=self._run(ctx))
        duration = source.duration_ms or probe.duration_ms
        common: dict[str, object] = {
            **request.model_dump(),
            "source_hash": source.source_hash,
            "source_artifact": pin,
            "source_duration_ms": duration,
            "resolved": True,
        }
        if not probe.audio:
            return SeparateJobInput.model_validate({**common, "has_audio": False})
        music = None
        if request.music_stream_index is not None:
            music = next(
                (a for a in probe.audio if a.audio_index == request.music_stream_index), None
            )
            if music is None:
                raise NotFound("The requested music track does not exist")
        elif request.model_id is None:
            music = find_music_track(probe)
        dialogue = select_dialogue_stream(
            probe, exclude_audio_index=music.audio_index if music else None
        )
        reference = dialogue or music
        assert reference is not None
        rate = reference.sample_rate or 48000
        frames = round(duration * rate / 1000)
        values: dict[str, object] = {
            **common,
            "sample_rate": rate,
            "frames": frames,
            "dialogue_audio_index": dialogue.audio_index if dialogue else None,
            "dialogue_source_start_ms": dialogue.source_start_ms if dialogue else 0,
        }
        if music is not None:
            values["music_stream_index"] = music.audio_index
            values["music_source_start_ms"] = music.source_start_ms
            return SeparateJobInput.model_validate(values)
        model_id = request.model_id or self.registry.default_model_id("separation")
        if model_id is None:
            raise ModelNotInstalled(model_id="separation", status="not_installed")
        values["model"] = self.registry.pin(model_id)
        values["model_id"] = model_id
        return SeparateJobInput.model_validate(values)

    def _load(self, ctx: JobContext) -> SeparateInputEnvelope:
        stored = get_job_input(ctx.db.connection(), ctx.job.id)
        if stored is None:
            raise NotFound("The separation job has no input")
        if "resolved_input" in stored:
            return SeparateInputEnvelope.model_validate(stored)
        request = SeparateRequest.model_validate(stored).request
        resolved = self._resolve(ctx, request)
        envelope = SeparateInputEnvelope.of(resolved)
        with ctx.db.transaction() as tx:
            check_attempt_fence(
                tx.conn,
                job_id=ctx.job.id,
                attempt_id=ctx.attempt.id,
                input_snapshot_hash=ctx.job.input_snapshot_hash,
            )
            source = get_source_video(tx.conn, request.source_video_id)
            if source is None or source.source_hash != resolved.source_hash:
                raise SourceHashMismatch()
            if source_pin(tx.conn, source) != resolved.source_artifact:
                raise SourceHashMismatch()
            set_job_input(tx, ctx.job.id, envelope.model_dump(mode="json"))
        return envelope

    # --- run ------------------------------------------------------------------

    def __call__(self, ctx: JobContext) -> HandlerOutcome:
        try:
            envelope = self._load(ctx)
        except AttemptFenceRejected:
            return HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
        except FrameFlowError as exc:
            return HandlerOutcome("failed", exc.code)
        if envelope.promotion_outcome is not None:
            return self._prior(ctx, envelope)
        inp = envelope.resolved_input
        if not inp.has_audio:
            if inp.policy == SeparationPolicy.required:
                return HandlerOutcome("failed", ErrorCode.NO_AUDIO_STREAM)
            ctx.progress(1.0, "skipped_no_audio")
            return self._promote(ctx, envelope, vocals=None, background=None)
        try:
            # A model separation takes heavy-model memory exclusively (evicts F5, unloads Ollama).
            with heavy_model_scope("separation", inp.music_stream_index is None):
                vocals, background = self._separate(ctx, inp)
        except FrameFlowError as exc:
            return HandlerOutcome("failed", exc.code)
        return self._promote(ctx, envelope, vocals=vocals, background=background)

    def _prior(self, ctx: JobContext, envelope: SeparateInputEnvelope) -> HandlerOutcome:
        assert envelope.promotion_outcome is not None
        conn = ctx.db.connection()
        for artifact_id in envelope.result_artifact_ids:
            artifact = get_artifact(conn, artifact_id)
            if artifact is None or artifact.status != ArtifactStatus.ready:
                return HandlerOutcome("failed", ErrorCode.ARTIFACT_MISSING)
            try:  # the registered file itself must still be there and intact
                path = resolve_existing_project_file(ctx.project_root, artifact.path)
                intact = sha256_file(path) == artifact.sha256
            except (FrameFlowError, OSError):
                intact = False
            if not intact:
                return HandlerOutcome("failed", ErrorCode.ARTIFACT_MISSING)
        return _outcome_from(envelope.promotion_outcome)

    def _separate(self, ctx: JobContext, inp: SeparateJobInput) -> tuple[Path | None, Path]:
        ffmpeg, _ = require_ffmpeg(self.tools)
        assert inp.source_artifact is not None and inp.sample_rate and inp.frames is not None
        source = self._source_file(ctx, inp.source_artifact.artifact_id, inp.source_artifact.sha256)
        run = self._run(ctx)
        out_dir = ctx.work_dir / "separation"
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        rate, frames = inp.sample_rate, inp.frames
        if inp.music_stream_index is not None:  # existing music track: no model
            raw = extract_wav(
                ffmpeg,
                run,
                source,
                out_dir / "music_raw.wav",
                audio_index=inp.music_stream_index,
                sample_rate=rate,
                channels=None,
                source_start_ms=inp.music_source_start_ms,
                source_duration_ms=inp.source_duration_ms,
            )
            ctx.progress(0.8, "Music track extracted")
            background = out_dir / "background.wav"
            normalize_wav(ffmpeg, run, raw, background, sample_rate=rate, frames=frames)
            raw.unlink()
            return None, background
        assert inp.model is not None and inp.dialogue_audio_index is not None
        spec = self.registry.get_spec(inp.model.model_id)
        backend = self.backends.load_separation(spec, self.registry.require_pinned(inp.model))
        dialogue_index = inp.dialogue_audio_index

        def dialogue_wav(channels: int | None) -> Path:
            return extract_wav(
                ffmpeg,
                run,
                source,
                out_dir / "input.wav",
                audio_index=dialogue_index,
                sample_rate=rate,
                channels=channels,
                source_start_ms=inp.dialogue_source_start_ms,
                source_duration_ms=inp.source_duration_ms,
            )

        # Mono and stereo pass through unchanged (the adapter duplicates mono at unity
        # gain); wider layouts are downmixed by FFmpeg to the model's two channels.
        mix = dialogue_wav(None)
        if wav_info(mix).channels > 2:
            mix = dialogue_wav(2)
        ctx.progress(0.1, "Audio prepared")
        stems = backend.separate(
            mix,
            out_dir / "raw",
            cancel=ctx.cancel,
            progress=lambda f: ctx.progress(0.1 + 0.8 * min(1.0, max(0.0, f)), "Separating"),
        )
        result: dict[str, Path] = {}
        for name, stem in (("vocals", stems.vocals), ("background", stems.background)):
            info = wav_info(stem)
            if info.frames * rate / info.sample_rate < STEM_MIN_RATIO * frames:
                raise SeparationOutputInvalid()
            dest = out_dir / f"{name}.wav"
            normalize_wav(ffmpeg, run, stem, dest, sample_rate=rate, frames=frames)
            result[name] = dest
        shutil.rmtree(out_dir / "raw", ignore_errors=True)
        mix.unlink(missing_ok=True)
        return result["vocals"], result["background"]

    # --- promotion ------------------------------------------------------------

    def _artifact(
        self, ctx: JobContext, envelope: SeparateInputEnvelope, kind: ArtifactKind, path: Path
    ) -> Artifact:
        rel = path.relative_to(ctx.project_root).as_posix()
        return Artifact(
            id=new_id(),
            project_id=ctx.job.project_id or "",
            source_video_id=envelope.resolved_input.source_video_id,
            kind=kind,
            path=rel,
            sha256=sha256_file(path),
            size_bytes=path.stat().st_size,
            producer_step="separate",
            producer_config_hash=envelope.resolved_input_hash,
            created_at=format_utc(ctx.db.clock.now()),
        )

    def _promote(
        self,
        ctx: JobContext,
        envelope: SeparateInputEnvelope,
        *,
        vocals: Path | None,
        background: Path | None,
    ) -> HandlerOutcome:
        inp = envelope.resolved_input
        artifacts: list[Artifact] = []
        vocals_art = background_art = None
        if background is not None:  # hash outside the transaction
            background_art = self._artifact(ctx, envelope, ArtifactKind.background, background)
            artifacts.append(background_art)
        if vocals is not None:
            vocals_art = self._artifact(ctx, envelope, ArtifactKind.vocals, vocals)
            artifacts.append(vocals_art)
        ctx.cancel.raise_if_cancelled()
        with ctx.db.transaction() as tx:
            for artifact in artifacts:
                insert_artifact(tx, artifact)  # kept as cache even when fenced
            try:
                self._fence(ctx)
            except AttemptFenceRejected:
                return HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
            stored = get_job_input(tx.conn, ctx.job.id)
            current = SeparateInputEnvelope.model_validate(stored)
            if current.promotion_outcome is not None:
                return _outcome_from(current.promotion_outcome)
            source = get_source_video(tx.conn, inp.source_video_id)
            if (
                source is None
                or source.source_hash != inp.source_hash
                or source_pin(tx.conn, source) != inp.source_artifact
            ):
                return HandlerOutcome("failed", ErrorCode.SOURCE_HASH_MISMATCH)
            if background_art is not None:
                update_source_video(
                    tx,
                    source.id,
                    separation_artifact_ids=SeparationArtifacts(
                        vocals_artifact_id=vocals_art.id if vocals_art else None,
                        background_artifact_id=background_art.id,
                    ),
                )
                outcome = HandlerOutcome("completed", output_artifact_id=background_art.id)
            else:
                outcome = HandlerOutcome("completed")
            set_job_input(
                tx,
                ctx.job.id,
                current.model_copy(
                    update={
                        "promotion_outcome": _outcome_json(outcome),
                        "result_artifact_ids": [a.id for a in artifacts],
                    }
                ).model_dump(mode="json"),
            )
        ctx.progress(1.0, "Separation finished")
        return outcome
