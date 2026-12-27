from collections.abc import Callable
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.recap import get_recap_project_for_project, insert_recap_artifact
from frameflow.domain.hashing import sha256_json
from frameflow.domain.recap import RecapArtifact
from frameflow.domain.types import new_id
from frameflow.media.recap_ingest import normalize_recap_input
from frameflow.media.sources.base import SourceInput, parse_source_input
from frameflow.media.sources.services import adapter_for, get_source_services
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_project_path
from frameflow.services.recap.jobs import STAGES


@dataclass(frozen=True)
class RecapHandlerOutcome:
    state: str = "completed"
    checkpoint: dict | None = None
    error_code: str | None = None
    provider_request_id: str | None = None
    publish: Callable | None = None


class UnknownProviderOutcome(Exception):
    pass


def import_input(conn, job):
    recap = get_recap_project_for_project(conn, job.project_id, job.recap_project_id)
    payload = recap.settings["import_inputs"][job.item_id]
    if (
        not recap.settings.get("rights_acknowledged")
        or not payload.get("rights_acknowledged")
        or sha256_json(payload) != job.input_hash
    ):
        raise ValueError("Invalid import input")
    return payload


def handle_import(ctx):
    conn = ctx.db.connection()
    job = ctx.job
    payload = import_input(conn, job)
    root = Path(get_project(conn, job.project_id).root_path).resolve()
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
                with path.open("rb") as source:
                    if file_digest(source, "sha256").hexdigest() == existing[2]:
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

    def publish(tx):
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


def waiting(ctx):
    return RecapHandlerOutcome("needs_review", error_code="stage_unavailable")


def default_handlers():
    return {stage: handle_import if stage == "import" else waiting for stage in STAGES}
