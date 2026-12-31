from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from sqlite3 import Connection
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from frameflow.ai.connections import get_connection, require_enabled
from frameflow.ai.recap_prompts import build_script_prompt
from frameflow.ai.runtime import generate_turn
from frameflow.db.repositories.recap import get_recap_script, insert_script_version
from frameflow.domain.enums import RecapScriptStatus
from frameflow.domain.hashing import sha256_json
from frameflow.domain.recap import RecapScript
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, ValidationFailed
from frameflow.security.paths import resolve_project_path


class Segment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    text: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class Response(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    segments: list[Segment] = Field(min_length=1)


def parse_provider_script(raw: str) -> list[dict[str, Any]]:
    try:
        segments = Response.model_validate_json(raw).model_dump()["segments"]
    except (ValidationError, TypeError):
        raise ValidationFailed("Malformed script JSON") from None
    if any(s["start_ms"] >= s["end_ms"] for s in segments):
        raise ValidationFailed("Invalid script timing")
    return cast(list[dict[str, Any]], segments)


@dataclass(frozen=True)
class ScriptValidation:
    valid: bool
    needs_review: bool
    blocking: bool
    errors: list[str]
    speed_factor: float


def _scenes(scene_map: dict[str, Any] | list[Any]) -> list[dict[str, Any]]:
    scenes = scene_map["scenes"] if isinstance(scene_map, dict) else scene_map
    return [
        dict(
            s,
            scene_id=str(s.get("scene_id", s.get("id", i))),
            budget_chars=(s["end_ms"] - s["start_ms"]) * 14 // 1000,
        )
        for i, s in enumerate(scenes, 1)
    ]


def validate_script_segments(
    script: Any, scene_map: dict[str, Any] | list[Any], duration_ms: int
) -> ScriptValidation:
    segments = getattr(script, "scene_segments", script)
    if isinstance(segments, dict):
        segments = segments.get("segments")
    scenes = _scenes(scene_map)
    errors = []
    speed = 1.0
    try:
        segments = parse_provider_script(json.dumps({"segments": segments}))
    except ValidationFailed:
        return ScriptValidation(False, True, True, ["Malformed segments"], 1.0)
    keys = ("scene_id", "start_ms", "end_ms")
    if [[s[k] for k in keys] for s in scenes] != [[s[k] for k in keys] for s in segments]:
        errors.append("Missing or mismatched scene coverage")
    end = 0
    for s in segments:
        if s["start_ms"] < end or s["end_ms"] > duration_ms:
            errors.append("Scene out of bounds")
        end = s["end_ms"]
        speed = max(speed, len(s["text"]) * 1000 / (14 * (end - s["start_ms"])))
    if speed > 1.2:
        errors.append("Shorten narration")
    return ScriptValidation(not errors, bool(errors), bool(errors), errors, min(speed, 1.2))


def _source(ctx: Any, item_id: str) -> Any:
    row = (
        ctx.db.connection()
        .execute(
            """
        SELECT i.*,p.project_id,pr.root_path,u.scene_map_json,u.transcript_artifact_id,u.config_hash AS provider_hash,
        a.rel_path,a.sha256,(SELECT coalesce(max(version),0) FROM recap_scripts WHERE recap_item_id=i.id) AS version
        FROM recap_items i JOIN recap_projects p ON p.id=i.recap_project_id
        JOIN projects pr ON pr.id=p.project_id
        LEFT JOIN recap_understanding u ON u.recap_item_id=i.id
        LEFT JOIN recap_artifacts a ON a.id=u.transcript_artifact_id AND a.item_id=i.id
        AND a.project_id=p.project_id AND a.recap_project_id=p.id AND a.kind='transcript' AND a.status='ready'
        WHERE i.id=?""",
            (item_id,),
        )
        .fetchone()
    )
    if not row:
        raise NotFound("Item not found")
    if not row["rel_path"] or not row["duration_ms"]:
        raise ValidationFailed("Understanding and duration required")
    return row


def _current(ctx: Any, script_id: str) -> tuple[Any, RecapScript]:
    old = get_recap_script(ctx.db.connection(), script_id)
    if not old:
        raise NotFound("Script not found")
    row = _source(ctx, old.recap_item_id)
    # Versions written by the current service carry their metadata alongside
    # the segments.  Accept older rows that stored the bare segment list so a
    # user can still create a new immutable version from them.
    if isinstance(old.scene_segments, list):
        old = old.model_copy(update={"scene_segments": {"segments": old.scene_segments}})
    if not isinstance(old.scene_segments, dict):
        raise ValidationFailed("Stale script")
    return row, old


def require_approved_script(ctx: Any, item_id: str, script_id: str) -> RecapScript:
    row, old = _current(ctx, script_id)
    latest = (
        ctx.db.connection()
        .execute(
            "SELECT max(version) AS version FROM recap_scripts WHERE recap_item_id=?",
            (old.recap_item_id,),
        )
        .fetchone()["version"]
    )
    metadata = cast(dict[str, Any], old.scene_segments)
    if metadata.get("transcript_artifact_id") != row["transcript_artifact_id"]:
        raise ValidationFailed("Current approved script required")
    # The artifact row is the recorded source hash.  Verify the bytes too so
    # an externally modified transcript cannot keep an old approval alive.
    path = resolve_project_path(Path(row["root_path"]), row["rel_path"])
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != row["sha256"]:
        raise ValidationFailed("Current approved script required")
    if metadata.get("transcript_sha256", row["sha256"]) != row["sha256"]:
        raise ValidationFailed("Current approved script required")
    if metadata.get("provider_hash", row["provider_hash"]) != row["provider_hash"]:
        raise ValidationFailed("Current approved script required")
    if (
        row["id"] != item_id
        or old.status != "approved"
        or old.version != latest
        or not validate_script_segments(
            old, json.loads(row["scene_map_json"]), row["duration_ms"]
        ).valid
    ):
        raise ValidationFailed("Current approved script required")
    if old.text != " ".join(s["text"] for s in metadata["segments"]):
        raise ValidationFailed("Script text does not match its approved scenes")
    return old


def _save(
    ctx: Any,
    row: Any,
    style: str,
    segments: list[dict[str, Any]],
    metadata: dict[str, Any],
    model: str | None,
    prompt_hash: str | None,
    approve: bool = False,
) -> RecapScript:
    validation = validate_script_segments(
        segments, json.loads(row["scene_map_json"]), row["duration_ms"]
    )
    status = (
        RecapScriptStatus.approved
        if approve and validation.valid
        else (RecapScriptStatus.draft if validation.valid else RecapScriptStatus.needs_review)
    )
    with ctx.db.transaction() as tx:
        if (
            tx.conn.execute("SELECT revision FROM recap_items WHERE id=?", (row["id"],)).fetchone()[
                0
            ]
            != row["revision"]
        ):
            raise ValidationFailed("Stale script input")
        script = RecapScript(
            id=new_id(),
            recap_item_id=row["id"],
            version=row["version"] + 1,
            language="vi",
            style=style,
            text=" ".join(s["text"] for s in segments),
            scene_segments=dict(
                metadata,
                segments=segments,
                validation=asdict(validation),
                transcript_artifact_id=row["transcript_artifact_id"],
                transcript_sha256=row["sha256"],
            ),
            status=status,
            model_id=model,
            prompt_hash=prompt_hash,
            created_at=tx.now_iso,
        )
        for table in ("recap_narrations", "recap_renders"):
            tx.conn.execute(
                f"UPDATE {table} SET status='stale' WHERE recap_item_id=?", (row["id"],)
            )
        tx.conn.execute(
            "UPDATE recap_items SET status=? WHERE id=?",
            ("scripted" if status == RecapScriptStatus.approved else "needs_review", row["id"]),
        )
        return insert_script_version(tx, row["project_id"], row["recap_project_id"], script)


def edit_script(
    ctx: Any,
    script_id: str,
    scene_segments: list[dict[str, Any]] | None = None,
    approve: bool = False,
    text: str | None = None,
) -> RecapScript:
    if not isinstance(approve, bool):
        raise ValidationFailed("approve must be a boolean")
    row, old = _current(ctx, script_id)
    segments = (
        cast(dict[str, Any], old.scene_segments)["segments"]
        if scene_segments is None
        else parse_provider_script(json.dumps({"segments": scene_segments}))
    )
    derived_text = " ".join(s["text"] for s in segments)
    if text is not None and text != derived_text:
        raise ValidationFailed("text must match the approved scene segments")
    if old.version != row["version"]:
        raise ValidationFailed("Script is stale. Edit the latest version.")
    valid = validate_script_segments(
        segments, json.loads(row["scene_map_json"]), row["duration_ms"]
    ).valid
    requested_status = (
        RecapScriptStatus.approved
        if approve and valid
        else RecapScriptStatus.draft
        if valid
        else RecapScriptStatus.needs_review
    )
    if (
        segments == cast(dict[str, Any], old.scene_segments)["segments"]
        and derived_text == old.text
        and old.status == requested_status
    ):
        return old
    return _save(
        ctx,
        row,
        old.style,
        segments,
        cast(dict[str, Any], old.scene_segments),
        old.model_id,
        old.prompt_hash,
        approve,
    )


def _generate(
    ctx: Any,
    row: Any,
    style: str,
    connection_id: str | None,
    previous: list[dict[str, Any]] | None = None,
    instructions: str = "",
) -> RecapScript:
    if not connection_id:
        raise ValidationFailed("AI connection required")
    connection = require_enabled(get_connection(ctx, connection_id))
    path = resolve_project_path(Path(row["root_path"]), row["rel_path"])
    if not path.is_file() or sha256(data := path.read_bytes()).hexdigest() != row["sha256"]:
        raise ValidationFailed("Transcript changed")
    evidence = json.loads(data)
    scenes = _scenes(json.loads(row["scene_map_json"]))
    if not scenes or not evidence["cues"]:
        raise ValidationFailed("Source evidence required")
    messages = build_script_prompt(
        source_language=evidence["language"],
        scenes=scenes,
        transcript=evidence["cues"],
        style=style,
    )
    if previous:
        messages[-1]["content"] += json.dumps(
            {"previous": previous, "instructions": instructions}, ensure_ascii=False
        )
    outputs = []
    for attempt in range(2):
        turn = generate_turn(
            ctx, connection_id, messages, [], expected_revision=connection.revision, timeout_s=300
        )
        raw = turn.assistant_message.get("content")
        if turn.tool_calls or not isinstance(raw, str):
            raise ValidationFailed("Expected JSON only")
        segments = parse_provider_script(raw)
        outputs.append(raw)
        validation = validate_script_segments(segments, scenes, row["duration_ms"])
        if attempt or "Shorten narration" not in validation.errors:
            break
        messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": "Rút ngắn từng cảnh theo budget_chars, giữ nguyên mốc thời gian.",
            },
        ]
    return _save(
        ctx,
        row,
        style,
        segments,
        {
            "connection_id": connection_id,
            "raw_provider_text": raw,
            "attempts": outputs,
            "provider_hash": row["provider_hash"],
        },
        connection.model,
        sha256_json(messages),
    )


def draft_script(ctx: Any, item_id: str, style: str, connection_id: str | None) -> RecapScript:
    return _generate(ctx, _source(ctx, item_id), style, connection_id)


def regenerate_script(ctx: Any, script_id: str, instructions: str) -> RecapScript:
    row, old = _current(ctx, script_id)
    if old.version != row["version"]:
        raise ValidationFailed("Script is stale. Regenerate the latest version.")
    return _generate(
        ctx,
        row,
        old.style,
        cast(dict[str, Any], old.scene_segments)["connection_id"],
        cast(dict[str, Any], old.scene_segments)["segments"],
        instructions,
    )


def _next_version(conn: Connection, item_id: str) -> int:
    row = conn.execute(
        "SELECT coalesce(max(version),0)+1 AS v FROM recap_scripts WHERE recap_item_id=?",
        (item_id,),
    ).fetchone()
    return int(row["v"])
