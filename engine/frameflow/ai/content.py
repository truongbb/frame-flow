"""Fenced AI segment mutations and versioned, independent spoken text."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from frameflow.ai.runs import _scoped, assert_run_write, leased_run, update_step
from frameflow.ai.schemas import SpeechUtterance
from frameflow.api.schemas.editor import SegmentCommand
from frameflow.db.connection import Transaction
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.extractions import get_extraction_config, insert_extraction
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project, set_active_extraction
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ExtractionMode, ExtractionStatus
from frameflow.domain.extraction import Extraction
from frameflow.domain.hashing import canonical_json, sha256_bytes
from frameflow.domain.segment import Segment, validate_active_segments
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import (
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
    SourceNotReady,
    ValidationFailed,
)
from frameflow.jobs.batch_status import refresh_batch_status
from frameflow.media.extraction.document import ExtractionDocument, write_extraction_document
from frameflow.security.paths import resolve_project_path
from frameflow.services.editor.commands import CommandResult, apply_segment_commands
from frameflow.services.editor.save import persist_segment_changes
from pydantic import TypeAdapter, ValidationError

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

_COMMANDS = TypeAdapter(list[SegmentCommand])
_UTTERANCES = TypeAdapter(list[SpeechUtterance])


def _previous(
    tx: Transaction, run: dict[str, Any], command_id: str, kind: str
) -> dict[str, Any] | None:
    leased_run(tx, run)
    row = tx.conn.execute(
        "SELECT kind, result FROM ai_content_revisions WHERE run_id=? AND command_id=?",
        (run["id"], command_id),
    ).fetchone()
    if row is None:
        return None
    if row["kind"] != kind:
        raise InvalidStateTransition("The AI command id already belongs to another operation")
    return cast(dict[str, Any], json.loads(row["result"]))


def _record(
    tx: Transaction,
    run: dict[str, Any],
    command_id: str,
    kind: str,
    base_source: SourceVideo,
    reason: str,
    evidence_ids: list[str],
    before: object,
    after: object,
    result: dict[str, Any],
    *,
    actor: str = "ai",
    reverts_command_id: str | None = None,
) -> None:
    tx.conn.execute(
        """INSERT INTO ai_content_revisions (
            run_id, source_id, command_id, actor, kind, base_editor_revision,
            base_extraction_id, reason, evidence_ids, before_value, after_value, result,
            reverts_command_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run["id"],
            run["source_id"],
            command_id,
            actor,
            kind,
            base_source.editor_revision,
            base_source.active_extraction_id,
            reason,
            json.dumps(evidence_ids),
            json.dumps(before),
            json.dumps(after),
            json.dumps(result),
            reverts_command_id,
            tx.now_iso,
        ),
    )


def _changed_rows(before: list[Segment], after: list[Segment]) -> list[dict[str, Any]]:
    old = {segment.id: segment for segment in before}
    return [segment.model_dump(mode="json") for segment in after if old.get(segment.id) != segment]


def _create_extraction(
    tx: Transaction,
    run: dict[str, Any],
    source: SourceVideo,
    extraction_id: str,
    segments: list[Segment],
    evidence_ids: list[str],
) -> None:
    project = get_project(tx.conn, run["project_id"])
    if project is None:
        raise NotFound("Project not found")
    if source.source_hash is None:
        raise SourceNotReady("AI extraction needs an ingested source")
    config = get_extraction_config(tx.conn, source.id)
    model = run["connection_snapshot"]["model"]
    provenance = {
        "actor": "ai",
        "run_id": run["id"],
        "evidence_ids": evidence_ids,
        "connection_revision": run["connection_revision"],
    }
    document = ExtractionDocument(
        extraction_id=extraction_id,
        source_video_id=source.id,
        source_hash=source.source_hash,
        mode=ExtractionMode.hybrid,
        config=provenance,
        models=[{"name": model}],
        asr_input=None,
        segments=[segment.model_dump(mode="json") for segment in segments],
        unmatched_ocr=[],
        warnings=[],
        confidence_summary={},
    )
    rel = f".frameflow/ai/{source.id}/extraction-{extraction_id}.json"
    path = resolve_project_path(Path(project.root_path), rel)
    digest = write_extraction_document(document, path)
    tx.on_rollback(lambda: path.unlink(missing_ok=True))
    artifact = Artifact(
        id=new_id(),
        project_id=project.id,
        source_video_id=source.id,
        kind=ArtifactKind.extraction,
        path=rel,
        sha256=digest,
        size_bytes=path.stat().st_size,
        producer_step="ai_extract",
        producer_config_hash=sha256_bytes(canonical_json(provenance)),
        created_at=tx.now_iso,
    )
    insert_artifact(tx, artifact)
    insert_extraction(
        tx,
        Extraction(
            id=extraction_id,
            source_video_id=source.id,
            mode=ExtractionMode.hybrid,
            model_name=model,
            config_revision=config.revision if config else 1,
            status=ExtractionStatus.complete,
            result_artifact_id=artifact.id,
            created_at=tx.now_iso,
        ),
    )


def _command_errors(exc: ValidationError, limit: int = 5) -> str:
    parts = []
    for err in exc.errors()[:limit]:
        loc = list(err["loc"])
        index = loc.pop(0) if loc and isinstance(loc[0], int) else None
        if loc and loc[0] in ("create", "patch", "split", "delete", "merge"):
            loc.pop(0)  # the union tag pydantic adds after the index
        where = f"commands[{index}]" if index is not None else "commands"
        field = ".".join(str(p) for p in loc)
        message = err["msg"]
        if field == "draft_id":
            message += " (use draft:<name>, e.g. draft:latte)"
        parts.append(f"{where}.{field}: {message}" if field else f"{where}: {message}")
    more = exc.error_count() - len(parts)
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


def _only_translates(before: Segment, after: Segment) -> bool:
    return bool((after.translated_text or "").strip()) and all(
        getattr(before, field) == getattr(after, field)
        for field in ("source_text", "start_ms", "end_ms", "voice_enabled")
    )


def _ai_translated_locks(
    conn: sqlite3.Connection, source_id: str, active: list[Segment]
) -> dict[str, dict[str, Any]]:
    """The owner-locked, untranslated form of each cue whose translation is still the AI's.

    Approving or correcting an extraction locks what the owner saw: the source text, its
    timing and its voice setting. The missing translation must not stop the run, so the AI
    may write it. Its change moves the cue out of "approved", and this history is what keeps
    the source locked from then on. It ends when anyone else changes the cue: from there the
    cue's own state says what is locked.
    """
    # An owner edit always moves user_edited_at, even when it ends in the AI's own words.
    found: dict[str, tuple[dict[str, Any], tuple[str, str | None]]] = {}
    for before, after in conn.execute(
        "SELECT before_value, after_value FROM ai_content_revisions "
        "WHERE source_id=? AND kind='segments' ORDER BY rowid",
        (source_id,),
    ):
        written = {
            row["id"]: (row["content_hash"], row["user_edited_at"]) for row in json.loads(after)
        }
        for row in json.loads(before):
            earlier = found.pop(row["id"], None)
            if row["id"] not in written:
                continue
            if earlier and earlier[1] == (row["content_hash"], row["user_edited_at"]):
                found[row["id"]] = (earlier[0], written[row["id"]])
            elif not (row["translated_text"] or "").strip() and (
                row["review_status"] == "approved" or row["user_edited_at"] is not None
            ):
                found[row["id"]] = (row, written[row["id"]])
    return {
        row.id: found[row.id][0]
        for row in active
        if row.id in found and found[row.id][1] == (row.content_hash, row.user_edited_at)
    }


def apply_segment_changes(
    ctx: AppContext,
    run: dict[str, Any],
    commands: list[dict[str, Any]],
    reason: str,
    evidence_ids: list[str],
    command_id: str,
) -> dict[str, Any]:
    if not commands or len(commands) > 5000 or not reason.strip() or not command_id:
        raise ValidationFailed("AI segment changes require commands, a reason and a command id")
    try:
        validated = _COMMANDS.validate_python(commands)
    except ValidationError as exc:
        # Name each bad field so the AI can repair it instead of resending the same commands.
        raise ValidationFailed(f"Invalid AI segment commands: {_command_errors(exc)}") from exc
    with ctx.db.transaction() as tx:
        previous = _previous(tx, run, command_id, "segments")
        if previous is not None:
            return previous
        source = assert_run_write(tx, run)
        extraction_id = source.active_extraction_id or new_id()
        active = list_active_segments(tx.conn, extraction_id) if source.active_extraction_id else []
        if any(cmd.op == "patch" and cmd.review_status == "approved" for cmd in validated):
            raise ValidationFailed("Only the editor can approve a segment")
        try:
            result = apply_segment_commands(
                active,
                validated,
                extraction_id=extraction_id,
                source_video_id=source.id,
                duration_ms=source.duration_ms,
                now_iso=tx.now_iso,
                mark_user_edits=False,
            )
        except ValidationFailed as exc:
            fields = "; ".join(
                f"{key}: {', '.join(messages)}" for key, messages in exc.field_errors.items()
            )
            raise ValidationFailed(
                f"{exc.message}. Re-read get_source_context and resend only current segment IDs"
                + (f" ({fields})" if fields else ""),
                field_errors=exc.field_errors,
                details={"recovery_action": "refresh_source_context"},
            ) from exc
        # Set at run creation from user-authored text only (runs.user_opts_in), never from
        # the goal, which can carry AI-written issue text.
        allow_user_edits = bool((run.get("checkpoint") or {}).get("allow_user_edits"))
        ai_translated = _ai_translated_locks(tx.conn, source.id, active)

        def is_locked(user_edited_at: str | None, review_status: str) -> bool:
            return review_status == "approved" or (
                user_edited_at is not None and not allow_user_edits
            )

        locked, translatable = set(), set()
        for row in active:
            held = is_locked(row.user_edited_at, row.review_status)
            earlier = ai_translated.get(row.id)
            if held or (earlier and is_locked(earlier["user_edited_at"], earlier["review_status"])):
                locked.add(row.id)
            if not (row.translated_text or "").strip() or (
                earlier and row.review_status != "approved"
            ):
                translatable.add(row.id)  # nothing of the owner's to overwrite there
        original = {row.id: row for row in active}
        touched = set(result.tombstoned_ids) | {
            row.id
            for row in result.updated
            if any(
                getattr(row, field) != getattr(original[row.id], field)
                for field in ("content_hash", "review_status", "translation_status")
            )
            and not (row.id in translatable and _only_translates(original[row.id], row))
        }
        if conflicts := sorted(locked & touched):
            # Cite what the model sees in get_source_context: segment ids and raw ordinals.
            listed = ", ".join(
                f"{row.id} (ordinal {row.ordinal})"
                for row in sorted(active, key=lambda r: r.ordinal)
                if row.id in conflicts
            )
            raise InvalidStateTransition(
                f"Segments {listed} were edited by the user or approved, and are locked; "
                "resend the batch without them (AI changes would overwrite user-edited segments). "
                "A locked segment without a translation accepts a patch with only translated_text",
                details={"segment_ids": conflicts},
            )
        revision = source.editor_revision
        if result.updated or result.created or result.tombstoned_ids:
            revision = cas_editor_revision(
                tx,
                source.id,
                expected_editor_revision=source.editor_revision,
                expected_active_extraction_id=source.active_extraction_id,
            )
            if source.active_extraction_id is None:
                _create_extraction(tx, run, source, extraction_id, result.segments, evidence_ids)
                set_active_extraction(tx, source.id, extraction_id)
            persist_segment_changes(tx, source, active, result, mark_user_edits=False)
            if source.batch_id and (
                result.review_status_changed or result.created or result.tombstoned_ids
            ):
                refresh_batch_status(tx, source.batch_id)
            update_step(tx, run, expected_editor_revision=revision)
        response = {"applied_revision": revision, "id_map": result.id_map}
        final = list_active_segments(tx.conn, extraction_id)
        _record(
            tx,
            run,
            command_id,
            "segments",
            source,
            reason,
            evidence_ids,
            _changed_rows(final, active),
            _changed_rows(active, final),
            response,
        )
        return response


def _latest_plan(conn: sqlite3.Connection, source: SourceVideo) -> dict[str, Any]:
    row = conn.execute(
        "SELECT revision, editor_revision, utterances FROM ai_speech_plans "
        "WHERE source_id=? ORDER BY revision DESC LIMIT 1",
        (source.id,),
    ).fetchone()
    if row is None:
        return {"revision": 0, "editor_revision": None, "utterances": [], "stale": False}
    return {
        "revision": row["revision"],
        "editor_revision": row["editor_revision"],
        "utterances": json.loads(row["utterances"]),
        "stale": row["editor_revision"] != source.editor_revision,
    }


def _carry_voice(
    tx: Transaction,
    run: dict[str, Any],
    source: SourceVideo,
    before: dict[str, Any],
    utterances: list[dict[str, Any]],
) -> bool:
    """Move an unchanged speech plan and its voice to the current editor revision.

    Only when the plan's newest voice track was made with the voice settings the video has now
    (same text, voice, seed and fit): a changed voice or fitting still synthesizes again."""
    from frameflow.ai.media_bridge import voice_matches_settings
    from frameflow.services.ai_voice import carry_ai_voice_forward

    track = tx.conn.execute(
        "SELECT * FROM ai_voice_tracks WHERE source_id=? AND editor_revision=? "
        "AND speech_revision=? ORDER BY rowid DESC LIMIT 1",
        (source.id, before["editor_revision"], before["revision"]),
    ).fetchone()
    if track is None or not voice_matches_settings(tx.conn, run, source, utterances, track):
        return False
    carry_ai_voice_forward(
        tx.conn,
        source.id,
        old_revision=before["editor_revision"],
        new_revision=source.editor_revision,
    )
    return True


def get_speech_plan(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    conn = ctx.db.connection()
    if conn.in_transaction:
        return _scoped_plan(conn, run)
    with ctx.db.read() as conn:
        return _scoped_plan(conn, run)


def _scoped_plan(conn: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
    source = get_source_video_for_project(conn, run["source_id"], run["project_id"])
    if source is None:
        raise NotFound("Source not found")
    return _latest_plan(conn, source)


def name_segment_ids(conn: sqlite3.Connection, source_id: str, segments: Iterable[Segment]) -> set[str]:
    """Cues shown in a character name region ("label"): translated on screen, never spoken."""
    from frameflow.db.repositories.render_specs import name_region_ids

    names = name_region_ids(conn, source_id)
    return {s.id for s in segments if s.region_id is not None and s.region_id in names}


_PATCHABLE_UTTERANCE_FIELDS = frozenset(SpeechUtterance.model_fields) - {"id"}


def save_speech_plan(
    ctx: AppContext, run: dict[str, Any], utterances: list[dict[str, Any]], command_id: str
) -> dict[str, Any]:
    if not utterances or len(utterances) > 5000 or not command_id:
        raise ValidationFailed("AI speech planning requires utterances and a command id")
    return _write_speech_plan(ctx, run, command_id, utterances=utterances)


def update_speech_utterances(
    ctx: AppContext, run: dict[str, Any], changes: list[dict[str, Any]], command_id: str
) -> dict[str, Any]:
    """Change only the given utterances of the current speech plan.

    The patched plan goes through the same checks, revision and voice handling as a full
    ``save_speech_plan``; the result lists what changed instead of repeating the plan."""
    if not changes or len(changes) > 5000 or not command_id:
        raise ValidationFailed("Give the utterance changes: a list of {id, fields to change}")
    return _write_speech_plan(ctx, run, command_id, changes=changes)


def _patched_plan(
    current: list[dict[str, Any]], changes: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The plan with ``changes`` applied (several changes to one id apply in order)."""
    not_objects = [(n, c) for n, c in enumerate(changes) if not isinstance(c, dict)]
    if not_objects:
        raise ValidationFailed(
            "Each utterance change must be an object {id, fields to change}; not objects: "
            + "; ".join(f"#{n}={json.dumps(c, default=str, ensure_ascii=False)[:60]}"
                        for n, c in not_objects[:10])
        )
    by_id = {item["id"]: dict(item) for item in current}
    unknown = sorted({str(c.get("id")) for c in changes if c.get("id") not in by_id})
    if unknown:
        raise ValidationFailed(
            "Unknown utterance ids in changes: " + ", ".join(unknown[:50])
            + ". They are not in the current speech plan: read get_source_context, or send a "
            "full save_speech_plan to add or remove utterances.",
            details={"unknown_utterance_ids": unknown[:50], "unknown_count": len(unknown)},
        )
    for change in changes:
        bad = sorted(set(change) - _PATCHABLE_UTTERANCE_FIELDS - {"id"})
        if bad or len(change) < 2:
            raise ValidationFailed(
                f"Utterance change {change['id']!r} must set at least one of "
                f"{sorted(_PATCHABLE_UTTERANCE_FIELDS)}"
                + (f"; not allowed: {bad}" if bad else "")
            )
        by_id[change["id"]].update({k: v for k, v in change.items() if k != "id"})
    changed = [
        key for key, item in by_id.items() if item != next(c for c in current if c["id"] == key)
    ]
    return list(by_id.values()), changed



# A small overlap between neighbouring windows (or a last window a little past the video) is
# settled here instead of failing the whole save: the model used to stop and ask the user.
MAX_AUTO_TRIM_MS = 1500
MIN_WINDOW_MS = 300


def _settle_windows(ordered: list[Any], duration_ms: int | None) -> tuple[list[Any], list[str]]:
    out: list[Any] = []
    notes: list[str] = []
    for item in ordered:
        if out:
            prev = out[-1]
            overlap = prev.end_ms - item.start_ms
            if 0 < overlap <= MAX_AUTO_TRIM_MS and item.start_ms - prev.start_ms >= MIN_WINDOW_MS:
                out[-1] = prev.model_copy(update={"end_ms": item.start_ms})
                notes.append(f"{prev.id}: end {prev.end_ms} -> {item.start_ms} ms (overlapped {item.id})")
        if duration_ms is not None:
            past = item.end_ms - duration_ms
            if 0 < past <= MAX_AUTO_TRIM_MS and duration_ms - item.start_ms >= MIN_WINDOW_MS:
                notes.append(f"{item.id}: end {item.end_ms} -> {duration_ms} ms (video end)")
                item = item.model_copy(update={"end_ms": duration_ms})
        out.append(item)
    return out, notes

def _write_speech_plan(
    ctx: AppContext,
    run: dict[str, Any],
    command_id: str,
    *,
    utterances: list[dict[str, Any]] | None = None,
    changes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    patching = utterances is None
    validated: list[SpeechUtterance] = []
    if utterances is not None:
        try:
            validated = _UTTERANCES.validate_python(utterances)
        except ValidationError as exc:
            raise ValidationFailed("Invalid speech utterances") from exc
    with ctx.db.transaction() as tx:
        previous = _previous(tx, run, command_id, "speech")
        if previous is not None:
            return previous
        source = assert_run_write(tx, run)
        changed_ids: list[str] = []
        if patching:
            current = _latest_plan(tx.conn, source)
            merged, changed_ids = _patched_plan(current["utterances"], changes or [])
            try:
                validated = _UTTERANCES.validate_python(merged)
            except ValidationError as exc:
                raise ValidationFailed(
                    "Invalid speech utterance changes: "
                    + "; ".join(
                        f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5]
                    )
                ) from exc
        active = (
            {
                segment.id: segment
                for segment in list_active_segments(tx.conn, source.active_extraction_id)
            }
            if source.active_extraction_id
            else {}
        )
        # Character name cards are shown, never spoken, whatever their cue's own flag says.
        names = name_segment_ids(tx.conn, source.id, active.values())
        voiced = {key for key, segment in active.items() if segment.voice_enabled and key not in names}
        seen: set[str] = set()
        ids: set[str] = set()
        last_end = 0
        last_id: str | None = None
        ordered, adjusted = _settle_windows(
            sorted(validated, key=lambda item: (item.start_ms, item.end_ms, item.id)),
            source.duration_ms,
        )
        referenced = {ref for item in ordered for ref in item.segment_ids}
        spoken = {ref for item in ordered if item.voice_enabled for ref in item.segment_ids}
        unknown = sorted(referenced - active.keys())
        missing = sorted(voiced - spoken)
        if unknown or missing:
            message = (
                "Speech plan references inactive or unknown segments" if unknown
                else "Speech plan must cover all voice-enabled segments"
            )
            raise ValidationFailed(
                f"{message}. Read get_source_context and rebuild the complete speech plan with "
                "current segment IDs; do not delete subtitles merely to satisfy coverage.",
                details={
                    "recovery_action": "refresh_source_context",
                    "unknown_segment_ids": unknown[:50],
                    "missing_segment_ids": missing[:50],
                    "unknown_segment_count": len(unknown),
                    "missing_segment_count": len(missing),
                },
            )
        for item in ordered:
            refs = set(item.segment_ids)
            if item.id in ids or len(refs) != len(item.segment_ids):
                raise ValidationFailed("Speech plan contains duplicate segment or utterance ids")
            if item.end_ms <= item.start_ms:
                problem = f"ends at {item.end_ms} ms, not after its start {item.start_ms} ms"
            elif item.start_ms < last_end:
                problem = (
                    f"starts at {item.start_ms} ms, before the previous utterance {last_id} "
                    f"ends at {last_end} ms"
                )
            elif source.duration_ms is not None and item.end_ms > source.duration_ms:
                problem = f"ends at {item.end_ms} ms, after the video ends at {source.duration_ms} ms"
            else:
                problem = ""
            if problem:
                # Name the utterance and the fix: a vague message made the model guess at rules
                # that do not exist (a window may run past its cue into the following gap).
                raise ValidationFailed(
                    f"Speech utterance {item.id} {problem}. Utterance windows must not overlap "
                    "each other or run past the video; a window may extend past its own cue into "
                    "the silence before the next utterance. Fix only these windows with "
                    "update_speech_utterances (start_ms/end_ms) and keep everything else.",
                    details={
                        "utterance_id": item.id,
                        "previous_utterance_id": last_id,
                        "start_ms": item.start_ms,
                        "end_ms": item.end_ms,
                        "previous_end_ms": last_end,
                    },
                )
            if item.voice_enabled and refs & names:
                raise ValidationFailed(
                    "Character name captions are never voiced: leave them out of spoken utterances",
                    details={"name_segment_ids": sorted(refs & names)[:50]},
                )
            if item.voice_enabled and (
                not item.spoken_text or any(ref not in voiced for ref in refs)
            ):
                raise ValidationFailed("Speech utterance enables voice for a disabled or empty cue")
            if item.voice_enabled:
                seen.update(refs)
            ids.add(item.id)
            last_end = item.end_ms
            last_id = item.id
        before = _latest_plan(tx.conn, source)
        after = [item.model_dump(mode="json") for item in ordered]
        revision = before["revision"]
        if before["stale"] and before["utterances"] == after and _carry_voice(
            tx, run, source, before, after
        ):
            # A timing-only or style-only subtitle edit left what is said unchanged: the plan and
            # its voice stay current instead of being synthesized again.
            pass
        elif before["stale"] or before["utterances"] != after:
            revision += 1
            tx.conn.execute(
                "INSERT INTO ai_speech_plans VALUES (?, ?, ?, ?, ?, ?)",
                (
                    source.id,
                    revision,
                    source.editor_revision,
                    run["id"],
                    json.dumps(after),
                    tx.now_iso,
                ),
            )
            mark_voice_track_stale(tx, source.id)
        response: dict[str, Any] = {
            **({"auto_adjusted": adjusted} if adjusted else {}),
            "revision": revision,
            "applied_revision": source.editor_revision,
        }
        if patching:
            # The plan was not sent whole, so it is not returned whole either.
            response["changed_ids"] = changed_ids
            response["utterance_count"] = len(after)
        else:
            response["utterances"] = after
        _record(
            tx,
            run,
            command_id,
            "speech",
            source,
            "AI speech plan",
            [],
            before["utterances"],
            after,
            response,
        )
        return response


def _history_row(row: sqlite3.Row) -> dict[str, Any]:
    value = dict(row)
    value["before"] = json.loads(value.pop("before_value"))
    value["after"] = json.loads(value.pop("after_value"))
    for key in ("evidence_ids", "result"):
        value[key] = json.loads(value[key])
    return value


def list_changes(ctx: AppContext, project_id: str, run_id: str) -> list[dict[str, Any]]:
    with ctx.db.read() as conn:
        _scoped(conn, project_id, run_id)
        return [
            _history_row(row)
            for row in conn.execute(
                "SELECT * FROM ai_content_revisions WHERE run_id=? ORDER BY rowid DESC", (run_id,)
            )
        ]


def _revert_segments(
    tx: Transaction, source: SourceVideo, record: dict[str, Any]
) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
    extraction_id = source.active_extraction_id
    if extraction_id is None or (
        record["base_extraction_id"] is not None and record["base_extraction_id"] != extraction_id
    ):
        raise InvalidStateTransition("The active extraction changed since the AI edit")
    active = list_active_segments(tx.conn, extraction_id)
    current = {segment.id: segment for segment in active}
    before = {row["id"]: Segment.model_validate(row) for row in record["before"]}
    after = {row["id"]: Segment.model_validate(row) for row in record["after"]}
    touched = before.keys() | after.keys()
    if not touched or any(current.get(key) != after.get(key) for key in touched):
        raise InvalidStateTransition("The edited subtitles changed after this AI command")
    if any(
        segment.extraction_id != extraction_id for segment in (*before.values(), *after.values())
    ):
        raise InvalidStateTransition("The AI edit belongs to a different extraction")

    retained = [segment for segment in active if segment.id not in touched]
    restored = [
        segment.model_copy(update={"updated_at": tx.now_iso}) for segment in before.values()
    ]
    combined = sorted(retained + restored, key=lambda row: (row.start_ms, row.end_ms, row.ordinal))
    resulting = [
        row.model_copy(update={"ordinal": ordinal}) for ordinal, row in enumerate(combined)
    ]
    validate_active_segments(resulting, source.duration_ms)
    # Removed cues still have their original durable rows. Updating them clears the tombstones.
    removed = list(after.keys() - before.keys())
    modified = [row for row in resulting if row != current.get(row.id)]
    changed = frozenset(row.id for row in modified)
    result = CommandResult(
        segments=resulting,
        updated=modified,
        created=[],
        tombstoned_ids=removed,
        id_map={},
        source_text_changed=changed,
        translated_text_changed=changed,
        timing_changed=changed,
        voice_enabled_changed=changed,
        review_status_changed=True,
    )
    revision = cas_editor_revision(
        tx,
        source.id,
        expected_editor_revision=source.editor_revision,
        expected_active_extraction_id=extraction_id,
    )
    persist_segment_changes(tx, source, active, result, mark_user_edits=False)
    if source.batch_id:
        refresh_batch_status(tx, source.batch_id)
    final = list_active_segments(tx.conn, extraction_id)
    return revision, _changed_rows(final, active), _changed_rows(active, final)


def _revert_speech(
    tx: Transaction, run: dict[str, Any], source: SourceVideo, record: dict[str, Any]
) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
    current = _latest_plan(tx.conn, source)
    if (
        current["stale"]
        or current["revision"] != record["result"]["revision"]
        or current["utterances"] != record["after"]
        or record["base_editor_revision"] != source.editor_revision
        or record["before"] == record["after"]
    ):
        raise InvalidStateTransition("The speech plan changed after this AI command")
    revision = int(current["revision"]) + 1
    prior = record["before"]
    tx.conn.execute(
        "INSERT INTO ai_speech_plans VALUES (?, ?, ?, ?, ?, ?)",
        (source.id, revision, source.editor_revision, run["id"], json.dumps(prior), tx.now_iso),
    )
    mark_voice_track_stale(tx, source.id)
    return revision, current["utterances"], prior


def revert_change(
    ctx: AppContext, project_id: str, run_id: str, command_id: str, expected_editor_revision: int
) -> dict[str, Any]:
    with ctx.db.transaction() as tx:
        run = _scoped(tx.conn, project_id, run_id)
        if run["state"] in {"queued", "running", "waiting_job"}:
            raise InvalidStateTransition("Pause or cancel the AI run before reverting a change")
        source = get_source_video_for_project(tx.conn, run["source_id"], project_id)
        if source is None:
            raise NotFound("Source not found")
        if source.editor_revision != expected_editor_revision:
            raise RevisionConflict(
                current_revision=source.editor_revision,
                current_active_extraction_id=source.active_extraction_id,
            )
        row = tx.conn.execute(
            "SELECT * FROM ai_content_revisions WHERE run_id=? AND command_id=? AND actor='ai'",
            (run_id, command_id),
        ).fetchone()
        if row is None:
            raise NotFound("AI change not found")
        if tx.conn.execute(
            "SELECT 1 FROM ai_runs WHERE source_id=? AND state IN ('queued','running','waiting_job')",
            (source.id,),
        ).fetchone():
            raise InvalidStateTransition("Another AI run is processing this source")
        already_reverted = tx.conn.execute(
            "SELECT 1 FROM ai_content_revisions WHERE run_id=? AND reverts_command_id=?",
            (run_id, command_id),
        ).fetchone()
        if already_reverted:
            raise InvalidStateTransition("This AI change has already been reverted")
        history = _history_row(row)
        kind = history["kind"]
        revert_id = new_id()
        result = {"kind": kind, "command_id": revert_id, "applied_revision": source.editor_revision}
        if kind == "segments":
            revision, before, after = _revert_segments(tx, source, history)
            result["applied_revision"] = revision
        elif kind == "speech":
            revision, before, after = _revert_speech(tx, run, source, history)
            result["speech_revision"] = revision
        else:
            raise InvalidStateTransition("This AI change does not support reverting")
        _record(
            tx,
            run,
            revert_id,
            kind,
            source,
            "User reverted an AI change",
            [],
            before,
            after,
            result,
            actor="user",
            reverts_command_id=command_id,
        )
        return result
