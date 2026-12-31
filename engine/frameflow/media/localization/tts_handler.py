"""tts job handler: raw/fitted voice caches, optional shortening, fenced promotion, track.

Raw provider audio is cached by (text, voice, provider config); fitted audio by (raw hash,
slot timing, borrow limit, fitting options); the assembled track by
``voice_track_config_hash``. Results are recorded only behind the attempt fence and a
segment content-hash check; otherwise they stay as cache artifacts. Overflow is reported
(segment needs_review, render blocked), never truncated.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from frameflow.db.connection import Transaction
from frameflow.db.editor_revision import attach_segment_result
from frameflow.db.repositories.artifacts import (
    get_artifact_for_project,
    insert_artifact,
    mark_artifacts_stale,
)
from frameflow.db.repositories.localization import (
    find_ready_artifact,
    find_voice_artifact,
    get_effective_provider_config,
    get_localization_promotion,
    get_localization_run,
    get_or_create_localization_run,
    get_translation_cache,
    put_localization_promotion,
    put_translation_cache,
    segment_is_current,
)
from frameflow.db.repositories.render_specs import name_region_ids, voice_view
from frameflow.db.repositories.segments import get_segment, list_active_segments
from frameflow.db.repositories.voice import (
    insert_voice_artifact,
    list_voice_artifacts,
    set_voice_artifact_status,
)
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale, record_voice_track
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.enums import (
    ArtifactKind,
    ReviewStatus,
    TranslationStatus,
    VoiceArtifactStatus,
)
from frameflow.domain.hashing import sha256_file
from frameflow.domain.localization import ProviderConfig, ProviderRole, effective_model
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.segment import Segment, SegmentResultUpdate
from frameflow.domain.types import new_id
from frameflow.domain.voice_engine import VoiceEngine, is_clone_adapter
from frameflow.domain.voice_track import voice_track_config_hash
from frameflow.errors import (
    ArtifactMissing,
    DependenciesStale,
    ErrorCode,
    FrameFlowError,
    LocalModelMissing,
    LocalProviderUnavailable,
    MediaTranscodeFailed,
    SpendCapReached,
    SpendLimitUnset,
    SpendPriceUnknown,
)
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.media.localization.budget import count_syllables, shortened_target_syllables
from frameflow.media.localization.common import (
    config_identity,
    current_config_identity,
    fence,
    load_job_input,
    load_source,
    outcome_from,
    outcome_json,
    stale_outcome,
)
from frameflow.media.localization.fitting import (
    FitPlan,
    borrow_limit_for,
    fit_key,
    plan_fit,
    raw_tts_key,
)
from frameflow.media.localization.translate_handler import (
    build_pinned_translator,
    release_pinned,
)
from frameflow.media.localization.translation import (
    build_shorten_request,
    validate_translation_response,
)
from frameflow.media.localization.voice_deps import (
    FIT_STEP,
    RAW_STEP,
    TRACK_STEP,
    check_voice_dependencies,
    source_duration_ms,
)
from frameflow.media.localization.voice_engine import effective_localization_settings
from frameflow.media.localization.wav import (
    TrackEntry,
    assemble_voice_track,
    is_canonical,
    read_wav_info,
    wav_duration_ms,
    write_fitted,
)
from frameflow.media.tts_local.identity import synthesis_identity
from frameflow.providers.base import (
    ReferenceVoice,
    TranslationRequest,
    Translator,
    TTSProvider,
    TTSRequest,
)
from frameflow.providers.errors import (
    ProviderNotConfigured,
    ProviderOutcomeUnknown,
    ProviderResponseInvalid,
)
from frameflow.providers.ledger import (
    ProviderCallSpec,
    idempotency_key_for,
    provider_response_commit,
    record_provider_failure,
    record_provider_success,
    run_provider_call,
)
from frameflow.providers.local import run_local_call
from frameflow.providers.runtime import (
    adapter_spec_for,
    build_tts_for_config,
    current_localization_runtime,
    is_local_config,
)
from frameflow.security.paths import resolve_existing_project_file

PROMOTION_KEY = "tts:complete"
SPEND_REFUSALS = (SpendCapReached, SpendPriceUnknown, SpendLimitUnset)
log = logging.getLogger(__name__)


class _Stop(Exception):
    """Ends the run early with a waiting_review outcome."""

    def __init__(self, outcome: HandlerOutcome) -> None:
        super().__init__(outcome.error_code)
        self.outcome = outcome


@dataclass(frozen=True)
class TtsRun:
    source_video_id: str
    active_extraction_id: str
    settings: LocalizationSettings
    voice_config: ProviderConfig
    translation_config: ProviderConfig | None
    synth_ids: frozenset[str]
    synth_hashes: dict[str, str]
    skipped_ids: list[str]
    # Local daemon translation used for shortening: the frozen weights digest (else None).
    translation_digest: str | None = None


# --- freezing and dependency checks -------------------------------------------------------


def _resolve(ctx: JobContext) -> dict[str, object]:
    conn = ctx.db.connection()
    inp = load_job_input(ctx)
    source = load_source(conn, inp.source_video_id)
    settings = effective_localization_settings(conn, source, engine=inp.voice_engine)
    if settings is None:
        raise ProviderNotConfigured(provider_id="", reason="no_settings")
    voice_config = get_effective_provider_config(conn, settings.voice.provider, ProviderRole.tts)
    if voice_config is None:
        raise ProviderNotConfigured(provider_id=settings.voice.provider, reason="unknown_provider")
    adapter_spec_for(voice_config, ProviderRole.tts)
    translation_config = get_effective_provider_config(
        conn, settings.translation_profile.provider, ProviderRole.translation
    )
    translation_digest = (
        _shortening_digest(translation_config, settings) if translation_config is not None else None
    )
    if source.active_extraction_id is None:
        raise DependenciesStale(
            "The source has no active segments", details={"affected_ids": [source.id]}
        )
    # Character name cards are shown translated, never voiced.
    active = voice_view(conn, source.id, list_active_segments(conn, source.active_extraction_id))
    names = name_region_ids(conn, source.id)
    by_id = {s.id: s for s in active}
    skipped: list[str] = []
    synth: list[dict[str, str]] = []
    if inp.scope == "auto":
        synth = [
            {"segment_id": s.id, "content_hash": s.content_hash}
            for s in active
            if s.voice_enabled and s.translated_text is not None
        ]
    else:
        for ref in inp.segment_refs:
            seg = by_id.get(ref.segment_id)
            if seg is not None and seg.content_hash == ref.content_hash and (seg.region_id or "") not in names:
                synth.append({"segment_id": seg.id, "content_hash": seg.content_hash})
            else:
                skipped.append(ref.segment_id)
    return {
        "kind": "tts",
        "source_video_id": source.id,
        "active_extraction_id": source.active_extraction_id,
        "settings": settings.model_dump(mode="json"),
        "voice_config": voice_config.model_dump(mode="json"),
        "translation_config": translation_config.model_dump(mode="json")
        if translation_config
        else None,
        "synth_ids": synth,
        "skipped_ids": skipped,
        "translation_digest": translation_digest,
        # Recorded for audit; keys recompute it from the frozen settings and static catalog.
        "synthesis_identity": synthesis_identity(voice_config, settings.voice),
    }


def _shortening_digest(config: ProviderConfig, settings: LocalizationSettings) -> str | None:
    """Freeze a daemon model's digest for shortening; an unreachable daemon skips shortening."""
    if not settings.fitting.auto_shorten:
        return None
    try:
        spec = adapter_spec_for(config, ProviderRole.translation)
    except ProviderNotConfigured:
        return None
    if spec.model_digest is None:
        return None
    model = effective_model(settings.translation_profile.model, config.model) or ""
    try:
        return spec.model_digest(config, model)
    except (LocalProviderUnavailable, LocalModelMissing):
        return None


def _freeze(ctx: JobContext) -> TtsRun:
    stored = get_localization_run(ctx.db.connection(), ctx.job.id)
    if stored is None:
        resolved = _resolve(ctx)
        with ctx.db.transaction() as tx:
            fence(ctx, tx.conn)
            stored = get_or_create_localization_run(tx, job_id=ctx.job.id, resolved=resolved)
    data: dict[str, Any] = dict(stored)
    tc = data["translation_config"]
    return TtsRun(
        source_video_id=data["source_video_id"],
        active_extraction_id=data["active_extraction_id"],
        settings=LocalizationSettings.model_validate_json(json.dumps(data["settings"])),
        voice_config=ProviderConfig.model_validate_json(json.dumps(data["voice_config"])),
        translation_config=ProviderConfig.model_validate_json(json.dumps(tc)) if tc else None,
        synth_ids=frozenset(
            t if isinstance(t, str) else t["segment_id"] for t in data["synth_ids"]
        ),
        # Checkpoints written before content hashes were frozen hold bare IDs: without a
        # frozen hash nothing is authorized for paid synthesis (cached audio still refits).
        synth_hashes={
            t["segment_id"]: t["content_hash"] for t in data["synth_ids"] if isinstance(t, dict)
        },
        skipped_ids=list(data["skipped_ids"]),
        translation_digest=data.get("translation_digest"),
    )


def _settings_unchanged(conn: sqlite3.Connection, run: TtsRun) -> bool:
    source = load_source(conn, run.source_video_id)
    settings = effective_localization_settings(
        conn, source, engine=VoiceEngine(run.voice_config.adapter.removesuffix("_local"))
        if is_clone_adapter(run.voice_config.adapter) else None,
    )
    if settings != run.settings:
        return False
    if source.active_extraction_id != run.active_extraction_id:
        return False
    if current_config_identity(conn, run.voice_config.provider_id) != config_identity(
        run.voice_config
    ):
        return False
    tc = run.translation_config
    return tc is None or current_config_identity(conn, tc.provider_id) == config_identity(tc)


def _current(conn: sqlite3.Connection, run: TtsRun, seg: Segment) -> bool:
    return _settings_unchanged(conn, run) and segment_is_current(conn, seg.id, seg.content_hash)


# --- handler ------------------------------------------------------------------------------


class _TtsJob:
    def __init__(self, ctx: JobContext, run: TtsRun) -> None:
        self.ctx = ctx
        self.run = run
        self.db = ctx.db
        self.audio = current_localization_runtime().audio
        self.tts: TTSProvider | None = None
        self.translator: Translator | None = None
        self.deferred_shortening: list[tuple[int, int, int]] = []
        assert ctx.job.project_id is not None
        self.project_id = ctx.job.project_id

    # file helpers --------------------------------------------------------------------

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.ctx.project_root).as_posix()

    def _usable(self, artifact: Artifact | None) -> Path | None:
        """Path of a ready artifact whose file is present with the recorded size."""
        if artifact is None:
            return None
        try:
            path = resolve_existing_project_file(self.ctx.project_root, artifact.path)
            if path.stat().st_size == artifact.size_bytes:
                return path
        except (FrameFlowError, OSError):
            pass
        with self.db.transaction() as tx:
            mark_artifacts_stale(tx, [artifact.id])
        return None

    def _insert(
        self, tx: Transaction, path: Path, kind: ArtifactKind, step: str, key: str
    ) -> Artifact:
        data_hash = sha256_file(path)
        return insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=self.project_id,
                source_video_id=self.run.source_video_id,
                kind=kind,
                path=self._rel(path),
                sha256=data_hash,
                size_bytes=path.stat().st_size,
                producer_step=step,
                producer_config_hash=key,
                created_at=tx.now_iso,
            ),
        )

    def _subprocess(self, argv: list[str]) -> Any:
        return self.ctx.run_subprocess(argv)

    # provider calls ------------------------------------------------------------------

    def _guarded[T](self, fn: Callable[[], T]) -> T:
        try:
            return fn()
        except ProviderOutcomeUnknown:
            raise _Stop(
                HandlerOutcome("waiting_review", ErrorCode.PROVIDER_OUTCOME_UNKNOWN)
            ) from None
        except SPEND_REFUSALS as exc:
            raise _Stop(HandlerOutcome("waiting_review", exc.code)) from None

    def raw_for(self, seg: Segment, text: str, *, synthesize: bool) -> tuple[str, Artifact | None]:
        """(raw_key, ready raw artifact) for this text; synthesizes when allowed and missing."""
        rk = raw_tts_key(text=text, config=self.run.voice_config, voice=self.run.settings.voice)
        cached = find_ready_artifact(
            self.db.connection(), self.project_id, producer_step=RAW_STEP, producer_config_hash=rk
        )
        if self._usable(cached) is not None:
            return rk, cached
        if not synthesize:
            return rk, None
        return rk, self._guarded(lambda: self._synthesize(seg, text, rk))

    def _synthesize(self, seg: Segment, text: str, rk: str) -> Artifact:
        if self.tts is None:
            self.audio.ensure_available()
            self.tts = build_tts_for_config(self.run.voice_config)
        tts = self.tts
        request = TTSRequest(
            provider_id=self.run.voice_config.provider_id,
            adapter=self.run.voice_config.adapter,
            model=effective_model(self.run.settings.voice.model, self.run.voice_config.model),
            options=dict(self.run.voice_config.options),
            voice_id=self.run.settings.voice.voice_id,
            text=text,
            reference=self._reference(),
        )
        if is_local_config(self.run.voice_config):
            return self._synthesize_local(seg, request, rk, tts)
        key = (
            idempotency_key_for(self.ctx.job.id, rk)
            if tts.capabilities.supports_idempotency_key
            else None
        )

        def pre_send(tx: Transaction) -> None:
            if not _current(tx.conn, self.run, seg):
                raise DependenciesStale("Voice inputs changed before sending")

        call = run_provider_call(
            self.db,
            attempt_id=self.ctx.attempt.id,
            spec=ProviderCallSpec(
                provider_id=self.run.voice_config.provider_id,
                operation="tts",
                segment_id=seg.id,
                request_hash=rk,
                billing_units=tts.billing_units(request),
                idempotency_key=key,
            ),
            send=lambda: tts.synthesize(request, idempotency_key=key),
            pre_send_validate=pre_send,
        )
        with provider_response_commit(self.db, call):
            directory = self.ctx.work_dir / "voice" / seg.id / rk
            directory.mkdir(parents=True, exist_ok=True)
            provider_path = directory / f"{call.request.id}.provider.{call.value.container}"
            provider_path.write_bytes(call.value.data)
            raw_path = directory / f"{call.request.id}.raw.wav"
            try:
                self.audio.normalize(provider_path, raw_path, run=self._subprocess)
                info = read_wav_info(raw_path)
                if not is_canonical(info) or info.frames == 0:
                    raise ValueError("not canonical")
            except (ValueError, MediaTranscodeFailed):
                record_provider_failure(self.db, call.request.id)
                raise ProviderResponseInvalid(
                    ErrorCode.TTS_AUDIO_INVALID, reason="not_audio"
                ) from None
            with self.db.transaction() as tx:
                artifact = self._insert(tx, raw_path, ArtifactKind.voice, RAW_STEP, rk)
                record_provider_success(
                    tx,
                    call.request.id,
                    response_artifact_id=artifact.id,
                    response_hash=call.value.body_sha256,
                )
        return artifact

    def _reference(self) -> ReferenceVoice | None:
        """The source's frozen project reference voice (never the preset library)."""
        voice = self.run.settings.voice
        if voice.reference_artifact_id is None:
            return None
        assert voice.reference_sha256 is not None and voice.reference_text is not None
        artifact = get_artifact_for_project(
            self.db.connection(), voice.reference_artifact_id, self.project_id
        )
        if (
            artifact is None
            or artifact.kind != ArtifactKind.voice_reference
            or artifact.sha256 != voice.reference_sha256
        ):
            raise ArtifactMissing("The source's reference voice is missing")
        path = resolve_existing_project_file(self.ctx.project_root, artifact.path)
        return ReferenceVoice(
            path=str(path), sha256=voice.reference_sha256, transcript=voice.reference_text
        )

    def _synthesize_local(
        self, seg: Segment, request: TTSRequest, rk: str, tts: TTSProvider
    ) -> Artifact:
        """Local voice: fence + currency gate, cancellable synthesis, no ledger, no spend."""

        def pre_check(tx: Transaction) -> None:
            if not _current(tx.conn, self.run, seg):
                raise DependenciesStale("Voice inputs changed before synthesis")

        audio = run_local_call(
            self.ctx,
            pre_check=pre_check,
            call=lambda: tts.synthesize(request, idempotency_key=None, cancel=self.ctx.cancel),
        )
        directory = self.ctx.work_dir / "voice" / seg.id / rk
        directory.mkdir(parents=True, exist_ok=True)
        stem = new_id()
        provider_path = directory / f"{stem}.local.{audio.container}"
        provider_path.write_bytes(audio.data)
        raw_path = directory / f"{stem}.raw.wav"
        try:
            self.audio.normalize(provider_path, raw_path, run=self._subprocess)
            info = read_wav_info(raw_path)
            if not is_canonical(info) or info.frames == 0:
                raise ValueError("not canonical")
        except (ValueError, MediaTranscodeFailed):
            raise ProviderResponseInvalid(ErrorCode.TTS_AUDIO_INVALID, reason="not_audio") from None
        with self.db.transaction() as tx:
            return self._insert(tx, raw_path, ArtifactKind.voice, RAW_STEP, rk)

    def may_shorten(self, tc: ProviderConfig) -> bool:
        """Shortening never escalates a free local voice job to a paid call (C1), and a local
        daemon model is only used under its frozen digest."""
        translation_local = is_local_config(tc)
        if is_local_config(self.run.voice_config) and not translation_local:
            return False
        try:
            spec = adapter_spec_for(tc, ProviderRole.translation)
        except ProviderNotConfigured:
            return False
        return spec.model_digest is None or self.run.translation_digest is not None

    def shorten_current(
        self, conn: sqlite3.Connection, seg: Segment, text: str, target: int, expected_hash: str
    ) -> bool:
        """Full shortening request rebuilt from current state still has the expected hash."""
        tc = self.run.translation_config
        if tc is None or not _current(conn, self.run, seg):
            return False
        active = list_active_segments(conn, self.run.active_extraction_id)
        if not any(s.id == seg.id for s in active):
            return False
        current = build_shorten_request(
            active,
            seg,
            current_translation=text,
            target=target,
            config=tc,
            profile=self.run.settings.translation_profile,
            model_digest=self.run.translation_digest,
        )
        return current.request_hash() == expected_hash

    def shorten(
        self, active: list[Segment], seg: Segment, text: str, target: int
    ) -> tuple[str, str] | None:
        """(shortened text, shortening request hash) or None when shortening is unavailable."""
        tc = self.run.translation_config
        if tc is None or not self.may_shorten(tc):
            return None
        request = build_shorten_request(
            active,
            seg,
            current_translation=text,
            target=target,
            config=tc,
            profile=self.run.settings.translation_profile,
            model_digest=self.run.translation_digest,
        )
        request_hash = request.request_hash()
        cached = get_translation_cache(self.db.connection(), request_hash)
        if seg.id in cached:
            return cached[seg.id], request_hash
        short = self._guarded(lambda: self._shorten_call(seg, request, tc, text, target))
        return short, request_hash

    def _shorten_call(
        self,
        seg: Segment,
        request: TranslationRequest,
        tc: ProviderConfig,
        text: str,
        target: int,
    ) -> str:
        if self.translator is None:
            self.translator = build_pinned_translator(
                self.ctx,
                tc,
                effective_model(self.run.settings.translation_profile.model, tc.model),
                self.run.translation_digest,
            )
        translator = self.translator
        request_hash = request.request_hash()
        if is_local_config(tc):
            return self._shorten_local(seg, request, translator, text, target)
        key = (
            idempotency_key_for(self.ctx.job.id, request_hash)
            if translator.capabilities.supports_idempotency_key
            else None
        )

        def pre_send(tx: Transaction) -> None:
            if not self.shorten_current(tx.conn, seg, text, target, request_hash):
                raise DependenciesStale("Shortening inputs changed before sending")

        call = run_provider_call(
            self.db,
            attempt_id=self.ctx.attempt.id,
            spec=ProviderCallSpec(
                provider_id=tc.provider_id,
                operation="translate_shorten",
                segment_id=seg.id,
                request_hash=request_hash,
                billing_units=translator.billing_units(request),
                idempotency_key=key,
            ),
            send=lambda: translator.translate(request, idempotency_key=key),
            pre_send_validate=pre_send,
        )
        with provider_response_commit(self.db, call):
            try:
                results = validate_translation_response(request, call.value.items)
            except ProviderResponseInvalid:
                record_provider_failure(self.db, call.request.id)
                raise
            with self.db.transaction() as tx:
                record_provider_success(
                    tx,
                    call.request.id,
                    response_artifact_id=None,
                    response_hash=call.value.body_sha256,
                )
                put_translation_cache(
                    tx, request_hash, results, provider_request_id=call.request.id, artifact_id=None
                )
        return results[seg.id]

    def _shorten_local(
        self,
        seg: Segment,
        request: TranslationRequest,
        translator: Translator,
        text: str,
        target: int,
    ) -> str:
        request_hash = request.request_hash()

        def pre_check(tx: Transaction) -> None:
            if not self.shorten_current(tx.conn, seg, text, target, request_hash):
                raise DependenciesStale("Shortening inputs changed before sending")

        response = run_local_call(
            self.ctx,
            pre_check=pre_check,
            call=lambda: translator.translate(request, idempotency_key=None),
        )
        results = validate_translation_response(request, response.items)
        with self.db.transaction() as tx:
            put_translation_cache(
                tx, request_hash, results, provider_request_id=None, artifact_id=None
            )
        return results[seg.id]

    # fitting -------------------------------------------------------------------------

    def fitted_for(self, seg: Segment, raw: Artifact, plan: FitPlan, fk: str) -> Artifact:
        cached = find_ready_artifact(
            self.db.connection(), self.project_id, producer_step=FIT_STEP, producer_config_hash=fk
        )
        if self._usable(cached) is not None:
            assert cached is not None
            return cached
        raw_path = resolve_existing_project_file(self.ctx.project_root, raw.path)
        directory = self.ctx.work_dir / "voice" / seg.id / fk
        directory.mkdir(parents=True, exist_ok=True)
        source = raw_path
        if abs(plan.speed - 1.0) > 1e-9:
            self.audio.ensure_available()
            source = directory / f"{self.ctx.attempt.id}.stretched.wav"
            self.audio.time_stretch(raw_path, source, plan.speed, run=self._subprocess)
        out = directory / f"{self.ctx.attempt.id}.wav"
        write_fitted(source, out, target_ms=plan.voice_end_ms - plan.voice_start_ms)
        with self.db.transaction() as tx:
            return self._insert(tx, out, ArtifactKind.voice, FIT_STEP, fk)

    def record_voice(
        self,
        seg: Segment,
        *,
        rk: str,
        fk: str,
        plan: FitPlan,
        artifact: Artifact,
        attach: SegmentResultUpdate | None = None,
        attach_check: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> Segment | None:
        """Fenced: insert the VoiceArtifact (and an optional attachment) if seg is current."""
        status = (
            VoiceArtifactStatus.failed if plan.kind == "overflow" else VoiceArtifactStatus.ready
        )
        with self.db.transaction() as tx:
            fence(self.ctx, tx.conn)
            if not _current(tx.conn, self.run, seg):
                return None
            if attach_check is not None and not attach_check(tx.conn):
                return None
            current = seg
            if attach is not None:
                prior = [
                    v.id
                    for v in list_voice_artifacts(tx.conn, [seg.id])
                    if v.status != VoiceArtifactStatus.stale
                ]
                attach_segment_result(
                    tx, segment_id=seg.id, expected_content_hash=seg.content_hash, update=attach
                )
                set_voice_artifact_status(tx, prior, VoiceArtifactStatus.stale)
                mark_voice_track_stale(tx, self.run.source_video_id)
                updated = get_segment(tx.conn, seg.id)
                assert updated is not None
                current = updated
            existing = find_voice_artifact(
                tx.conn, segment_id=seg.id, input_hash=rk, config_hash=fk
            )
            if existing is None or existing.status != status or existing.artifact_id != artifact.id:
                if existing is not None and existing.status != VoiceArtifactStatus.stale:
                    set_voice_artifact_status(tx, [existing.id], VoiceArtifactStatus.stale)
                insert_voice_artifact(
                    tx,
                    VoiceArtifact(
                        id=new_id(),
                        segment_id=seg.id,
                        artifact_id=artifact.id,
                        provider=self.run.voice_config.provider_id,
                        model=effective_model(
                            self.run.settings.voice.model, self.run.voice_config.model
                        )
                        or "default",
                        voice=self.run.settings.voice.voice_id,
                        input_hash=rk,
                        config_hash=fk,
                        path=artifact.path,
                        duration_ms=plan.voice_end_ms - plan.voice_start_ms,
                        status=status,
                        created_at=tx.now_iso,
                        overflow_ms=plan.overflow_ms,
                        fit=plan.as_dict(),
                    ),
                )
            if plan.kind == "overflow" and current.review_status != ReviewStatus.needs_review:
                attach_segment_result(
                    tx,
                    segment_id=seg.id,
                    expected_content_hash=current.content_hash,
                    update=SegmentResultUpdate(review_status=ReviewStatus.needs_review),
                )
        return current

    # main ----------------------------------------------------------------------------

    def segment(
        self,
        active: list[Segment],
        index: int,
        duration: int,
        missing: list[str],
        overflow: list[str],
    ) -> None:
        seg = active[index]
        text = seg.translated_text
        if text is None:
            missing.append(seg.id)
            return
        # Paid synthesis only for content frozen into this job; an edited segment may still be
        # served from cache (e.g. this job's own shortening on a retry) but never synthesized.
        in_scope = self.run.synth_hashes.get(seg.id) == seg.content_hash
        options = self.run.settings.fitting
        try:
            rk, raw = self.raw_for(seg, text, synthesize=in_scope)
        except DependenciesStale:
            missing.append(seg.id)
            return
        if raw is None:
            missing.append(seg.id)
            return
        raw_path = resolve_existing_project_file(self.ctx.project_root, raw.path)
        raw_ms = wav_duration_ms(read_wav_info(raw_path))
        nxt = active[index + 1].start_ms if index + 1 < len(active) else None
        limit = borrow_limit_for(seg.end_ms, nxt, duration)
        plan = plan_fit(
            raw_ms=raw_ms,
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            borrow_limit_ms=limit,
            options=options,
        )
        if plan.kind == "overflow" and options.auto_shorten and in_scope:
            if is_clone_adapter(self.run.voice_config.adapter):
                self.deferred_shortening.append((index, raw_ms, limit))
            elif self._try_shorten(active, seg, text, raw_ms, limit):
                return
        fk = fit_key(
            raw_sha256=raw.sha256,
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            borrow_limit_ms=limit,
            options=options,
        )
        artifact = raw if plan.kind == "overflow" else self.fitted_for(seg, raw, plan, fk)
        if self.record_voice(seg, rk=rk, fk=fk, plan=plan, artifact=artifact) is None:
            missing.append(seg.id)
        elif plan.kind == "overflow":
            overflow.append(seg.id)

    def _prepare_shortening(
        self, active: list[Segment], seg: Segment, text: str, raw_ms: int, limit: int
    ) -> tuple[str, str, int] | None:
        options = self.run.settings.fitting
        available = (limit if options.allow_gap_borrow else seg.end_ms) - seg.start_ms
        target = shortened_target_syllables(
            count_syllables(text), raw_ms, available, options.max_speed
        )
        try:
            shortened = self.shorten(active, seg, text, target)
            if shortened is None or shortened[0] == text:
                return None
            return shortened[0], shortened[1], target
        except DependenciesStale:
            return None
        except ProviderResponseInvalid as exc:
            if exc.code != ErrorCode.TRANSLATION_RESPONSE_INVALID:
                raise
            log.warning("Voice shortening returned an invalid response (%s)", exc.reason)
            return None

    def _try_shorten(
        self,
        active: list[Segment],
        seg: Segment,
        text: str,
        raw_ms: int,
        limit: int,
        prepared: tuple[str, str, int] | None = None,
    ) -> bool:
        """Attach fitting audio only while the full shortening request remains current."""
        options = self.run.settings.fitting
        prepared = prepared or self._prepare_shortening(active, seg, text, raw_ms, limit)
        if prepared is None:
            return False
        short, short_hash, target = prepared
        try:
            # Check before synthesis as well as at attachment; edits must not waste inference.
            if not self.shorten_current(self.db.connection(), seg, text, target, short_hash):
                return False
            rk, raw = self.raw_for(seg, short, synthesize=True)
        except DependenciesStale:
            return False
        if raw is None:
            return False
        raw_path = resolve_existing_project_file(self.ctx.project_root, raw.path)
        plan = plan_fit(
            raw_ms=wav_duration_ms(read_wav_info(raw_path)),
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            borrow_limit_ms=limit,
            options=options,
        )
        if plan.kind == "overflow":
            return False
        fk = fit_key(
            raw_sha256=raw.sha256,
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            borrow_limit_ms=limit,
            options=options,
        )
        fitted = self.fitted_for(seg, raw, plan, fk)
        updated = self.record_voice(
            seg,
            attach_check=lambda conn: self.shorten_current(conn, seg, text, target, short_hash),
            rk=rk,
            fk=fk,
            plan=plan,
            artifact=fitted,
            attach=SegmentResultUpdate(
                translated_text=short,
                translation_status=TranslationStatus.complete,
                review_status=ReviewStatus.needs_review,
            ),
        )
        return updated is not None

    def assemble(self, active: list[Segment], duration: int) -> HandlerOutcome:
        conn = self.db.connection()
        report = check_voice_dependencies(conn, self.run.source_video_id, engine=VoiceEngine(self.run.voice_config.adapter.removesuffix("_local")) if is_clone_adapter(self.run.voice_config.adapter) else None)
        if report.missing_segment_ids or report.overflow_segment_ids:
            return stale_outcome(report.missing_segment_ids + report.overflow_segment_ids)
        voices = list(report.voice_artifacts.values())
        h = voice_track_config_hash(active, voices)
        track = find_ready_artifact(
            conn, self.project_id, producer_step=TRACK_STEP, producer_config_hash=h
        )
        if self._usable(track) is None:
            entries = [
                TrackEntry(
                    s.start_ms,
                    resolve_existing_project_file(
                        self.ctx.project_root, report.voice_artifacts[s.id].path
                    ),
                )
                for s in active
                if s.voice_enabled
            ]
            out = self.ctx.work_dir / "voice-track.wav"
            assemble_voice_track(entries, duration_ms=duration, dst=out)
            with self.db.transaction() as tx:
                track = self._insert(tx, out, ArtifactKind.voice_track, TRACK_STEP, h)
        assert track is not None
        outcome = HandlerOutcome("completed", output_artifact_id=track.id)
        with self.db.transaction() as tx:
            fence(self.ctx, tx.conn)
            if not _settings_unchanged(tx.conn, self.run):
                return stale_outcome([])
            current = check_voice_dependencies(tx.conn, self.run.source_video_id, engine=VoiceEngine(self.run.voice_config.adapter.removesuffix("_local")) if is_clone_adapter(self.run.voice_config.adapter) else None)
            now_active = voice_view(tx.conn, self.run.source_video_id, list_active_segments(tx.conn, self.run.active_extraction_id))
            if (
                current.missing_segment_ids
                or current.overflow_segment_ids
                or voice_track_config_hash(now_active, list(current.voice_artifacts.values())) != h
            ):
                return stale_outcome(current.missing_segment_ids + current.overflow_segment_ids)
            record_voice_track(
                tx, self.run.source_video_id, track.id,
                voice_engine=VoiceEngine(self.run.voice_config.adapter.removesuffix("_local"))
                if is_clone_adapter(self.run.voice_config.adapter) else None,
            )
            put_localization_promotion(
                tx,
                job_id=self.ctx.job.id,
                result_key=PROMOTION_KEY,
                outcome={**outcome_json(outcome), "track_hash": h},
            )
        return outcome


def handle_tts(ctx: JobContext) -> HandlerOutcome:
    conn = ctx.db.connection()
    promoted = get_localization_promotion(conn, job_id=ctx.job.id, result_key=PROMOTION_KEY)
    if promoted is not None:
        previous = outcome_from(promoted)
        report = check_voice_dependencies(conn, load_job_input(ctx).source_video_id)
        if (
            report.ready
            and report.voice_track is not None
            and (report.voice_track.id == previous.output_artifact_id)
        ):
            return previous
        return stale_outcome(report.missing_segment_ids + report.overflow_segment_ids)
    run = _freeze(ctx)
    if not _settings_unchanged(conn, run):
        return stale_outcome([])
    job = _TtsJob(ctx, run)
    try:
        return _run_tts(ctx, run, job)
    finally:
        release_pinned(ctx, job.translator)


def _run_tts(ctx: JobContext, run: TtsRun, job: _TtsJob) -> HandlerOutcome:
    conn = ctx.db.connection()
    source = load_source(conn, run.source_video_id)
    active = voice_view(conn, run.source_video_id, list_active_segments(conn, run.active_extraction_id))
    duration = source_duration_ms(source.duration_ms, active)
    enabled = [i for i, s in enumerate(active) if s.voice_enabled]
    report = check_voice_dependencies(conn, run.source_video_id, engine=VoiceEngine(run.voice_config.adapter.removesuffix("_local")) if is_clone_adapter(run.voice_config.adapter) else None)
    by_id = {s.id: s for s in active}
    completed: set[str] = set()
    for segment_id, voice in report.voice_artifacts.items():
        ctx.cancel.raise_if_cancelled()
        seg = by_id[segment_id]
        assert seg.translated_text is not None
        _, raw = job.raw_for(seg, seg.translated_text, synthesize=False)
        artifact = get_artifact_for_project(conn, voice.artifact_id, job.project_id)
        if raw is not None and job._usable(artifact) is not None:
            completed.add(segment_id)
    pending = [i for i in enabled if active[i].id not in completed]
    missing: list[str] = []
    overflow: list[str] = []
    try:
        started = perf_counter()
        for n, index in enumerate(pending):
            ctx.cancel.raise_if_cancelled()
            done = len(completed) + n
            ctx.progress(
                done / max(1, len(enabled)) * 0.9,
                f"Generating voice · {done} / {len(enabled)} segments",
            )
            job.segment(active, index, duration, missing, overflow)
        log.info("TTS stage originals: %d segments in %.3f s", len(pending), perf_counter() - started)
        started = perf_counter()
        prepared = []
        for n, (index, raw_ms, limit) in enumerate(job.deferred_shortening):
            ctx.cancel.raise_if_cancelled()
            ctx.progress(
                0.9, f"Shortening voice text · {n + 1} / {len(job.deferred_shortening)} segments"
            )
            seg = active[index]
            assert seg.translated_text is not None
            result = job._prepare_shortening(active, seg, seg.translated_text, raw_ms, limit)
            if result is not None:
                prepared.append((index, raw_ms, limit, result))
        log.info("TTS stage shortening: %d candidates in %.3f s", len(job.deferred_shortening), perf_counter() - started)
        started = perf_counter()
        for n, (index, raw_ms, limit, result) in enumerate(prepared):
            ctx.cancel.raise_if_cancelled()
            ctx.progress(0.9, f"Generating shortened voice · {n + 1} / {len(prepared)} segments")
            seg = active[index]
            assert seg.translated_text is not None
            if job._try_shorten(active, seg, seg.translated_text, raw_ms, limit, result):
                overflow.remove(seg.id)
        log.info("TTS stage shortened audio: %d candidates in %.3f s", len(prepared), perf_counter() - started)
    except _Stop as stop:
        return stop.outcome
    if overflow:
        return HandlerOutcome(
            "waiting_review",
            ErrorCode.TTS_OVERFLOW,
            error_detail=f"Voice too long for {len(overflow)} segment(s)",
        )
    if missing or run.skipped_ids:
        return stale_outcome(missing + run.skipped_ids)
    ctx.cancel.raise_if_cancelled()
    outcome = job.assemble(active, duration)
    ctx.progress(1.0, "Voice ready")
    return outcome
