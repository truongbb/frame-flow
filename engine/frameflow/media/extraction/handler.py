"""extract job handler: run a mode on the pinned inputs, then promote under the fence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import get_artifact, insert_artifact
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import (
    fail_extraction,
    get_extraction,
    get_extraction_config,
    set_extraction_running,
    update_extraction_result,
)
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import check_attempt_fence, get_job
from frameflow.db.repositories.segments import insert_segments, list_user_edited_segment_ids
from frameflow.db.repositories.sources import get_source_video, set_active_extraction
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, ExtractionMode, ExtractionStatus
from frameflow.domain.hashing import sha256_file
from frameflow.domain.segment import Segment
from frameflow.domain.time import format_utc
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    AttemptFenceRejected,
    DependenciesStale,
    ErrorCode,
    FrameFlowError,
    NotFound,
    SourceHashMismatch,
)
from frameflow.jobs.handlers import HandlerOutcome, JobCancelled, JobContext
from frameflow.media.extraction.asr import run_asr
from frameflow.media.extraction.backends import AsrBackend, BackendRegistry, OcrBackend
from frameflow.media.extraction.cover import expand_subtitle_cover
from frameflow.media.extraction.cues import build_segments, confidence_summary, review_flags
from frameflow.media.extraction.document import ExtractionDocument, write_extraction_document
from frameflow.media.extraction.embedded import run_embedded
from frameflow.media.extraction.hybrid import run_hybrid
from frameflow.media.extraction.inputs import ExtractJobInput, ResolvedExtractInput
from frameflow.media.extraction.modes import ModeEnv, ModeOutcome
from frameflow.media.extraction.ocr import run_ocr
from frameflow.media.extraction.service import prepare_extract_input, publish_deferred_input
from frameflow.media.local_resources import heavy_model_scope
from frameflow.media.models.registry import ModelRegistry
from frameflow.media.probe import MediaProbe, probe_media
from frameflow.media.tools import FfmpegTools, require_ffmpeg
from frameflow.security.paths import resolve_existing_project_file

PREFLIGHT_RETRIES = 3
PROMOTION_KEY = "promotion_outcome"


def _outcome_json(outcome: HandlerOutcome) -> dict[str, object]:
    return {
        "state": outcome.state,
        "error_code": outcome.error_code.value if outcome.error_code else None,
        "output_artifact_id": outcome.output_artifact_id,
    }


def _outcome_from(value: object) -> HandlerOutcome:
    assert isinstance(value, dict)
    code = value.get("error_code")
    return HandlerOutcome(
        state=value["state"],
        error_code=ErrorCode(code) if code else None,
        output_artifact_id=value.get("output_artifact_id"),
    )


class ExtractHandler:
    """JobHandler for JobKind.extract."""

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

    # --- input --------------------------------------------------------------

    def _load_or_freeze_input(self, ctx: JobContext) -> ResolvedExtractInput:
        stored = get_job_input(ctx.db.connection(), ctx.job.id)
        if stored is not None:
            return ResolvedExtractInput.model_validate(stored)
        # Deferred chain job: freeze the current config and pins on the first attempt.
        last: FrameFlowError | None = None
        for _ in range(PREFLIGHT_RETRIES):
            conn = ctx.db.connection()
            assert ctx.job.source_video_id is not None
            source = get_source_video(conn, ctx.job.source_video_id)
            config = get_extraction_config(conn, ctx.job.source_video_id)
            if source is None or config is None:
                raise NotFound("Source or extraction settings not found")
            prepared = prepare_extract_input(conn, source, config, self.registry)
            try:
                with ctx.db.transaction() as tx:
                    check_attempt_fence(
                        tx.conn,
                        job_id=ctx.job.id,
                        attempt_id=ctx.attempt.id,
                        input_snapshot_hash=ctx.job.input_snapshot_hash,
                    )
                    return publish_deferred_input(
                        tx,
                        job_id=ctx.job.id,
                        prepared_input=prepared,
                        input_snapshot_hash=ctx.job.input_snapshot_hash,
                    )
            except (AttemptFenceRejected, DependenciesStale):
                raise
            except FrameFlowError as exc:  # a pointer moved between preflight and publish
                last = exc
        assert last is not None
        raise last

    # --- running ------------------------------------------------------------

    def _fence(self, ctx: JobContext) -> None:
        check_attempt_fence(
            ctx.db.connection(),
            job_id=ctx.job.id,
            attempt_id=ctx.attempt.id,
            input_snapshot_hash=ctx.job.input_snapshot_hash,
        )

    def _resolve_file(self, ctx: JobContext, artifact_id: str, sha256: str) -> Path:
        artifact = get_artifact(ctx.db.connection(), artifact_id)
        if artifact is None or artifact.status != ArtifactStatus.ready:
            raise ArtifactMissing("A pinned input file is missing")
        try:
            path = resolve_existing_project_file(ctx.project_root, artifact.path)
        except FrameFlowError as exc:
            raise ArtifactMissing("A pinned input file is missing") from exc
        if artifact.sha256 != sha256 or sha256_file(path) != sha256:
            raise SourceHashMismatch()
        return path

    def _run_mode(self, ctx: JobContext, inp: ExtractJobInput) -> ModeOutcome:
        ffmpeg, ffprobe = require_ffmpeg(self.tools)
        if inp.source_artifact.sha256 != inp.source_hash:
            raise SourceHashMismatch()
        source_path = self._resolve_file(
            ctx, inp.source_artifact.artifact_id, inp.source_artifact.sha256
        )
        asr_input_path: Path | None = None
        if inp.asr_input_artifact is not None:
            asr_input_path = self._resolve_file(
                ctx, inp.asr_input_artifact.artifact_id, inp.asr_input_artifact.sha256
            )

        def run(argv: list[str], *, timeout_s: float | None = None, **_: object) -> Any:
            return ctx.run_subprocess(argv, timeout_s=timeout_s)

        probe = self.probe(ffprobe, source_path, run=run)
        ctx.progress(0.05, "Source inspected")
        ocr: OcrBackend | None = None
        asr: AsrBackend | None = None
        load_warnings: list[str] = []
        if "ocr" in inp.models:
            pinned = inp.models["ocr"]
            ocr = self.backends.load_ocr(
                self.registry.get_spec(pinned.model_id), self.registry.require_pinned(pinned), parallel=True
            )
        if "asr" in inp.models:
            pinned = inp.models["asr"]
            asr, load_warnings = self.backends.load_asr(
                self.registry.get_spec(pinned.model_id), self.registry.require_pinned(pinned)
            )
        env = ModeEnv(
            ffmpeg=ffmpeg,
            run=run,
            source_path=source_path,
            probe=probe,
            work_dir=ctx.work_dir,
            input=inp,
            cancel=ctx.cancel,
            progress=lambda f, msg: ctx.progress(0.05 + 0.85 * min(1.0, max(0.0, f)), msg),
            ocr=ocr,
            asr=asr,
            asr_input_path=asr_input_path,
            asr_input=inp.asr_input_kind,
        )
        if inp.mode == ExtractionMode.embedded:
            return run_embedded(env)
        if inp.mode == ExtractionMode.ocr:
            return run_ocr(env)
        if inp.mode == ExtractionMode.asr:
            return run_asr(env, load_warnings=load_warnings)
        return run_hybrid(env, load_warnings=load_warnings)

    # --- result -------------------------------------------------------------

    def _document(
        self,
        inp: ExtractJobInput,
        semantic_hash: str,
        outcome: ModeOutcome,
        segments: list[Segment],
    ) -> tuple[ExtractionDocument, list[str]]:
        cues = list(outcome.cues)
        kept = cues[: len(segments)]  # build_segments keeps cue order; drops only trailing cues
        candidates = list(outcome.candidates or [])
        rows: list[dict[str, object]] = []
        for i, (seg, cue) in enumerate(zip(segments, kept, strict=True)):
            rows.append(
                {
                    "segment_id": seg.id,
                    "ordinal": seg.ordinal,
                    "start_ms": seg.start_ms,
                    "end_ms": seg.end_ms,
                    "text": seg.source_text,
                    "confidence": seg.source_confidence,
                    "flags": list(review_flags(cue)),
                    "candidate": asdict(candidates[i]) if i < len(candidates) else None,
                }
            )
        warnings = list(outcome.warnings)
        if any("low_confidence" in r["flags"] for r in rows):  # type: ignore[operator]
            warnings.append("low_confidence")
        doc = ExtractionDocument(
            extraction_id=inp.extraction_id,
            source_video_id=inp.source_video_id,
            source_hash=inp.source_hash,
            mode=inp.mode,
            config={
                "config_revision": inp.config_revision,
                "region": inp.region.model_dump() if inp.region else None,
                "sample_fps": inp.sample_fps,
                "ocr_merge_gap_ms": inp.ocr_merge_gap_ms,
                "resolved_input_hash": semantic_hash,
                "subtitle_keyframes": [k.model_dump() for k in outcome.subtitle_keyframes],
                "subtitle_bounds": outcome.subtitle_bounds.model_dump()
                if outcome.subtitle_bounds
                else None,
            },
            models=[{k: str(v) for k, v in asdict(m).items()} for m in outcome.models],
            asr_input=outcome.asr_input,
            segments=rows,
            unmatched_ocr=[
                {
                    "start_ms": c.start_ms,
                    "end_ms": c.end_ms,
                    "text": c.text,
                    "confidence": c.confidence,
                }
                for c in outcome.unmatched_ocr
            ],
            warnings=warnings,
            confidence_summary={
                **confidence_summary(kept),
                "caption_tracks": list(outcome.caption_tracks),
            },
        )
        return doc, warnings

    def __call__(self, ctx: JobContext) -> HandlerOutcome:
        try:
            resolved = self._load_or_freeze_input(ctx)
        except AttemptFenceRejected:
            return HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
        except FrameFlowError as exc:  # nothing linked yet: no Extraction row to mark
            return HandlerOutcome("failed", exc.code)
        inp = resolved.resolved_input
        semantic_hash = resolved.resolved_input_hash
        extraction = get_extraction(ctx.db.connection(), inp.extraction_id)
        if extraction is None:
            return HandlerOutcome("failed", ErrorCode.NOT_FOUND)
        prior = self._prior_outcome(ctx, extraction.confidence_summary, semantic_hash)
        if prior is not None:
            return prior
        try:
            with ctx.db.transaction() as tx:
                self._fence(ctx)
                set_extraction_running(tx, inp.extraction_id, model_name=None, model_version=None)
        except AttemptFenceRejected:
            return HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
        try:
            # OCR is lightweight and may run in parallel. ASR loads a native model and keeps
            # the process-wide heavy-model lease; the accelerator admission can still choose
            # CPU for another OCR/ASR task when the GPU slot is occupied.
            with heavy_model_scope("extraction", "asr" in inp.models):
                outcome = self._run_mode(ctx, inp)
        except JobCancelled:
            self._mark_cancelled(ctx, inp.extraction_id)
            raise
        except FrameFlowError as exc:
            return self._fail(ctx, inp.extraction_id, exc.code)
        return self._promote(ctx, inp, semantic_hash, outcome)

    def _prior_outcome(
        self, ctx: JobContext, summary: dict[str, object], semantic_hash: str
    ) -> HandlerOutcome | None:
        if PROMOTION_KEY not in summary or summary.get("resolved_input_hash") != semantic_hash:
            return None
        prior = _outcome_from(summary[PROMOTION_KEY])
        if prior.output_artifact_id is not None:
            artifact = get_artifact(ctx.db.connection(), prior.output_artifact_id)
            if artifact is None or artifact.status != ArtifactStatus.ready:
                return HandlerOutcome("failed", ErrorCode.ARTIFACT_MISSING)
            try:  # the registered file itself must still be there and intact
                path = resolve_existing_project_file(ctx.project_root, artifact.path)
                intact = sha256_file(path) == artifact.sha256
            except (FrameFlowError, OSError):
                intact = False
            if not intact:
                return HandlerOutcome("failed", ErrorCode.ARTIFACT_MISSING)
        return prior

    def _mark_cancelled(self, ctx: JobContext, extraction_id: str) -> None:
        with ctx.db.transaction() as tx:
            job = get_job(tx.conn, ctx.job.id)
            ext = get_extraction(tx.conn, extraction_id)
            owns = job is not None and job.active_attempt_id in (None, ctx.attempt.id)
            if owns and ext is not None and PROMOTION_KEY not in ext.confidence_summary:
                fail_extraction(
                    tx, extraction_id, error_code=ErrorCode.JOB_CANCELLED, only_if_running=True
                )

    def _fail(self, ctx: JobContext, extraction_id: str, code: ErrorCode) -> HandlerOutcome:
        with ctx.db.transaction() as tx:
            try:
                self._fence(ctx)
            except AttemptFenceRejected:
                return HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
            fail_extraction(tx, extraction_id, error_code=code)
        return HandlerOutcome("failed", code)

    def _promote(
        self, ctx: JobContext, inp: ExtractJobInput, semantic_hash: str, outcome: ModeOutcome
    ) -> HandlerOutcome:
        conn = ctx.db.connection()
        source = get_source_video(conn, inp.source_video_id)
        duration_ms = source.duration_ms if source else None
        segments: list[Segment] = []
        artifact: Artifact | None = None
        if outcome.status == "complete":
            segments = build_segments(
                outcome.cues,
                extraction_id=inp.extraction_id,
                source_video_id=inp.source_video_id,
                duration_ms=duration_ms or None,
                now_iso=format_utc(ctx.db.clock.now()),
            )
            if not segments:
                outcome = ModeOutcome(
                    "no_content",
                    (),
                    warnings=outcome.warnings,
                    models=outcome.models,
                    asr_input=outcome.asr_input,
                    caption_tracks=outcome.caption_tracks,
                )
        doc, warnings = self._document(inp, semantic_hash, outcome, segments)
        if outcome.status == "complete":
            path = ctx.work_dir / "extraction.json"
            sha = write_extraction_document(doc, path)
            artifact = Artifact(
                id=new_id(),
                project_id=ctx.job.project_id or "",
                source_video_id=inp.source_video_id,
                kind=ArtifactKind.extraction,
                path=f"{ctx.attempt.work_path}/extraction.json",
                sha256=sha,
                size_bytes=path.stat().st_size,
                producer_step="extract",
                producer_config_hash=semantic_hash,
                created_at=format_utc(ctx.db.clock.now()),
            )
        ctx.cancel.raise_if_cancelled()
        result: HandlerOutcome
        with ctx.db.transaction() as tx:
            if artifact is not None:
                insert_artifact(tx, artifact)  # kept as a cache artifact even when fenced
            try:
                self._fence(ctx)
            except AttemptFenceRejected:
                result = HandlerOutcome("failed", ErrorCode.ATTEMPT_FENCED)
            else:
                result = self._promote_in_tx(
                    tx, ctx, inp, semantic_hash, outcome, segments, artifact, doc, warnings
                )
        ctx.progress(1.0, "Extraction finished")
        return result

    def _promote_in_tx(
        self,
        tx: Any,
        ctx: JobContext,
        inp: ExtractJobInput,
        semantic_hash: str,
        outcome: ModeOutcome,
        segments: list[Segment],
        artifact: Artifact | None,
        doc: ExtractionDocument,
        warnings: list[str],
    ) -> HandlerOutcome:
        source = get_source_video(tx.conn, inp.source_video_id)
        ext = get_extraction(tx.conn, inp.extraction_id)
        if source is None or ext is None:
            return HandlerOutcome("failed", ErrorCode.NOT_FOUND)
        prior = (
            _outcome_from(ext.confidence_summary[PROMOTION_KEY])
            if PROMOTION_KEY in ext.confidence_summary
            and ext.confidence_summary.get("resolved_input_hash") == semantic_hash
            else None
        )
        if prior is not None:
            return prior
        if source.source_hash != inp.source_hash:
            fail_extraction(tx, ext.id, error_code=ErrorCode.SOURCE_HASH_MISMATCH)
            return HandlerOutcome("failed", ErrorCode.SOURCE_HASH_MISMATCH)
        if outcome.status == "complete":
            assert artifact is not None
            insert_segments(tx, segments)
            active = source.active_extraction_id
            if active is None or not list_user_edited_segment_ids(tx.conn, active):
                cas_editor_revision(
                    tx,
                    source.id,
                    expected_editor_revision=source.editor_revision,
                    expected_active_extraction_id=active,
                )
                set_active_extraction(tx, source.id, ext.id)
                if source.batch_id:
                    bump_batch_revision(tx, source.batch_id)
                result = HandlerOutcome("completed", output_artifact_id=artifact.id)
            else:
                result = HandlerOutcome(
                    "waiting_review", ErrorCode.EXTRACTION_REPLACEMENT_PENDING, artifact.id
                )
        elif outcome.status == "no_content":
            result = HandlerOutcome("waiting_review", ErrorCode.EXTRACTION_NO_CONTENT)
        else:
            assert outcome.error_code is not None
            result = HandlerOutcome("waiting_review", outcome.error_code)
        primary = outcome.models[0] if outcome.models else None
        update_extraction_result(
            tx,
            ext.id,
            status=ExtractionStatus(outcome.status),
            result_artifact_id=artifact.id if artifact is not None else None,
            error_code=outcome.error_code.value if outcome.error_code else None,
            confidence_summary={
                **doc.confidence_summary,
                "asr_input": outcome.asr_input,
                "models": doc.models,
                "resolved_input_hash": semantic_hash,
                "subtitle_keyframes": [k.model_dump() for k in outcome.subtitle_keyframes],
                "subtitle_bounds": outcome.subtitle_bounds.model_dump()
                if outcome.subtitle_bounds
                else None,
                "caption_tracks": list(outcome.caption_tracks),
                PROMOTION_KEY: _outcome_json(result),
            },
            warnings=warnings,
            model_name=primary.model_id if primary else None,
            model_version=primary.version if primary else None,
        )
        # Time the cover by the dialogue captions, as activating the extraction by hand does.
        # Other OCR candidate regions (caption_tracks) still wait for AI confirmation; the
        # timed cover only hides the main dialogue position, each caption at its own place.
        # Without keyframes the box's blur would otherwise stay on for the whole video.
        if result.state == "completed" and outcome.status == "complete":
            expand_subtitle_cover(
                tx, source.id, outcome.subtitle_bounds, outcome.subtitle_keyframes
            )
        return result
