"""Stage normalized MP4s in the attempt directory and publish under the worker fence."""

from __future__ import annotations

import errno
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from frameflow.db.connection import Transaction
from frameflow.db.repositories.recap import insert_recap_artifact, insert_recap_render
from frameflow.db.rows import decode
from frameflow.domain.enums import RecapRenderStatus
from frameflow.domain.hashing import canonical_json, sha256_file, sha256_json
from frameflow.domain.recap import RecapArtifact, RecapJob, RecapRender
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    NotFound,
    RenderFailed,
    RenderOutputInvalid,
    ValidationFailed,
)
from frameflow.jobs.recap_handlers import RecapHandlerOutcome
from frameflow.media.probe import probe_media
from frameflow.media.tools import require_ffmpeg, resolve_ffmpeg_tools
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path
from frameflow.services.recap.audio_mix import MixSpec, mix_for_item
from frameflow.services.recap.jobs import enqueue_recap_stage, require_enabled
from frameflow.services.recap.narration import current_narration

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.jobs.recap_worker import RecapContext


def verified_file(root: Path, artifact: RecapArtifact) -> Path:
    path = resolve_existing_project_file(root, artifact.rel_path)
    if (
        path != root.resolve() / artifact.rel_path
        or path.stat().st_size != artifact.size_bytes
        or sha256_file(path) != artifact.sha256
    ):
        raise ArtifactMissing("Recap artifact changed")
    return path


def _clip_inputs(app: AppContext, pid: str, rid: str, iid: str) -> dict[str, Any]:
    conn = app.db.connection()
    row = conn.execute(
        """SELECT i.source_artifact_id,i.duration_ms FROM recap_items i
       JOIN recap_projects p ON p.id=i.recap_project_id
       WHERE p.project_id=? AND p.id=? AND i.id=?""",
        (pid, rid, iid),
    ).fetchone()
    if not row:
        raise NotFound("Recap item not found")
    narration = current_narration(app, iid)
    if not row["duration_ms"] or narration.duration_ms != row["duration_ms"]:
        raise ValidationFailed("A full-length narration is required")
    inputs = {
        "version": 1,
        "narration_id": narration.id,
        "duration_ms": row["duration_ms"],
        "mix": mix_for_item(conn, rid, iid).model_dump(mode="json"),
    }
    for kind, aid in (
        ("video", row["source_artifact_id"]),
        ("narration", narration.audio_artifact_id),
    ):
        artifact = decode(
            RecapArtifact,
            conn.execute(
                """SELECT * FROM recap_artifacts WHERE id=? AND item_id=? AND recap_project_id=?
               AND project_id=? AND kind=? AND status='ready'""",
                (aid, iid, rid, pid, kind),
            ).fetchone(),
        )
        if not artifact:
            raise ArtifactMissing("Missing recap input")
        inputs[kind] = artifact.model_dump(mode="json")
    return inputs


def queue_clip(app: AppContext, pid: str, rid: str, iid: str, narration_id: str) -> RecapJob:
    require_enabled(app)
    with app.db.transaction() as tx:
        inputs = _clip_inputs(app, pid, rid, iid)
        if inputs["narration_id"] != narration_id:
            raise ValidationFailed("Current narration required")
        job: RecapJob = enqueue_recap_stage(tx, pid, rid, iid, "clip_render", sha256_json(inputs))
        return job


def project_root(ctx: RecapContext) -> Path:
    row = (
        ctx.db.connection()
        .execute(
            """SELECT p.root_path FROM projects p JOIN recap_projects r ON r.project_id=p.id
           WHERE p.id=? AND r.id=?""",
            (ctx.job.project_id, ctx.job.recap_project_id),
        )
        .fetchone()
    )
    if not row:
        raise NotFound("Recap not found")
    return Path(row[0]).resolve(strict=True)


def encode(ctx: RecapContext, kind: str, args: list[str], duration: int) -> RecapArtifact:
    assert ctx.app is not None
    ffmpeg, ffprobe = require_ffmpeg(resolve_ffmpeg_tools(ctx.app.settings))
    output = ctx.work_dir / f"{kind}.partial.mp4"
    argv = [
        str(ffmpeg),
        "-v",
        "error",
        "-nostdin",
        "-n",
        "-xerror",
        *args,
        "-map_metadata",
        "-1",
        "-movflags",
        "+faststart",
        str(output),
    ]
    ctx.cancel.raise_if_cancelled()
    result = ctx.run_subprocess(argv, timeout_s=max(120, duration / 1000 * 10))
    ctx.cancel.raise_if_cancelled()
    if result.returncode or not output.is_file() or not output.stat().st_size:
        raise RenderFailed("FFmpeg failed to produce a recap video")
    probe = probe_media(ffprobe, output, ctx.run_subprocess)
    video = probe.video
    audio = probe.audio[0] if len(probe.audio) == 1 else None
    video_duration = getattr(video, "duration_ms", None) if video else None
    video_duration = video_duration if video_duration is not None else probe.duration_ms
    if (
        "mp4" not in probe.format_names
        or not video
        or not audio
        or (video.codec_name, video.width, video.height, video.pix_fmt)
        != ("h264", 1280, 720, "yuv420p")
        or abs((video.frame_rate or 0) - 30) > 0.1
        or (audio.codec_name, audio.sample_rate, audio.channels) != ("aac", 48000, 2)
        or video_duration < duration - 40
        or abs(probe.duration_ms - duration) > 80
        or abs((audio.duration_ms or 0) - duration) > 80
    ):
        raise RenderOutputInvalid("Unexpected recap format or duration")
    job = ctx.job
    aid = new_id()
    prefix = f"recap/{job.recap_project_id}/"
    if job.item_id:
        prefix += f"items/{job.item_id}/"
    # Assembly uses the mux/container duration because concat consumes timestamps
    # from the container. Keep the stream duration separately for diagnostics.
    ctx._recap_container_duration_ms = probe.duration_ms
    ctx._recap_video_duration_ms = video_duration
    return RecapArtifact(
        id=aid,
        project_id=job.project_id,
        recap_project_id=job.recap_project_id,
        item_id=job.item_id,
        kind=kind,
        rel_path=f"{prefix}{kind}-{aid}.mp4",
        sha256=sha256_file(output),
        size_bytes=output.stat().st_size,
    )


def publish_video(
    ctx: RecapContext, tx: Transaction, artifact: RecapArtifact, inputs: dict[str, Any]
) -> None:
    """Move both validated files under the same transaction as the job checkpoint."""
    root = project_root(ctx)
    manifest_path = ctx.work_dir / "manifest.json"
    manifest_path.write_bytes(
        canonical_json(
            {
                "schema_version": 1,
                "artifact": artifact.model_dump(mode="json"),
                "inputs": inputs,
                "input_hash": ctx.job.input_hash,
            }
        )
    )
    manifest = RecapArtifact(
        id=new_id(),
        project_id=artifact.project_id,
        recap_project_id=artifact.recap_project_id,
        item_id=artifact.item_id,
        kind="manifest",
        rel_path=artifact.rel_path.removesuffix(".mp4") + ".manifest.json",
        sha256=sha256_file(manifest_path),
        size_bytes=manifest_path.stat().st_size,
    )
    for source, record in (
        (ctx.work_dir / f"{artifact.kind}.partial.mp4", artifact),
        (manifest_path, manifest),
    ):
        ctx.cancel.raise_if_cancelled()
        insert_recap_artifact(tx, record)
        dest = resolve_project_path(root, record.rel_path)
        if dest.resolve() != dest or dest.exists():
            raise ValidationFailed("Unsafe recap output path")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            source.replace(dest)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            # Worker temp and project root may live on different volumes.
            with TemporaryDirectory(dir=dest.parent, prefix=".partial-") as folder:
                temp = Path(folder) / dest.name
                shutil.copyfile(source, temp)
                ctx.cancel.raise_if_cancelled()
                temp.replace(dest)
        tx.on_rollback(lambda path=dest: path.unlink(missing_ok=True))
    ctx.cancel.raise_if_cancelled()


def render_recap_clip(ctx: RecapContext, item_id: str, narration_id: str) -> RecapArtifact:
    """Return the staged artifact. Only the worker can publish it."""
    assert ctx.app is not None
    job = ctx.job
    inputs = _clip_inputs(ctx.app, job.project_id, job.recap_project_id, item_id)
    if (
        item_id != job.item_id
        or narration_id != inputs["narration_id"]
        or sha256_json(inputs) != job.input_hash
    ):
        raise ValidationFailed("Render inputs changed")
    root = project_root(ctx)
    _, ffprobe = require_ffmpeg(resolve_ffmpeg_tools(ctx.app.settings))
    source, voice = [
        verified_file(root, RecapArtifact.model_validate_json(canonical_json(inputs[k])))
        for k in ("video", "narration")
    ]
    video = probe_media(ffprobe, source, ctx.run_subprocess)
    audio = probe_media(ffprobe, voice, ctx.run_subprocess)
    duration = inputs["duration_ms"]
    if (
        not video.video
        or not audio.audio
        or abs(video.duration_ms - duration) > 1
        or abs(audio.duration_ms - duration) > 1
    ):
        raise RenderOutputInvalid("Source or narration duration changed")
    graph = MixSpec.model_validate(inputs["mix"]).ffmpeg_filter(has_original=bool(video.audio))
    graph += ";[aout]apad,atrim=duration=" + f"{duration / 1000:.3f}[mixed]"
    scale = (
        "fps=30,scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )
    args = [
        "-i",
        str(source),
        "-i",
        str(voice),
        "-filter_complex",
        graph,
        "-map",
        "0:v:0",
        "-map",
        "[mixed]",
        "-vf",
        scale,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "21",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-t",
        f"{duration / 1000:.3f}",
    ]
    return encode(ctx, "clip", args, duration)


def handle_clip_render(ctx: RecapContext) -> RecapHandlerOutcome:
    job = ctx.job
    iid = job.item_id
    assert ctx.app is not None and iid is not None
    inputs = _clip_inputs(ctx.app, job.project_id, job.recap_project_id, iid)
    artifact = render_recap_clip(ctx, iid, inputs["narration_id"])

    def publish(tx: Transaction) -> None:
        assert ctx.app is not None and iid is not None
        if (
            sha256_json(_clip_inputs(ctx.app, job.project_id, job.recap_project_id, iid))
            != job.input_hash
        ):
            raise ValidationFailed("Render inputs changed")
        publish_video(ctx, tx, artifact, inputs)
        tx.conn.execute("UPDATE recap_renders SET status='stale' WHERE recap_item_id=?", (iid,))
        tx.conn.execute(
            "UPDATE recap_timelines SET status='stale' WHERE recap_project_id=? AND status='ready'",
            (job.recap_project_id,),
        )
        insert_recap_render(
            tx,
            job.project_id,
            job.recap_project_id,
            RecapRender(
                id=new_id(),
                recap_item_id=iid,
                narration_id=inputs["narration_id"],
                mix_config={
                    **inputs["mix"],
                    "video_duration_ms": getattr(
                        ctx, "_recap_video_duration_ms", inputs["duration_ms"]
                    ),
                    "container_duration_ms": getattr(
                        ctx, "_recap_container_duration_ms", inputs["duration_ms"]
                    ),
                },
                output_artifact_id=artifact.id,
                render_snapshot_hash=job.input_hash,
                status=RecapRenderStatus.ready,
                created_at=tx.now_iso,
            ),
        )
        tx.conn.execute(
            "UPDATE recap_items SET status='rendered',error_code=NULL,error_message=NULL WHERE id=?",
            (iid,),
        )

    return RecapHandlerOutcome(checkpoint={"artifact_id": artifact.id}, publish=publish)
