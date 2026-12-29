from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import Any, cast

from frameflow.db.repositories.projects import get_project, require
from frameflow.db.repositories.recap import get_recap_project_for_project, insert_recap_artifact
from frameflow.domain.hashing import sha256_json
from frameflow.domain.recap import RecapArtifact
from frameflow.domain.types import new_id
from frameflow.media.recap_ingest import normalize_recap_input
from frameflow.media.sources.base import SourceInput, parse_source_input
from frameflow.media.sources.local import parse_local_path
from frameflow.media.sources.services import adapter_for, get_source_services
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_project_path
from frameflow.services.recap.jobs import STAGES


@dataclass(frozen=True)
class RecapHandlerOutcome:
    state: str = "completed"
    checkpoint: dict[str, Any] | None = None
    error_code: str | None = None
    provider_request_id: str | None = None
    publish: Callable[..., Any] | None = None


class UnknownProviderOutcome(Exception):
    pass


def import_input(conn: Any, job: Any) -> dict[str, Any]:
    recap = require(get_recap_project_for_project(conn, job.project_id, job.recap_project_id))
    payload = cast(dict[str, Any], recap.settings["import_inputs"][job.item_id])
    if (
        not recap.settings.get("rights_acknowledged")
        or not payload.get("rights_acknowledged")
        or sha256_json(payload) != job.input_hash
    ):
        raise ValueError("Invalid import input")
    return payload


def handle_import(ctx: Any) -> RecapHandlerOutcome:
    conn = ctx.db.connection()
    job = ctx.job
    payload = import_input(conn, job)
    root = Path(require(get_project(conn, job.project_id)).root_path).resolve()
    if job.checkpoint_artifact_id:
        existing = conn.execute(
            """SELECT a.rel_path,a.size_bytes,a.sha256 FROM recap_artifacts a
            JOIN recap_items i ON i.source_artifact_id=a.id AND i.id=a.item_id
            WHERE a.id=? AND a.project_id=? AND a.recap_project_id=? AND a.item_id=?
            AND a.status='ready' AND a.kind='video' AND i.recap_project_id=a.recap_project_id""",
            (job.checkpoint_artifact_id, job.project_id, job.recap_project_id, job.item_id),
        ).fetchone()
        if existing:
            path = resolve_project_path(root, existing[0])
            if path.is_file() and path.stat().st_size == existing[1]:
                with path.open("rb") as stream:
                    if file_digest(stream, "sha256").hexdigest() == existing[2]:
                        return RecapHandlerOutcome(
                            checkpoint={"artifact_id": job.checkpoint_artifact_id}
                        )
        raise ValueError("Invalid import checkpoint")
    if "path" in payload:
        source = resolve_project_path(root, payload["path"])
    else:
        services = get_source_services(ctx.app)
        ref = parse_source_input(
            SourceInput(kind="url", value=payload["source_ref"]),
            disabled=services.disabled_platforms,
        )
        adapter = adapter_for(ref.platform, services)
        if (ref.platform.value, ref.platform_source_id, adapter.config_id, ref.platform.value) != (
            payload["platform"],
            payload["platform_source_id"],
            payload["adapter"],
            payload["credential_platform"],
        ):
            raise ValueError("Source adapter changed")
        source = adapter.download(ref, ctx, ctx.work_dir).path
    if "path" in payload and payload.get("path", "").startswith(f"recap/{job.recap_project_id}/imports/"):
        if not source.is_file() or source.stat().st_size != payload.get("size_bytes"):
            raise ValueError("Invalid imported source")
        with source.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != payload.get("sha256"):
                raise ValueError("Imported source changed")
    normalized = normalize_recap_input(
        source, ctx.work_dir, resolve_ffmpeg_tools(ctx.app.settings), runner=ctx.run_subprocess
    )
    rel = f"recap/{job.recap_project_id}/items/{job.item_id}/normalized.mp4"
    artifact = RecapArtifact(
        id=new_id(),
        project_id=job.project_id,
        recap_project_id=job.recap_project_id,
        item_id=job.item_id,
        kind="video",
        rel_path=rel,
        sha256=normalized.sha256,
        size_bytes=normalized.path.stat().st_size,
    )

    def publish(tx: Any) -> str:
        import_input(tx.conn, job)
        if tx.conn.execute(
            "SELECT 1 FROM recap_artifacts WHERE project_id=? AND kind='video' AND sha256=?",
            (job.project_id, normalized.sha256),
        ).fetchone():
            raise ValueError("Duplicate input")
        destination = resolve_project_path(root, rel)
        if destination.resolve() != root / rel:
            raise ValueError("Invalid destination")
        destination.parent.mkdir(parents=True, exist_ok=True)
        insert_recap_artifact(tx, artifact)
        tx.conn.execute(
            "UPDATE recap_items SET source_artifact_id=?, duration_ms=?,revision=revision+1 WHERE id=?",
            (artifact.id, normalized.duration_ms, job.item_id),
        )
        normalized.path.replace(destination)
        tx.on_rollback(lambda: destination.unlink(missing_ok=True))
        return artifact.id

    return RecapHandlerOutcome(checkpoint={"artifact_id": artifact.id}, publish=publish)


def waiting(ctx: Any) -> RecapHandlerOutcome:
    return RecapHandlerOutcome("needs_review", error_code="stage_unavailable")


def handle_understanding(ctx: Any) -> RecapHandlerOutcome:
    import json
    from hashlib import sha256

    from frameflow.db.repositories.recap import (
        get_understanding,
        insert_understanding,
        update_recap_item_status,
    )
    from frameflow.domain.enums import RecapItemStatus
    from frameflow.domain.recap import RecapUnderstanding
    from frameflow.services.recap.understanding import source_row, understand_item

    job = ctx.job
    conn = ctx.db.connection()
    source = source_row(conn, job.project_id, job.recap_project_id, job.item_id)
    source_hash = sha256_json({"sha256": source["sha256"], "language": source["source_language"]})
    if job.input_hash != source_hash:
        raise ValueError("Recap source changed")
    recap = require(get_recap_project_for_project(conn, job.project_id, job.recap_project_id))
    result = understand_item(ctx, job.item_id, connection_id=recap.settings.get("ai_connection_id"))
    payload = result.to_dict()
    transcript = json.dumps(
        {"language": result.language, "cues": payload.pop("transcript")},
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")
    root = Path(require(get_project(conn, job.project_id)).root_path).resolve()
    artifact_id = new_id()
    rel = f"recap/{job.recap_project_id}/items/{job.item_id}/transcript-{artifact_id}.json"
    artifact = RecapArtifact(
        id=artifact_id,
        project_id=job.project_id,
        recap_project_id=job.recap_project_id,
        item_id=job.item_id,
        kind="transcript",
        rel_path=rel,
        sha256=sha256(transcript).hexdigest(),
        size_bytes=len(transcript),
    )

    def publish(tx: Any) -> None:
        previous = get_understanding(tx.conn, job.project_id, job.recap_project_id, job.item_id)
        destination = resolve_project_path(root, rel)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output:
            tx.on_rollback(lambda: destination.unlink(missing_ok=True))
            output.write(transcript)
        insert_recap_artifact(tx, artifact)
        tx.conn.execute("DELETE FROM recap_understanding WHERE recap_item_id=?", (job.item_id,))
        payload["transcript_artifact_id"] = artifact.id
        insert_understanding(
            tx,
            job.project_id,
            job.recap_project_id,
            RecapUnderstanding(
                recap_item_id=job.item_id,
                transcript_artifact_id=artifact.id,
                scene_map=payload,
                model_id=result.model_id,
                config_hash=result.config_hash,
                revision=previous.revision + 1 if previous else 1,
            ),
        )
        tx.conn.execute(
            "UPDATE recap_items SET source_language=? WHERE id=?",
            (result.language, job.item_id),
        )
        update_recap_item_status(
            tx,
            job.project_id,
            job.recap_project_id,
            job.item_id,
            RecapItemStatus.needs_review if result.error_code else RecapItemStatus.understood,
            error_code=result.error_code,
            error_message={
                "unknown_provider_outcome": "Check provider usage before requesting another analysis.",
                "multimodal_provider_failed": "Check the selected AI connection and review the local transcript.",
                "recap_no_transcript": "Install an ASR or OCR model and verify the source has speech or readable captions.",
                "recap_low_scene_confidence": "Review transcript timestamps and scene boundaries before creating a script.",
            }.get(result.error_code or ""),
        )

    return RecapHandlerOutcome(
        "needs_review" if result.error_code else "completed",
        checkpoint={"artifact_id": artifact.id},
        error_code=result.error_code,
        provider_request_id=result.provider_request_id,
        publish=publish,
    )


def default_handlers() -> dict[str, Callable[[Any], RecapHandlerOutcome]]:
    from frameflow.services.recap.assembly import handle_assemble
    from frameflow.services.recap.narration import handle_narration
    from frameflow.services.recap.render import handle_clip_render

    handlers: dict[str, Callable[[Any], RecapHandlerOutcome]] = {stage: waiting for stage in STAGES}
    handlers.update(
        {
            "import": handle_import,
            "understand": handle_understanding,
            "narration": handle_narration,
            "clip_render": handle_clip_render,
            "assemble": handle_assemble,
        }
    )
    return handlers
