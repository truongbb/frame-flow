"""Versioned hard cuts of normalized recap clips."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from frameflow.db.connection import Transaction
from frameflow.db.repositories.recap import list_recap_items
from frameflow.db.rows import decode, insert
from frameflow.domain.hashing import canonical_json, sha256_json
from frameflow.domain.recap import RecapArtifact, RecapJob, RecapTimeline
from frameflow.errors import NotFound, RevisionConflict, ValidationFailed
from frameflow.jobs.recap_handlers import RecapHandlerOutcome
from frameflow.services.recap.jobs import enqueue_recap_stage, require_enabled
from frameflow.services.recap.render import (
    _clip_inputs,
    encode,
    project_root,
    publish_video,
    verified_file,
)

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.jobs.recap_worker import RecapContext


def timeline_duration_ms(clips: Sequence[dict[str, Any]]) -> int:
    """Concat advances by each clip's mux duration. Older renders only stored video duration."""
    return sum(
        int(clip.get("container_duration_ms") or clip.get("video_duration_ms") or 0)
        for clip in clips
    )


def validate_timeline(item_order: Sequence[str], item_ids: Sequence[str]) -> None:
    if (
        not item_order
        or len(item_order) != len(set(item_order))
        or set(item_order) != set(item_ids)
        or len(item_order) != len(item_ids)
    ):
        raise ValidationFailed("Timeline must contain every recap item exactly once")


def latest_timeline(app: AppContext, rid: str) -> RecapTimeline | None:
    return decode(
        RecapTimeline,
        app.db.connection()
        .execute(
            "SELECT * FROM recap_timelines WHERE recap_project_id=? ORDER BY version DESC LIMIT 1",
            (rid,),
        )
        .fetchone(),
    )


def save_timeline(
    app: AppContext, pid: str, rid: str, order: list[str], expected: int | None
) -> RecapTimeline:
    require_enabled(app)
    with app.db.transaction() as tx:
        validate_timeline(order, [item.id for item in list_recap_items(tx.conn, pid, rid)])
        old = latest_timeline(app, rid)
        current = old.version if old else 0
        if expected is not None and expected != current:
            raise RevisionConflict("Timeline changed", current_revision=current)
        tx.conn.execute(
            "UPDATE recap_timelines SET status='stale' WHERE recap_project_id=?", (rid,)
        )
        tx.conn.execute(
            "UPDATE recap_projects SET revision=revision+1,updated_at=? WHERE id=?",
            (tx.now_iso, rid),
        )
        return insert(
            tx,
            "recap_timelines",
            RecapTimeline(
                recap_project_id=rid,
                version=current + 1,
                item_order=order,
                transition_config={"type": "cut"},
            ),
        )


def _inputs(app: AppContext, pid: str, rid: str, version: int) -> dict[str, Any]:
    conn = app.db.connection()
    timeline = latest_timeline(app, rid)
    if timeline is None:
        raise NotFound("Save a timeline first")
    if timeline.version != version or timeline.status == "stale":
        raise RevisionConflict("Timeline is stale", current_revision=timeline.version)
    items = {item.id: item for item in list_recap_items(conn, pid, rid)}
    validate_timeline(timeline.item_order, list(items))
    clips = []
    for iid in timeline.item_order:
        row = conn.execute(
            """SELECT a.*,r.render_snapshot_hash,r.mix_config_json FROM recap_renders r
            JOIN recap_artifacts a ON a.id=r.output_artifact_id AND a.item_id=r.recap_item_id
            WHERE r.status='ready' AND a.kind='clip' AND a.status='ready'
            AND a.item_id=? AND a.recap_project_id=? AND a.project_id=? ORDER BY r.rowid DESC LIMIT 1""",
            (iid, rid, pid),
        ).fetchone()
        if not row or row["render_snapshot_hash"] != sha256_json(_clip_inputs(app, pid, rid, iid)):
            raise ValidationFailed("Render every current clip before assembly")
        clip = decode(RecapArtifact, row)
        assert clip is not None
        mix_config = json.loads(row["mix_config_json"])
        record = clip.model_dump(mode="json")
        record["video_duration_ms"] = int(
            mix_config.get("video_duration_ms") or items[iid].duration_ms or 0
        )
        record["container_duration_ms"] = int(
            mix_config.get("container_duration_ms") or record["video_duration_ms"]
        )
        clips.append(record)
    return {
        "timeline_version": version,
        "item_order": timeline.item_order,
        "transition": "cut",
        "clips": clips,
        "duration_ms": timeline_duration_ms(clips),
    }


def queue_assembly(app: AppContext, pid: str, rid: str, version: int) -> RecapJob:
    require_enabled(app)
    with app.db.transaction() as tx:
        digest = sha256_json(_inputs(app, pid, rid, version))
        job: RecapJob = enqueue_recap_stage(tx, pid, rid, None, "assemble", digest)
        return job


def assemble_recap(ctx: RecapContext, recap_id: str, timeline_version: int) -> RecapArtifact:
    assert ctx.app is not None
    job = ctx.job
    inputs = _inputs(ctx.app, job.project_id, recap_id, timeline_version)
    if recap_id != job.recap_project_id or sha256_json(inputs) != job.input_hash:
        raise ValidationFailed("Timeline inputs changed")
    root = project_root(ctx)
    # Generated relative filenames keep user path characters out of the concat syntax.
    lines = []
    for index, record in enumerate(inputs["clips"]):
        ctx.cancel.raise_if_cancelled()
        artifact_record = {
            key: value
            for key, value in record.items()
            if key not in {"video_duration_ms", "container_duration_ms"}
        }
        artifact = RecapArtifact.model_validate_json(canonical_json(artifact_record))
        source = verified_file(root, artifact)
        target = ctx.work_dir / f"clip-{index}.mp4"
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
        lines.append(f"file '{target.name}'\n")
    concat = ctx.work_dir / "clips.txt"
    concat.write_text("".join(lines), encoding="ascii")
    args = [
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        str(concat),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "21",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
    ]
    return encode(ctx, "final", args, inputs["duration_ms"])


def handle_assemble(ctx: RecapContext) -> RecapHandlerOutcome:
    job = ctx.job
    assert ctx.app is not None
    timeline = latest_timeline(ctx.app, job.recap_project_id)
    if not timeline:
        raise NotFound("Missing timeline")
    artifact = assemble_recap(ctx, job.recap_project_id, timeline.version)

    def publish(tx: Transaction) -> None:
        assert ctx.app is not None and timeline is not None
        inputs = _inputs(ctx.app, job.project_id, job.recap_project_id, timeline.version)
        if sha256_json(inputs) != job.input_hash:
            raise ValidationFailed("Timeline inputs changed")
        publish_video(ctx, tx, artifact, inputs)
        tx.conn.execute(
            """UPDATE recap_timelines SET status='ready',output_artifact_id=?
            WHERE recap_project_id=? AND version=?""",
            (artifact.id, job.recap_project_id, timeline.version),
        )

    return RecapHandlerOutcome(checkpoint={"artifact_id": artifact.id}, publish=publish)
