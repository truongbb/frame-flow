"""translate job handler: frozen chunks, cache, paid-call ledger and attempt-fenced attachment.

First attempt: resolve targets and freeze full semantic requests plus the non-secret provider
config and profile in ``localization_runs``. Every attempt replays exactly that record. Each
chunk is attached only if the attempt is still active and the chunk's complete semantic
request, rebuilt from current state, still has the frozen hash; otherwise the provider result
stays as a cache entry only. A committed chunk is recorded in ``localization_promotions`` in
the same transaction and is never attached twice.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from frameflow.db.connection import Transaction
from frameflow.db.editor_revision import attach_segment_result
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.localization import (
    get_effective_provider_config,
    get_localization_promotion,
    get_or_create_localization_run,
    get_translation_cache,
    put_localization_promotion,
    put_translation_cache,
    segment_is_current,
)
from frameflow.db.repositories.segments import get_segment, list_active_segments
from frameflow.db.repositories.voice import list_voice_artifacts, set_voice_artifact_status
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import (
    ArtifactKind,
    ReviewStatus,
    TranslationStatus,
    VoiceArtifactStatus,
)
from frameflow.domain.hashing import canonical_json, sha256_bytes
from frameflow.domain.localization import ProviderConfig, ProviderRole, effective_model
from frameflow.domain.preset import TranslationProfile
from frameflow.domain.segment import SegmentResultUpdate
from frameflow.domain.types import new_id
from frameflow.errors import (
    DependenciesStale,
    ErrorCode,
    SpendCapReached,
    SpendLimitUnset,
    SpendPriceUnknown,
)
from frameflow.jobs.handlers import HandlerOutcome, JobContext
from frameflow.media.localization.common import (
    config_identity,
    current_config_identity,
    fence,
    load_job_input,
    load_source,
    stale_outcome,
)
from frameflow.media.localization.translation import (
    build_translate_request,
    plan_translation_requests,
    validate_translation_response,
)
from frameflow.providers.base import JobPinnedModel, TranslationRequest, Translator
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderNotConfigured,
    ProviderOutcomeUnknown,
    ProviderResponseInvalid,
    ProviderUnreachable,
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
    build_translator_for_config,
    is_local_config,
)

PRODUCER_STEP = "translate"
SPEND_REFUSALS = (SpendCapReached, SpendPriceUnknown, SpendLimitUnset)
# Han characters (CJK unified ideographs incl. extension A, compatibility ideographs).
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def has_cjk(text: str) -> bool:
    return _CJK.search(text) is not None


@dataclass(frozen=True)
class FrozenChunk:
    request: TranslationRequest
    targets: dict[str, str]  # segment_id -> content hash at freeze time (request order)


@dataclass(frozen=True)
class FrozenRun:
    source_video_id: str
    active_extraction_id: str
    config: ProviderConfig
    profile: TranslationProfile
    chunks: list[FrozenChunk]
    skipped_ids: list[str]
    model_digest: str | None = None  # local daemon models: the frozen weights digest


# --- freezing -----------------------------------------------------------------------------


def _resolve(ctx: JobContext) -> dict[str, object]:
    conn = ctx.db.connection()
    inp = load_job_input(ctx)
    source = load_source(conn, inp.source_video_id)
    settings = source.localization_settings
    if settings is None:
        raise ProviderNotConfigured(provider_id="", reason="no_settings")
    profile = settings.translation_profile
    config = get_effective_provider_config(conn, profile.provider, ProviderRole.translation)
    if config is None:
        raise ProviderNotConfigured(provider_id=profile.provider, reason="unknown_provider")
    spec = adapter_spec_for(config, ProviderRole.translation)
    if source.active_extraction_id is None:
        raise DependenciesStale(
            "The source has no active segments", details={"affected_ids": [source.id]}
        )
    active = list_active_segments(conn, source.active_extraction_id)
    by_id = {s.id: s for s in active}
    skipped: list[str] = []
    if inp.scope == "auto":
        targets = {
            s.id
            for s in active
            if s.translation_status in (TranslationStatus.pending, TranslationStatus.stale)
        }
    else:
        targets = set()
        for ref in inp.segment_refs:
            seg = by_id.get(ref.segment_id)
            if seg is not None and seg.content_hash == ref.content_hash:
                targets.add(seg.id)
            else:
                skipped.append(ref.segment_id)
    digest = (
        spec.model_digest(config, effective_model(profile.model, config.model) or "")
        if spec.model_digest is not None
        else None
    )
    requests = plan_translation_requests(
        active,
        targets,
        config=config,
        profile=profile,
        max_segments=spec.capabilities.max_segments_per_request,
        model_digest=digest,
    )
    return {
        "kind": "translate",
        "source_video_id": source.id,
        "active_extraction_id": source.active_extraction_id,
        "provider_config": config.model_dump(mode="json"),
        "profile": profile.model_dump(mode="json"),
        "chunks": [
            {
                "request": r.model_dump(mode="json"),
                "targets": [
                    {"segment_id": i.segment_id, "content_hash": by_id[i.segment_id].content_hash}
                    for i in r.items
                ],
            }
            for r in requests
        ],
        "skipped_ids": skipped,
        "model_digest": digest,
    }


def _freeze(ctx: JobContext) -> FrozenRun:
    from frameflow.db.repositories.localization import get_localization_run

    stored = get_localization_run(ctx.db.connection(), ctx.job.id)
    if stored is None:
        resolved = _resolve(ctx)
        with ctx.db.transaction() as tx:
            fence(ctx, tx.conn)
            stored = get_or_create_localization_run(tx, job_id=ctx.job.id, resolved=resolved)
    data: dict[str, Any] = dict(stored)
    return FrozenRun(
        source_video_id=data["source_video_id"],
        active_extraction_id=data["active_extraction_id"],
        config=ProviderConfig.model_validate_json(json.dumps(data["provider_config"])),
        profile=TranslationProfile.model_validate_json(json.dumps(data["profile"])),
        chunks=[
            FrozenChunk(
                request=TranslationRequest.model_validate_json(json.dumps(c["request"])),
                targets={t["segment_id"]: t["content_hash"] for t in c["targets"]},
            )
            for c in data["chunks"]
        ],
        skipped_ids=list(data["skipped_ids"]),
        model_digest=data.get("model_digest"),
    )


# --- dependency checks --------------------------------------------------------------------


def _settings_unchanged(conn: sqlite3.Connection, run: FrozenRun) -> bool:
    source = load_source(conn, run.source_video_id)
    settings = source.localization_settings
    if settings is None or settings.translation_profile != run.profile:
        return False
    return current_config_identity(conn, run.config.provider_id) == config_identity(run.config)


def _current_request(
    conn: sqlite3.Connection, run: FrozenRun, ids: list[str]
) -> TranslationRequest | None:
    source = load_source(conn, run.source_video_id)
    if source.active_extraction_id != run.active_extraction_id:
        return None
    active = list_active_segments(conn, run.active_extraction_id)
    return build_translate_request(
        active, ids, config=run.config, profile=run.profile, model_digest=run.model_digest
    )


def _chunk_unchanged(
    conn: sqlite3.Connection, run: FrozenRun, chunk: FrozenChunk, hashes: dict[str, str]
) -> bool:
    """Full semantic revalidation: settings, extraction, target hashes and request hash."""
    if not _settings_unchanged(conn, run):
        return False
    if not all(segment_is_current(conn, sid, h) for sid, h in hashes.items()):
        return False
    current = _current_request(conn, run, list(chunk.targets))
    return current is not None and current.request_hash() == chunk.request.request_hash()


# --- handler ------------------------------------------------------------------------------


def build_pinned_translator(
    ctx: JobContext, config: ProviderConfig, model: str | None, digest: str | None
) -> Translator:
    """Build; a daemon-hosted local model is bound to this job's alias of the frozen digest."""
    translator = build_translator_for_config(config)
    if digest is not None and isinstance(translator, JobPinnedModel):
        translator.bind_job(ctx.job.id, model or "", digest)
    return translator


def release_pinned(ctx: JobContext, translator: Translator | None) -> None:
    if isinstance(translator, JobPinnedModel):
        translator.release_job(ctx.job.id)


def handle_translate(ctx: JobContext) -> HandlerOutcome:
    run = _freeze(ctx)
    holder: list[Translator] = []
    try:
        return _translate(ctx, run, holder)
    finally:
        # The job alias lives for one attempt; a retry re-binds only to the frozen digest.
        for translator in holder:
            release_pinned(ctx, translator)


def _translate(ctx: JobContext, run: FrozenRun, holder: list[Translator]) -> HandlerOutcome:
    conn = ctx.db.connection()
    if not _settings_unchanged(conn, run):
        return stale_outcome([])
    stale: list[str] = list(run.skipped_ids)
    translator: Translator | None = None
    total = max(1, len(run.chunks))
    for index, chunk in enumerate(run.chunks):
        ctx.cancel.raise_if_cancelled()
        ctx.progress(index / total, "Translating")
        request_hash = chunk.request.request_hash()
        promoted = get_localization_promotion(conn, job_id=ctx.job.id, result_key=request_hash)
        if promoted is not None:
            post = promoted.get("post_hashes")
            if (
                promoted.get("status") != "attached"
                or not isinstance(post, dict)
                or not (
                    _chunk_unchanged(conn, run, chunk, {str(k): str(v) for k, v in post.items()})
                )
            ):
                stale.extend(chunk.targets)
            continue
        cached = get_translation_cache(conn, request_hash)
        if all(i.segment_id in cached for i in chunk.request.items):
            results = {i.segment_id: cached[i.segment_id] for i in chunk.request.items}
        else:
            try:
                if translator is None:
                    translator = build_pinned_translator(
                        ctx,
                        run.config,
                        effective_model(run.profile.model, run.config.model),
                        run.model_digest,
                    )
                    holder.append(translator)
                results = _call(ctx, run, chunk, translator)
            except DependenciesStale:
                stale.extend(chunk.targets)
                continue
            except ProviderOutcomeUnknown:
                return HandlerOutcome("waiting_review", ErrorCode.PROVIDER_OUTCOME_UNKNOWN)
            except SPEND_REFUSALS as exc:
                return HandlerOutcome("waiting_review", exc.code)
            except (ProviderHttpError, ProviderUnreachable, ProviderResponseInvalid):
                _mark_failed(ctx, run, chunk)
                raise
        if not _attach(ctx, run, chunk, results):
            stale.extend(chunk.targets)
    ctx.progress(1.0, "Translated")
    if stale:
        return stale_outcome(stale)
    return HandlerOutcome("completed")


def _store_results(
    ctx: JobContext,
    run: FrozenRun,
    *,
    request_hash: str,
    results: dict[str, str],
    model_reported: str | None,
) -> None:
    """Local path: validated items to an artifact and the cache (no ProviderRequest row)."""
    path = _write_response(ctx, new_id(), request_hash, results, model_reported)
    data = path.read_bytes()
    with ctx.db.transaction() as tx:
        artifact = insert_artifact(
            tx,
            Artifact(
                id=new_id(),
                project_id=_project_id(ctx),
                source_video_id=run.source_video_id,
                kind=ArtifactKind.translation,
                path=path.relative_to(ctx.project_root).as_posix(),
                sha256=sha256_bytes(data),
                size_bytes=len(data),
                producer_step=PRODUCER_STEP,
                producer_config_hash=request_hash,
                created_at=tx.now_iso,
            ),
        )
        put_translation_cache(
            tx, request_hash, results, provider_request_id=None, artifact_id=artifact.id
        )


def _call_local(
    ctx: JobContext, run: FrozenRun, chunk: FrozenChunk, translator: Translator
) -> dict[str, str]:
    request = chunk.request

    def pre_check(tx: Transaction) -> None:
        if not _chunk_unchanged(tx.conn, run, chunk, chunk.targets):
            raise DependenciesStale("Translation inputs changed before sending")

    response = run_local_call(
        ctx,
        pre_check=pre_check,
        call=lambda: translator.translate(request, idempotency_key=None),
    )
    results = validate_translation_response(request, response.items)
    _store_results(
        ctx,
        run,
        request_hash=request.request_hash(),
        results=results,
        model_reported=response.model_reported,
    )
    return results


def _call(
    ctx: JobContext, run: FrozenRun, chunk: FrozenChunk, translator: Translator
) -> dict[str, str]:
    if is_local_config(run.config):
        return _call_local(ctx, run, chunk, translator)
    request = chunk.request
    request_hash = request.request_hash()
    key = (
        idempotency_key_for(ctx.job.id, request_hash)
        if translator.capabilities.supports_idempotency_key
        else None
    )

    def pre_send(tx: Transaction) -> None:
        if not _chunk_unchanged(tx.conn, run, chunk, chunk.targets):
            raise DependenciesStale("Translation inputs changed before sending")

    call = run_provider_call(
        ctx.db,
        attempt_id=ctx.attempt.id,
        spec=ProviderCallSpec(
            provider_id=run.config.provider_id,
            operation="translate",
            segment_id=None,
            request_hash=request_hash,
            billing_units=translator.billing_units(request),
            idempotency_key=key,
        ),
        send=lambda: translator.translate(request, idempotency_key=key),
        pre_send_validate=pre_send,
    )
    with provider_response_commit(ctx.db, call):
        try:
            results = validate_translation_response(request, call.value.items)
        except ProviderResponseInvalid:
            record_provider_failure(ctx.db, call.request.id)
            raise
        path = _write_response(
            ctx, call.request.id, request_hash, results, call.value.model_reported
        )
        data = path.read_bytes()
        rel = path.relative_to(ctx.project_root).as_posix()
        with ctx.db.transaction() as tx:
            artifact = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=_project_id(ctx),
                    source_video_id=run.source_video_id,
                    kind=ArtifactKind.translation,
                    path=rel,
                    sha256=sha256_bytes(data),
                    size_bytes=len(data),
                    producer_step=PRODUCER_STEP,
                    producer_config_hash=request_hash,
                    created_at=tx.now_iso,
                ),
            )
            record_provider_success(
                tx,
                call.request.id,
                response_artifact_id=artifact.id,
                response_hash=call.value.body_sha256,
            )
            put_translation_cache(
                tx,
                request_hash,
                results,
                provider_request_id=call.request.id,
                artifact_id=artifact.id,
            )
    return results


def _project_id(ctx: JobContext) -> str:
    assert ctx.job.project_id is not None
    return ctx.job.project_id


def _write_response(
    ctx: JobContext,
    request_id: str,
    request_hash: str,
    results: dict[str, str],
    model_reported: str | None,
) -> Any:
    """Validated items only (never the raw provider body), under the attempt work dir."""
    directory = ctx.work_dir / "translation"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{request_id}.json"
    path.write_bytes(
        canonical_json(
            {
                "request_hash": request_hash,
                "items": [{"segment_id": k, "text": v} for k, v in results.items()],
                "model_reported": model_reported,
            }
        )
    )
    return path


def _attach(ctx: JobContext, run: FrozenRun, chunk: FrozenChunk, results: dict[str, str]) -> bool:
    request_hash = chunk.request.request_hash()
    with ctx.db.transaction() as tx:
        fence(ctx, tx.conn)
        if not _chunk_unchanged(tx.conn, run, chunk, chunk.targets):
            put_localization_promotion(
                tx,
                job_id=ctx.job.id,
                result_key=request_hash,
                outcome={"status": "skipped", "affected_ids": list(chunk.targets)},
            )
            return False
        ids = list(chunk.targets)
        local = is_local_config(run.config)
        for sid in ids:
            # A local model may leave Chinese in a line: attach it, but never silently accept.
            review = ReviewStatus.needs_review if local and has_cjk(results[sid]) else None
            attach_segment_result(
                tx,
                segment_id=sid,
                expected_content_hash=chunk.targets[sid],
                update=SegmentResultUpdate(
                    translated_text=results[sid],
                    translation_status=TranslationStatus.complete,
                    **({"review_status": review} if review else {}),
                ),
            )
        voices = [
            v.id
            for v in list_voice_artifacts(tx.conn, ids)
            if v.status != VoiceArtifactStatus.stale
        ]
        set_voice_artifact_status(tx, voices, VoiceArtifactStatus.stale)
        mark_voice_track_stale(tx, run.source_video_id)
        post: dict[str, str] = {}
        for sid in ids:
            seg = get_segment(tx.conn, sid)
            assert seg is not None
            post[sid] = seg.content_hash
        put_localization_promotion(
            tx,
            job_id=ctx.job.id,
            result_key=request_hash,
            outcome={
                "status": "attached",
                "attached_ids": ids,
                "post_hashes": post,
                "active_extraction_id": run.active_extraction_id,
            },
        )
    return True


def _mark_failed(ctx: JobContext, run: FrozenRun, chunk: FrozenChunk) -> None:
    """After a known provider failure, flag the chunk's still-current targets as failed."""
    try:
        with ctx.db.transaction() as tx:
            fence(ctx, tx.conn)
            source = load_source(tx.conn, run.source_video_id)
            if source.active_extraction_id != run.active_extraction_id:
                return
            for sid, content_hash in chunk.targets.items():
                if segment_is_current(tx.conn, sid, content_hash):
                    attach_segment_result(
                        tx,
                        segment_id=sid,
                        expected_content_hash=content_hash,
                        update=SegmentResultUpdate(translation_status=TranslationStatus.failed),
                    )
    except Exception:  # noqa: BLE001 - the provider error is what the job reports
        return
