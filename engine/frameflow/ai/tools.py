"""Application tools: the model makes semantic decisions; the engine enforces scope."""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

from frameflow.ai import media_bridge as media
from frameflow.ai import setup_tools as setup
from frameflow.ai.prompts import workflow_prompt
from frameflow.db.repositories.segments import list_active_segments
from frameflow.errors import FrameFlowError, ValidationFailed

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


def _definition(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
            "additionalProperties": False,
        },
    }


_BOX = {
    "type": "object",
    "description": "Normalized frame box (0-1): x, y, width, height.",
    "properties": {k: {"type": "number"} for k in ("x", "y", "width", "height")},
    "required": ["x", "y", "width", "height"],
    "additionalProperties": False,
}


def _setup_definitions() -> list[dict[str, Any]]:
    return [
        _definition(
            "run_extraction",
            "Create subtitles from the video with OCR (burned-in text), ASR (speech) or hybrid. "
            "Returns a child job. The new set becomes active unless the user edited cues; then "
            "the run pauses for the user to approve it. OCR/hybrid need the subtitle region.",
            {"mode": {"type": "string", "enum": list(setup.EXTRACTION_MODES)}, "region": _BOX},
            ["mode"],
        ),
        _definition(
            "run_separation",
            "Separate background music from voices (child job) to keep the original music. "
            "When it is ready, music_mode sets how the mix uses the stems: background_only "
            "(default: drop the original voices, keep music) or background_plus_vocals.",
            {"music_mode": {"type": "string", "enum": list(setup.SEPARATION_MUSIC_MODES)}},
        ),
        _definition(
            "list_voice_references",
            "List the voice library's reference voices (3-15 s) with name, duration and transcript.",
        ),
        _definition(
            "select_voice_reference",
            "Use a voice from the voice library for this video's chosen voice engine (copied into the project).",
            {"asset_id": {"type": "string"}},
            ["asset_id"],
        ),
        _definition(
            "set_caption_regions",
            "Classify OCR caption tracks after inspecting recent source frames. dialogue: spoken "
            "subtitle lines (voiced). name: on-screen character name/introduction cards (name, "
            "age, relation or title shown next to a character); they are covered, translated and "
            "shown in their own style (bold yellow by default) but never voiced, and every "
            "selected name cue needs a Vietnamese translation. scene: signs, banners, posters, "
            "ads, shop signs, books, newspapers, packaging, product or screen text; never "
            "translated or covered. A track that mixes name cards with scene text: kind name and "
            "list only the name cues in cues.",
            {
                "regions": {"type": "array", "items": {"type": "object", "properties": {
                    "track_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["dialogue", "name", "scene"]},
                    "voice": {"type": "boolean", "description": "dialogue only; name is never voiced"},
                    "cues": {
                        "type": "array",
                        "description": "Optional: only these cues of the track (start_ms/end_ms copied from caption_tracks); the others stay visible, untranslated.",
                        "items": {"type": "object", "properties": {
                            "start_ms": {"type": "integer"}, "end_ms": {"type": "integer"},
                        }, "required": ["start_ms", "end_ms"]},
                    },
                    "style": {"type": "object", "description": "SubtitleStyle fields merged into the region's style"},
                    "translations": {
                        "type": "array",
                        "description": "Vietnamese text per cue: {start_ms, end_ms, text}",
                        "items": {"type": "object", "properties": {
                            "start_ms": {"type": "integer"}, "end_ms": {"type": "integer"}, "text": {"type": "string"},
                        }, "required": ["start_ms", "end_ms", "text"]},
                    },
                }, "required": ["track_id", "kind"], "additionalProperties": False}},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string"},
            },
            ["regions", "evidence_ids", "reason"],
        ),
        _definition(
            "set_subtitle_layout",
            "Set the subtitle box, style fields (merged into the current style) and masks for "
            "static logos or watermarks. Extraction already puts the box on the main caption "
            "region: every Vietnamese line shows there and only that region is blurred while "
            "captions show; captions elsewhere are left visible. When captions were detected "
            "the box stays on that region whatever subtitle_box says. User masks are kept; this call's masks replace the ones an earlier "
            "AI call added.",
            {
                "subtitle_box": _BOX,
                "masks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "rect": _BOX,
                            "mode": {"type": "string", "enum": ["blur", "solid"]},
                            "blur_radius": {"type": "integer", "minimum": 1, "maximum": 100},
                            "fill_rgba": {"type": "string", "description": "#RRGGBBAA"},
                        },
                        "required": ["rect", "mode"],
                        "additionalProperties": False,
                    },
                },
                "style": {
                    "type": "object",
                    "description": "SubtitleStyle fields, e.g. font_size_px, font_weight "
                    "(100-900 in steps of 100, 400 regular, 700 bold), primary_color "
                    "(#RRGGBBAA), outline_px, alignment (1-9), margin_vertical_px, "
                    "background_rgba (#RRGGBBAA box behind the text), background_shape "
                    "(square | rounded | pill) and background_radius_px (0-200, corner radius "
                    "in output pixels, used by rounded).",
                },
                "reason": {"type": "string"},
            },
            ["subtitle_box", "masks", "style", "reason"],
        ),
    ]


def tool_definitions() -> list[dict[str, Any]]:
    """The AI's tool set. A run stops at an approved preview: the user exports the final video."""
    extras = _setup_definitions()
    base = _base_definitions()
    tail = [d for d in base if d["name"] in ("request_review", "finish_run")]
    return [d for d in base if d not in tail] + extras + tail


def _base_definitions() -> list[dict[str, Any]]:
    string = {"type": "string"}
    strings = {"type": "array", "items": string}
    timestamp = {"type": "integer", "minimum": 0}
    return [
        _definition(
            "get_source_context",
            "Read current subtitles, source setup, speech plan and candidates.",
        ),
        _definition(
            "get_frames",
            "Inspect up to 8 source/output video frames at precise source timestamps.",
            {
                "timestamps_ms": {
                    "type": "array",
                    "items": timestamp,
                    "minItems": 1,
                    "maxItems": 8,
                },
                "artifact_id": string,
            },
            ["timestamps_ms"],
        ),
        _definition(
            "get_audio_excerpt",
            "Receive real source, candidate or rendered audio, maximum 30 seconds.",
            {
                "artifact_id": string,
                "candidate_id": string,
                "start_ms": timestamp,
                "end_ms": timestamp,
            },
        ),
        _definition(
            "apply_segment_changes",
            "Correct source text, translate, create/split/merge subtitle cues. "
            "Commands follow editor schema; patch/split/delete use id; create uses a unique "
            "draft_id of the form draft:<name> (letters, digits, - or _).",
            {
                "commands": {"type": "array", "items": {"type": "object"}},
                "reason": string,
                "evidence_ids": strings,
            },
            ["commands", "reason", "evidence_ids"],
        ),
        _definition(
            "save_speech_plan",
            "Save separate spoken text; full utterance plan (first save, or to add/remove "
            "utterances; use update_speech_utterances to change a few). "
            "Do not alter display subtitles merely to change phrasing for TTS.",
            {
                "utterances": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": string,
                            "segment_ids": strings,
                            "spoken_text": string,
                            "seed_variant": {"type": "integer", "minimum": 0, "maximum": 99},
                            "start_ms": timestamp,
                            "end_ms": timestamp,
                            "voice_enabled": {"type": "boolean"},
                        },
                        "required": [
                            "id",
                            "segment_ids",
                            "spoken_text",
                            "start_ms",
                            "end_ms",
                            "voice_enabled",
                        ],
                        "additionalProperties": False,
                    },
                }
            },
            ["utterances"],
        ),
        _definition(
            "update_speech_utterances",
            "Change only some utterances of the saved speech plan (e.g. seed_variant + 1 for one "
            "misread utterance, or new spoken_text) without sending the whole plan again. Each "
            "change is {id, ...fields to change}: spoken_text, seed_variant, voice_enabled, "
            "segment_ids, start_ms, end_ms. Same checks and revision as save_speech_plan. The "
            "result lists changed_ids, not the plan. Unknown ids are refused.",
            {
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": string,
                            "segment_ids": strings,
                            "spoken_text": string,
                            "seed_variant": {"type": "integer", "minimum": 0, "maximum": 99},
                            "start_ms": timestamp,
                            "end_ms": timestamp,
                            "voice_enabled": {"type": "boolean"},
                        },
                        "required": ["id"],
                        "additionalProperties": False,
                    },
                    "minItems": 1,
                }
            },
            ["changes"],
        ),
        _definition(
            "synthesize_utterances",
            "Generate actual voice with the video's saved TTS/reference. "
            "Returns a child job; unchanged raw audio is reused. Overflow needs speech repair.",
            {"utterance_ids": strings},
        ),
        _definition(
            "analyze_audio", "Read measured audio/timing reports. These do not prove naturalness."
        ),
        _definition(
            "review_audio_candidates",
            "Audio review of synthesized voice in one call: every candidate is listened to by "
            "parallel reviewer requests that compare the heard audio with its spoken_text "
            "(pronunciation, missing/extra words, tones, pace, clipping, cut-offs) and the audio "
            "reports are recorded for you. Default: all current candidates still needing audio "
            "review. Returns failed candidates (heard_text, issues) and not_reviewed IDs to "
            "send again. Use instead of get_audio_excerpt + record_review per candidate.",
            {"candidate_ids": strings},
        ),
        _definition(
            "record_review",
            "Record findings AFTER inspecting actual evidence. "
            "Audio review subject_id is candidate ID; preview/final subject_id is rendered artifact ID. "
            "Source/translation subject_id can be omitted. Never claim unobserved quality. "
            "For outcome pass, findings may only contain fixes already applied, each with "
            '"status": "resolved".',
            {
                "scope": {
                    "type": "string",
                    "enum": ["source", "translation", "audio", "preview", "final"],
                },
                "subject_id": string,
                "evidence_ids": strings,
                "outcome": {"type": "string", "enum": ["pass", "fail", "incomplete"]},
                "summary": string,
                "findings": {"type": "array", "items": {"type": "object"}},
            },
            ["scope", "evidence_ids", "outcome", "summary", "findings"],
        ),
        _definition("get_quality_report", "Read current revision's gates and unresolved issues."),
        _definition(
            "update_render_spec",
            "Adjust the subtitle style or logo masks using a complete valid render_spec (prefer "
            "patch_render_spec: it sends only what changes). The "
            "subtitle box and subtitle_cover are the user's choice and cannot be changed. "
            "Preserve user setup, logo, voice/reference and locked content. Every box "
            '(subtitle_box, masks[].rect, keyframes[].rect) is an object {"x", "y", "width", '
            '"height"} with values from 0 to 1, never a list. The mask named by '
            "subtitle_box_mask_id takes its rect from subtitle_box; its keyframes, when it has "
            "any, limit it to those times.",
            {"render_spec": {"type": "object"}, "reason": string},
            ["render_spec", "reason"],
        ),
        _definition(
            "patch_render_spec",
            "Preferred over update_render_spec for small corrections: send only what changes. "
            "patch is a partial render_spec merged into the current one (objects such as "
            "subtitle_style are merged field by field; a list such as masks is replaced only "
            "when you give it). Same rules as update_render_spec: the subtitle box, "
            "subtitle_cover and the subtitle mask are the user's choice. If a patch is refused "
            "for one of them, do not try again: request_review once. The result lists what "
            "changed.",
            {"patch": {"type": "object"}, "reason": string},
            ["patch", "reason"],
        ),
        _definition(
            "render_preview",
            "Render a preview using current subtitles and selected utterance track.",
        ),
        _definition(
            "inspect_preview",
            "Receive rendered sample frames and mixed audio for preview/final review.",
            {
                "artifact_id": string,
                "timestamps_ms": {"type": "array", "items": timestamp},
                "audio_start_ms": timestamp,
                "audio_end_ms": timestamp,
            },
            ["artifact_id", "timestamps_ms"],
        ),
        _definition(
            "request_review",
            "Pause for user review when media capability, facts or quality remain uncertain.",
            {"reason": string},
            ["reason"],
        ),
        _definition(
            "finish_run",
            "Check the quality gates. Finishing requires a reviewed preview, not model text.",
        ),
    ]


def _user_owned(
    ctx: AppContext, run: dict[str, Any], source: Any, active: list[Any], spec: Any
) -> dict[str, Any]:
    """What the user set by hand: the run keeps it, and the tools refuse to overwrite it."""
    allow_user_edits = bool((run.get("checkpoint") or {}).get("allow_user_edits"))
    locked = [
        s.id
        for s in active
        if s.review_status == "approved" or (s.user_edited_at is not None and not allow_user_edits)
    ]
    return {
        "locked_segment_ids": locked,
        "subtitle_style_fields": list(spec.user_style_fields) if spec else [],
        "subtitle_box": bool(spec and spec.subtitle_box_user_set),
        "audio_mix": setup.audio_mix_is_users(source, spec),
        "subtitle_region_changed_since_extraction": setup.subtitle_region_changed(
            ctx.db.connection(), source, spec
        ),
        "rules": (
            "Locked segments (edited or approved by the user) keep their source text, timing "
            "and translation; a locked cue without a translation still takes translated_text. "
            "User-set style fields and a user-set subtitle box are kept: set_subtitle_layout "
            "and update_render_spec leave them as they are. If audio_mix is true, the user chose "
            "the music mode and volumes: run_separation never changes them. Call it only when "
            "music_mode is a background mode and the source has no separation yet. Original "
            "voices heard under the Vietnamese voice are intended, not a defect. If "
            "subtitle_region_changed_since_extraction is true, the user moved the subtitle box "
            "after the subtitles were extracted: call run_extraction again for the new region."
        ),
    }


def _subtitle_problems(segments: list[Any]) -> list[dict[str, str]]:
    """Active cues the completion gate would refuse: not translated, or translated from old text."""
    return [
        {
            "segment_id": s.id,
            "problem": "no translation"
            if not (s.translated_text or "").strip()
            else f"translation is {s.translation_status}",
        }
        for s in segments
        if not s.translated_text or s.translation_status != "complete"
    ]


def _with_subtitle_problems(
    ctx: AppContext, run: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """Tell the model now what would stop it at the end, before it plans and voices the cues."""
    from frameflow.db.repositories.sources import get_source_video_for_project

    conn = ctx.db.connection()
    source = get_source_video_for_project(conn, run["source_id"], run["project_id"])
    active = source.active_extraction_id if source else None
    problems = _subtitle_problems(list_active_segments(conn, active)) if active else []
    if not problems:
        return result
    return {
        **result,
        "subtitle_problems": problems[:_MAX_LISTED_PROBLEMS],
        "subtitle_problem_count": len(problems),
        "next": "Fix these cues with apply_segment_changes before the speech plan and voices: the "
        "run cannot finish with them. If one is locked and refuses the change, request_review.",
    }


def source_context(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    _, source = media.scoped_source(ctx, run)
    active = (
        list_active_segments(ctx.db.connection(), source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    from frameflow.ai.content import get_speech_plan
    from frameflow.db.repositories.extractions import get_extraction
    from frameflow.db.repositories.render_specs import get_render_spec
    from frameflow.media.extraction.cover import restore_caption_rects

    spec = get_render_spec(ctx.db.connection(), source.id)
    extraction = (
        get_extraction(ctx.db.connection(), source.active_extraction_id)
        if source.active_extraction_id
        else None
    )
    return {
        "status": "ok",
        "source_id": source.id,
        "user_owned": _user_owned(ctx, run, source, active, spec.value if spec else None),
        "duration_ms": source.duration_ms,
        "editor_revision": source.editor_revision,
        "segments": [s.model_dump(mode="json") for s in active],
        "subtitle_problems": _subtitle_problems(active)[:_MAX_LISTED_PROBLEMS],
        "speech_plan": get_speech_plan(ctx, run),
        "candidates": media.candidate_views(ctx, run),
        "caption_tracks": extraction.confidence_summary.get("caption_tracks", [])
        if extraction
        else [],
        # What the render draws: static overlay lines (disclaimers, handles) are already left out
        # of the stored subtitle cover at render time, so the AI must not see them as defects.
        "render_spec": (
            restore_caption_rects(spec.value, extraction.confidence_summary)
            if extraction is not None else spec.value
        ).model_dump(mode="json") if spec else None,
        "localization_settings": source.localization_settings.model_dump(mode="json")
        if source.localization_settings
        else None,
        "command_schema": {
            "create": {
                "op": "create",
                "draft_id": "draft:new-1",
                "start_ms": 0,
                "end_ms": 1000,
                "source_text": "...",
                "translated_text": "...",
            },
            "patch": {"op": "patch", "id": "UUID", "source_text": "...", "translated_text": "..."},
            "note": "Use existing segment IDs; source text and translations are editable separately.",
        },
    }


_MAX_LISTED_PROBLEMS = 50
_DEFAULT_GOAL = "Prepare the source, localize it and approve a preview."
_VOICE_GOAL = (
    "The translation is approved. Plan speech, synthesize the voices, render a preview and "
    "approve it."
)


def _goal_for(run: dict[str, Any]) -> str:
    if (run.get("checkpoint") or {}).get("start_from") == "voice":
        return _VOICE_GOAL
    return _DEFAULT_GOAL


def initial_context(ctx: AppContext, run: dict[str, Any]) -> list[dict[str, Any]]:
    from frameflow.ai.local_listen import accepts
    from frameflow.ai.runs import run_voice_engine

    return [
        {
            "role": "system",
            "content": workflow_prompt(
                run_voice_engine(run, ctx.db.connection()),
                start_from=(run.get("checkpoint") or {}).get("start_from"),
                hears_audio=accepts(run, "audio"),
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "goal": run.get("goal") or _goal_for(run),
                    "source": source_context(ctx, run),
                    "limits": {"max_turns": run["max_turns"], "max_repairs": run["max_repairs"]},
                },
                ensure_ascii=False,
            ),
        },
    ]


def _latest_reports(ctx: AppContext, run: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    from frameflow.ai.content import get_speech_plan

    speech = get_speech_plan(ctx, run)
    rows = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_quality_reports WHERE run_id=? AND editor_revision=? ORDER BY rowid",
            (run["id"], run["expected_editor_revision"]),
        )
        .fetchall()
    )
    latest = {}
    for row in rows:
        if row["kind"] in ("source", "translation") or row["speech_revision"] == speech["revision"]:
            latest[(row["kind"], row["subject_id"])] = json.loads(row["report_json"])
    # Voice reused from an earlier run (see media.reused_voice_track) keeps the audio reviews
    # that run recorded for those exact candidates: the audio is byte-for-byte the same.
    reused = media.reused_voice_track(ctx, run)
    if reused is not None:
        for cid in json.loads(reused["candidates_json"]):
            if ("audio", cid) in latest:
                continue
            row = ctx.db.connection().execute(
                "SELECT report_json FROM ai_quality_reports WHERE run_id=? AND kind='audio' "
                "AND subject_id=? ORDER BY rowid DESC LIMIT 1",
                (reused["run_id"], cid),
            ).fetchone()
            if row is not None:
                latest[("audio", cid)] = json.loads(row["report_json"])
    return latest


def _seen_by_model(run: dict[str, Any], kind: str, metadata: dict[str, Any]) -> bool:
    """False for evidence of a kind this run's connection cannot take, unless sent as text."""
    from frameflow.ai.local_listen import DELIVERY, accepts

    if kind == "audio" and not accepts(run, "audio"):
        return metadata.get("delivery") == DELIVERY
    return kind != "frame" or accepts(run, "image")


def record_review(
    ctx: AppContext,
    run: dict[str, Any],
    *,
    scope: str,
    evidence_ids: list[str],
    outcome: str,
    summary: str,
    findings: list[dict[str, Any]],
    subject_id: str = "",
) -> dict[str, Any]:
    from frameflow.ai.content import get_speech_plan
    from frameflow.ai.runs import assert_run_write
    from frameflow.domain.types import new_id

    if scope not in ("source", "translation", "audio", "preview", "final") or outcome not in (
        "pass",
        "fail",
        "incomplete",
    ):
        raise ValidationFailed("Invalid quality review scope or outcome")
    if not evidence_ids or not summary.strip() or len(summary) > 4000 or len(findings) > 100:
        raise ValidationFailed("A review requires actual evidence and a short summary")
    speech = get_speech_plan(ctx, run)
    evidence = []
    for eid in set(evidence_ids):
        row = (
            ctx.db.connection()
            .execute("SELECT * FROM ai_evidence WHERE id=? AND run_id=?", (eid, run["id"]))
            .fetchone()
        )
        if row is None:
            raise ValidationFailed("Review evidence is missing, stale or outside this run")
        if row["editor_revision"] != run["expected_editor_revision"]:
            refresh = (
                "get_frames and get_audio_excerpt for the current source"
                if scope in ("source", "translation")
                else "get_audio_excerpt for the current candidate"
                if scope == "audio"
                else "inspect_preview for the current rendered output"
            )
            raise ValidationFailed(
                f"Review evidence is stale (revision {row['editor_revision']}; current "
                f"{run['expected_editor_revision']}). Call {refresh}, inspect the returned "
                "media in the next model turn, then record_review with the NEW evidence IDs. "
                "Do not retry these stale IDs. Saved subtitles and speech plans are retained."
            )
        if scope not in ("source", "translation") and row["speech_revision"] != speech["revision"]:
            raise ValidationFailed("Review evidence belongs to a different speech plan")
        metadata = json.loads(row["metadata_json"])
        if metadata.get("delegated_review"):
            # Heard by review_audio_candidates' reviewer, not by this model.
            raise ValidationFailed(
                "That audio was reviewed by review_audio_candidates. Call it again for the "
                "candidate, or listen yourself with get_audio_excerpt and use that evidence ID."
            )
        if metadata.get("unseen") or not _seen_by_model(run, row["kind"], metadata):
            # Rejected by the provider, or a kind this connection cannot take: never seen.
            raise ValidationFailed(
                "The model never received that evidence (the AI provider rejected it, or this "
                "connection cannot take that media). Use evidence it did receive: call "
                "get_audio_excerpt again for a local transcript, or request_review."
            )
        if metadata.get("created_turn", -1) >= run["turn_count"]:
            raise ValidationFailed("Inspect the returned media in a model turn before reviewing it")
        evidence.append((row, metadata))
    if scope in ("source", "translation"):
        if not any(
            row["kind"] == "frame" and row["subject_id"] == run["source_id"] for row, _ in evidence
        ):
            raise ValidationFailed("Source and translation reviews require source video frames")
        subject_id = run["source_id"]
    elif scope == "audio":
        candidates = {c["id"]: c for c in media.candidate_views(ctx, run)}
        candidate = candidates.get(subject_id)
        if candidate is None:
            raise ValidationFailed("Review a current audio candidate")
        intervals = sorted(
            (m["start_ms"], m["end_ms"])
            for r, m in evidence
            if r["kind"] == "audio" and m.get("candidate_id") == subject_id
        )
        end = 0
        for start, stop in intervals:
            if start > end + 100:
                break
            end = max(end, stop)
        target = candidate["fit"]["voice_end_ms"] - candidate["fit"]["voice_start_ms"]
        if end + 100 < min(target, candidate["duration_ms"]) or not intervals:
            raise ValidationFailed(
                "Listen to the complete candidate before recording audio quality"
            )
        if outcome == "pass" and candidate["status"] != "ready":
            raise ValidationFailed("A technically invalid or overflowing candidate cannot pass")
    else:
        if not any(
            r["kind"] == "frame" and m.get("input_artifact_id") == subject_id for r, m in evidence
        ):
            raise ValidationFailed("Preview/final review requires frames from that exact output")
        if any(u.get("voice_enabled", True) for u in speech["utterances"]) and not any(
            r["kind"] == "audio" and m.get("input_artifact_id") == subject_id for r, m in evidence
        ):
            raise ValidationFailed("Preview/final review requires the rendered mixed audio")
    open_findings = [
        f for f in findings if not (isinstance(f, dict) and f.get("status") == "resolved")
    ]
    if open_findings and outcome == "pass":
        raise ValidationFailed(
            "A passing review may only list findings already fixed, each marked "
            '"status": "resolved". Fix the open findings first, or record outcome "fail".'
        )
    report = {
        "status": outcome,
        "scope": scope,
        "subject_id": subject_id,
        "summary": summary,
        "issues": findings,
        "evidence_ids": evidence_ids,
        "coverage": "model review of the supplied samples; technical checks are separate",
    }
    with ctx.db.transaction() as tx:
        assert_run_write(tx, run)
        tx.conn.execute(
            "INSERT INTO ai_quality_reports VALUES(?,?,?,?,?,?,?,?)",
            (
                new_id(),
                run["id"],
                run["expected_editor_revision"],
                speech["revision"],
                scope,
                subject_id,
                json.dumps(report, ensure_ascii=False),
                tx.now_iso,
            ),
        )
    return {
        "status": "ok" if outcome == "pass" else "error",
        "report": report,
        "issues": open_findings
        or ([] if outcome == "pass" else [{"type": f"{scope}_review", "detail": summary}]),
    }


def readiness(
    ctx: AppContext,
    run: dict[str, Any],
    *,
    include_preview: bool = False,
) -> dict[str, Any]:
    from frameflow.ai.content import get_speech_plan

    _, source = media.scoped_source(ctx, run)
    speech = get_speech_plan(ctx, run)
    reports = _latest_reports(ctx, run)
    issues: list[dict[str, Any]] = []
    from frameflow.db.repositories.render_specs import get_render_spec

    spec = get_render_spec(ctx.db.connection(), source.id)
    if setup.subtitle_region_changed(
        ctx.db.connection(), source, spec.value if spec else None
    ) and not setup.extraction_attempted(ctx.db.connection(), run["id"]):
        issues.append(
            {
                "type": "subtitle_region_changed",
                "detail": "The user moved the subtitle box after the subtitles were extracted. "
                "Call run_extraction (ocr or hybrid) to read the subtitles in the new region "
                "before reviewing; it keeps user-edited cues until the user approves the new set.",
            }
        )
    # A voice-step restart starts from a translation the user already approved.
    reviewed_scopes = () if (run.get("checkpoint") or {}).get("start_from") == "voice" else (
        "source",
        "translation",
    )
    for scope in reviewed_scopes:
        if reports.get((scope, source.id), {}).get("status") != "pass":
            issues.append(
                {
                    "type": f"{scope}_review_required",
                    "detail": f"Review current {scope} against source evidence.",
                }
            )
    segments = (
        list_active_segments(ctx.db.connection(), source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    problems = _subtitle_problems(segments)
    if not segments or problems:
        issues.append(
            {
                "type": "translation_incomplete",
                "detail": "All active subtitles need current translations.",
                "segment_ids": [p["segment_id"] for p in problems[:20]],
            }
        )
    if not speech["utterances"] or speech.get("stale"):
        issues.append(
            {"type": "speech_plan_required", "detail": "Save a speech plan for current subtitles."}
        )
    candidates = media.candidate_views(ctx, run)
    latest = {c["utterance_id"]: c for c in candidates}
    for utterance in speech["utterances"]:
        if not utterance.get("voice_enabled", True):
            continue
        candidate = latest.get(utterance["id"])
        if candidate is None or candidate["status"] != "ready":
            issues.append(
                {
                    "type": "voice_needs_repair",
                    "utterance_id": utterance["id"],
                    "detail": "Generate fitting, technically valid voice audio.",
                }
            )
        elif reports.get(("audio", candidate["id"]), {}).get("status") != "pass":
            issues.append(
                {
                    "type": "audio_review_required",
                    "candidate_id": candidate["id"],
                    "detail": "Listen and compare against spoken_text; check pronunciation and pace.",
                }
            )
    for scope, required in (("preview", include_preview),):
        if not required:
            continue
        operation = (
            ctx.db.connection()
            .execute(
                "SELECT * FROM ai_media_operations WHERE run_id=? AND tool=? ORDER BY rowid DESC LIMIT 1",
                (run["id"], f"render_{scope}"),
            )
            .fetchone()
        )
        valid = False
        if operation and operation["result_json"]:
            artifact_id = json.loads(operation["result_json"]).get("artifact_id")
            valid = bool(
                artifact_id and reports.get((scope, artifact_id), {}).get("status") == "pass"
            )
        if not valid:
            issues.append(
                {
                    "type": f"{scope}_review_required",
                    "detail": f"Render and inspect the current {scope} output.",
                }
            )
    return {
        "status": "incomplete" if issues else "pass",
        "issues": issues,
        "reports": list(reports.values()),
        "candidates": candidates,
    }


def check_completion(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    return readiness(ctx, run, include_preview=True)


def _with_region_of(base: Any, value: Any, detected: Any) -> Any:
    """``value`` with the subtitle region of ``base``: which captions are hidden is the user's
    choice (``subtitle_cover``), so the AI cannot widen the box or blur captions elsewhere."""
    fixed = (
        "The subtitle box and which original captions are hidden are the user's choice. Captions "
        "outside the box stay visible on purpose: that is not a defect. Keep subtitle_box and "
        "subtitle_cover as they are and use masks only for static logos or watermarks."
    )
    if base.subtitle_box is None:
        return value
    for field in ("subtitle_box", "subtitle_cover"):
        if getattr(value, field) != getattr(base, field):
            raise ValidationFailed(f"{fixed} Refused field: {field}.", details={"field": field})
    from frameflow.ai.setup_tools import _covers_captions

    def areas(mask: Any) -> list[Any]:
        """Where the export draws the mask: its keyframes when it has any."""
        return [k.rect for k in mask.keyframes] or [mask.rect]

    before = {m.id: areas(m) for m in base.masks}
    for mask in value.masks:
        if mask.id == base.subtitle_box_mask_id or before.get(mask.id) == areas(mask):
            continue
        rects = [r.model_dump() for r in areas(mask)]
        hidden = sum(any(_covers_captions(r, [k.rect]) for r in rects) for k in detected)
        # One hit may be a logo the OCR read; two are captions.
        if hidden >= 2:
            field = f"masks[{mask.id}]"
            raise ValidationFailed(f"{fixed} Refused field: {field}.", details={"field": field})
    linked = next((m for m in base.masks if m.id == base.subtitle_box_mask_id), None)
    if linked is None:
        return value
    masks = [
        m.model_copy(update={"keyframes": linked.keyframes, "enabled": linked.enabled})
        if m.id == linked.id
        else m
        for m in value.masks
    ]
    if not any(m.id == linked.id for m in masks):
        masks.append(linked)
    return value.model_copy(update={"subtitle_box_mask_id": linked.id, "masks": masks})


def _keep_user_owned(base: Any, value: Any) -> tuple[Any, list[str]]:
    """``value`` with every setting the user made by hand put back as ``base`` has it.

    The ownership markers themselves are never taken from the AI: ``base`` is the saved spec,
    and only the user's own saves change them. Returns the fields that were put back.
    """
    kept: list[str] = []
    style = value.subtitle_style
    for name in base.user_style_fields:
        if getattr(style, name) != getattr(base.subtitle_style, name):
            style = style.model_copy(update={name: getattr(base.subtitle_style, name)})
            kept.append(f"subtitle_style.{name}")
    box = value.subtitle_box
    if base.subtitle_box_user_set and box != base.subtitle_box:
        box = base.subtitle_box
        kept.append("subtitle_box")
    restored = value.model_copy(
        update={
            "subtitle_style": style,
            "subtitle_box": box,
            "user_style_fields": list(base.user_style_fields),
            "subtitle_box_user_set": base.subtitle_box_user_set,
        }
    )
    return restored, kept


def _deep_merge(base: Any, patch: Any) -> Any:
    """``base`` with ``patch`` on top: objects merge field by field, anything else is replaced."""
    if not isinstance(base, dict) or not isinstance(patch, dict):
        return patch
    merged = dict(base)
    for key, value in patch.items():
        merged[key] = _deep_merge(base[key], value) if key in base else value
    return merged


def _changed_paths(before: Any, after: Any, prefix: str = "") -> list[str]:
    """Dotted names of the fields whose value differs (a list counts as one field)."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [
            path
            for key in sorted(before.keys() | after.keys())
            for path in _changed_paths(
                before.get(key), after.get(key), f"{prefix}.{key}" if prefix else str(key)
            )
        ]
    return [] if before == after else [prefix]


def _update_render(
    ctx: AppContext,
    run: dict[str, Any],
    render_spec: dict[str, Any] | None,
    reason: str,
    *,
    allow_create: bool = False,
    allow_music_mode: bool = False,
    keep_region: bool = False,
    patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from frameflow.ai.runs import assert_run_write
    from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
    from frameflow.domain.render import (
        RenderSpec,
        RenderSpecValue,
        default_render_spec_value,
        normalize_subtitle_box_masks,
    )
    from frameflow.domain.types import new_id
    from frameflow.media.extraction.cover import apply_cover_scope, source_keyframes
    from frameflow.services.editor.save import validate_render_spec_assets
    from pydantic import ValidationError

    def validated(spec: Any) -> Any:
        try:
            return RenderSpecValue.model_validate(spec)
        except ValidationError as exc:
            # Name the fields: the AI has few repairs, and a bare refusal gives it nothing to fix.
            errors = [
                f"{'.'.join(map(str, e['loc'])) or 'render_spec'}: {e['msg']}"
                for e in exc.errors()[:5]
            ]
            raise ValidationFailed(
                "Render setup does not match the render schema: " + "; ".join(errors)
            ) from None

    value = validated(render_spec) if patch is None else None
    if not reason.strip():
        raise ValidationFailed("Explain the render setup correction")
    # Render-only revisions are tracked by the change receipt; source text remains unchanged.
    with ctx.db.transaction() as tx:
        source = assert_run_write(tx, run)
        prior = get_render_spec(tx.conn, source.id)
        if prior is None and not allow_create:
            raise ValidationFailed("Save the video's render setup first")
        base = prior.value if prior is not None else default_render_spec_value()
        if patch is not None:
            if not patch:
                raise ValidationFailed("The patch is empty: give the fields to change")
            value = validated(_deep_merge(base.model_dump(mode="json"), patch))
        value, kept_user = _keep_user_owned(base, value)
        value = normalize_subtitle_box_masks(value)
        audio = (
            value.audio.model_copy(update={"music_mode": base.audio.music_mode})
            if allow_music_mode
            else value.audio
        )
        for field, changed in (
            ("transform", value.transform != base.transform),
            ("watermarks", value.watermarks != base.watermarks),
            ("audio", audio != base.audio),
        ):
            if changed:
                raise ValidationFailed(
                    "AI may adjust subtitles/masks; preserve user transform, logos and audio "
                    f"setup. Refused field: {field}.",
                    details={"field": field},
                )
        detected = source_keyframes(tx.conn, source.active_extraction_id)
        if keep_region:
            value = _with_region_of(base, value, detected)
        value = apply_cover_scope(value, detected)
        validate_render_spec_assets(tx.conn, project_id=run["project_id"], spec=value)
        # Same editor revision is intentional: immutable snapshots pin full render spec and
        # reviews are invalidated explicitly on this change, without invalidating raw TTS.
        # The repository requires the spec revision to equal the editor revision.
        upsert_render_spec(
            tx,
            RenderSpec(
                id=prior.id if prior is not None else new_id(),
                source_video_id=source.id,
                revision=source.editor_revision,
                value=value,
                updated_at=tx.now_iso,
            ),
        )
        tx.conn.execute(
            "DELETE FROM ai_quality_reports WHERE run_id=? AND kind IN ('preview','final')",
            (run["id"],),
        )
        changed_fields = _changed_paths(base.model_dump(mode="json"), value.model_dump(mode="json"))
    result: dict[str, Any] = {
        "status": "ok",
        "render_spec_revision": source.editor_revision,
        "reason": reason,
        "changed_fields": changed_fields[:40],
    }
    if kept_user:
        result["kept_user_settings"] = kept_user
        result["note"] = (
            "These fields were set by the user, so they were kept as they are: "
            + ", ".join(kept_user)
            + ". Do not try to change them."
        )
    return result


# --- loop guard for render setup writes -----------------------------------------------------
# A model that is refused a change to a setting the user owns tends to send the same change
# again (one run did so ten times). Per run, the refused calls are remembered in memory: an
# identical call is answered at once, and a second refusal with the same message says plainly
# that the change is not allowed.

_RENDER_WRITES = frozenset({"update_render_spec", "patch_render_spec"})
# What may change the outcome of a refused call: a successful setup write, or a pause for the user.
_FORGETS_REFUSALS = _RENDER_WRITES | {
    "set_subtitle_layout",
    "set_caption_regions",
    "run_extraction",
    "request_review",
}
_RUNS_REMEMBERED = 256
_refusals: OrderedDict[str, dict[str, Any]] = OrderedDict()
_refusals_lock = threading.Lock()


def _call_key(run: dict[str, Any], name: str, arguments: dict[str, Any]) -> str:
    """The call without its free-text reason (a reworded retry is the same call) and tied to the
    editor revision, so an edit by the user clears what was refused before it."""
    normalized = {k: v for k, v in arguments.items() if k != "reason"}
    return (
        f"{run.get('expected_editor_revision')}:{name}:"
        + json.dumps(normalized, sort_keys=True, default=str, ensure_ascii=False)
    )


def _not_allowed(message: str, field: str | None) -> str:
    return (
        f"This change is not allowed and must not be retried"
        f"{f' (field: {field})' if field else ''}: {message} Do not send it again in any form. "
        "If the preview has a defect that only this setting can fix, call request_review once "
        "to ask the user; otherwise continue with the setup as it is."
    )


def _repeat_refusal(run: dict[str, Any], name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    with _refusals_lock:
        state = _refusals.get(run["id"])
        hit = state["seen"].get(_call_key(run, name, arguments)) if state else None
    if hit is None:
        return None
    return {
        "status": "error",
        "issues": [
            {
                "type": "repeated_rejected_change",
                "detail": _not_allowed(hit["message"], hit["field"]),
                "details": {"field": hit["field"], "must_not_retry": True},
            }
        ],
    }


def _note_refusal(run: dict[str, Any], name: str, arguments: dict[str, Any], result: dict[str, Any]) -> None:
    issues = result.get("issues") or []
    if not issues or issues[0].get("type") != "VALIDATION_FAILED":
        return
    issue = issues[0]
    message = str(issue.get("detail", ""))
    field = (issue.get("details") or {}).get("field")
    if not field:
        # A fixable error (empty reason, empty patch, a schema mistake): the model may correct it,
        # so it is neither remembered nor counted.
        return
    revision = run.get("expected_editor_revision")
    with _refusals_lock:
        state = _refusals.setdefault(run["id"], {"seen": {}, "last": None, "streak": 0})
        _refusals.move_to_end(run["id"])
        while len(_refusals) > _RUNS_REMEMBERED:
            _refusals.popitem(last=False)
        last = (revision, message)
        state["streak"] = state["streak"] + 1 if state["last"] == last else 1
        state["last"] = last
        state["seen"][_call_key(run, name, arguments)] = {"message": message, "field": field}
        repeated = state["streak"] >= 2
    if repeated:
        issue["detail"] = _not_allowed(message, field)
        issue["details"] = {**(issue.get("details") or {}), "must_not_retry": True}


def _forget_refusals(run: dict[str, Any]) -> None:
    with _refusals_lock:
        _refusals.pop(run["id"], None)



_pause_pushback: dict[str, set[str]] = {}
_pause_lock = threading.Lock()


def _fixable_failure(run: dict[str, Any]) -> str | None:
    """The latest refusal of the model's own command it can fix, asked about only once.

    A VALIDATION_FAILED without ``details.field`` (user-owned guards carry one) in the recent
    tool results, or carried over as an open issue from the previous run, is not a reason to
    wake the user: the first request_review after it is turned back. A second one is honoured.
    """
    messages = (run.get("checkpoint") or {}).get("messages") or []
    found: str | None = None
    for message in reversed(messages[-12:]):
        if message.get("role") != "tool":
            continue
        try:
            body = json.loads(message.get("content") or "")
        except (TypeError, ValueError):
            continue
        if isinstance(body, dict) and body.get("status") == "ok":
            return None  # a later command succeeded: the old refusal may be fixed already
        issues = body.get("issues") if isinstance(body, dict) else None
        for issue in issues or []:
            if (
                isinstance(issue, dict) and issue.get("type") == "VALIDATION_FAILED"
                and not (issue.get("details") or {}).get("field")
            ):
                found = str(issue.get("detail") or "")[:600]
                break
        if found is not None:
            break
    if found is None and messages:
        first = messages[0] if messages[0].get("role") == "user" else (
            messages[1] if len(messages) > 1 else {}
        )
        text = str(first.get("content") or "")
        if "Open issues from the previous run" in text and "VALIDATION_FAILED" in text:
            start = text.find("VALIDATION_FAILED")
            line = text[start:start + 400].split("\\n")[0]
            # A refusal of a user-owned field is the user's call, never "fix it yourself".
            if "'field'" not in line and '\\"field\\"' not in line and "must_not_retry" not in line:
                found = line
    if found is None:
        return None
    with _pause_lock:
        seen = _pause_pushback.setdefault(run["id"], set())
        if found in seen:
            return None
        seen.add(found)
        if len(_pause_pushback) > 256:
            _pause_pushback.pop(next(iter(_pause_pushback)))
    return found

def dispatch_tool(
    ctx: AppContext, run: dict[str, Any], name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Never trust model-provided project/run identifiers or filesystem paths."""
    guarded = name in _RENDER_WRITES and isinstance(arguments, dict)
    if guarded and (refusal := _repeat_refusal(run, name, arguments)) is not None:
        return refusal
    result = _dispatch_tool(ctx, run, name, arguments)
    if guarded and result.get("status") == "error":
        _note_refusal(run, name, arguments, result)
    elif name in _FORGETS_REFUSALS and result.get("status") != "error":
        _forget_refusals(run)
    return result


def _dispatch_tool(
    ctx: AppContext, run: dict[str, Any], name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    from frameflow.ai.content import (
        apply_segment_changes,
        save_speech_plan,
        update_speech_utterances,
    )

    known = {t["name"]: t for t in tool_definitions()}
    if name not in known or not isinstance(arguments, dict):
        return {
            "status": "error",
            "issues": [{"type": "unknown_tool", "detail": "Tool is not allowed."}],
        }
    schema = known[name]["parameters"]
    if set(arguments) - set(schema["properties"]) or set(schema["required"]) - set(arguments):
        return {
            "status": "error",
            "issues": [{"type": "invalid_arguments", "detail": "Follow the tool argument schema."}],
        }
    try:
        if name == "run_extraction":
            # Scopes itself: on re-entry it first adopts the extract job's own revision bump.
            return setup.run_extraction(ctx, run, **arguments)
        media.scoped_source(ctx, run)
        if name == "run_separation":
            return setup.run_separation(ctx, run, **arguments)
        if name == "list_voice_references":
            return setup.list_voice_references(ctx, run)
        if name == "select_voice_reference":
            return setup.select_voice_reference(ctx, run, **arguments)
        if name == "set_subtitle_layout":
            return setup.set_subtitle_layout(ctx, run, **arguments)
        if name == "set_caption_regions":
            from frameflow.ai.caption_regions import set_caption_regions
            return set_caption_regions(ctx, run, **arguments)
        if name == "get_source_context":
            return source_context(ctx, run)
        if name == "get_frames":
            return media.get_frames(ctx, run, **arguments)
        if name == "get_audio_excerpt":
            return media.audio_excerpt(ctx, run, **arguments)
        if name == "apply_segment_changes":
            saved = apply_segment_changes(ctx, run, command_id=run["command_id"], **arguments)
            return _with_subtitle_problems(ctx, run, {"status": "ok", **saved})
        if name == "save_speech_plan":
            saved = save_speech_plan(ctx, run, command_id=run["command_id"], **arguments)
            return _with_subtitle_problems(ctx, run, {"status": "ok", **saved})
        if name == "update_speech_utterances":
            saved = update_speech_utterances(ctx, run, command_id=run["command_id"], **arguments)
            return _with_subtitle_problems(ctx, run, {"status": "ok", **saved})
        if name == "synthesize_utterances":
            return media.synthesize(ctx, run, **arguments)
        if name == "analyze_audio":
            return {
                "status": "ok",
                "candidates": media.candidate_views(ctx, run),
                "note": "Technical checks only; listen to actual audio for pronunciation/naturalness.",
            }
        if name == "record_review":
            return record_review(ctx, run, **arguments)
        if name == "review_audio_candidates":
            from frameflow.ai.audio_review import review_audio_candidates

            return review_audio_candidates(ctx, run, **arguments)
        if name == "get_quality_report":
            return {
                "status": "ok",
                "report": check_completion(ctx, run),
            }
        if name == "update_render_spec":
            return _update_render(ctx, run, keep_region=True, **arguments)
        if name == "patch_render_spec":
            return _update_render(
                ctx, run, None, arguments["reason"], keep_region=True, patch=arguments["patch"]
            )
        if name == "render_preview":
            return media.enqueue_render(ctx, run)
        if name == "inspect_preview":
            result = media.get_frames(
                ctx, run, arguments["timestamps_ms"], arguments["artifact_id"]
            )
            audio = media.audio_excerpt(
                ctx,
                run,
                artifact_id=arguments["artifact_id"],
                start_ms=arguments.get("audio_start_ms", 0),
                end_ms=arguments.get("audio_end_ms", 10000),
            )
            preview = {
                "status": "ok",
                "frames": result["frames"],
                "audio_evidence_id": audio["evidence_id"],
                "media": result["media"] + audio.get("media", []),
                "coverage": "sampled frames/audio only",
            }
            # A connection that cannot hear gets the mixed audio as a local transcript.
            for key in ("audio_transcript", "audio_metrics", "note"):
                if key in audio:
                    preview[key] = audio[key]
            return preview
        if name == "request_review":
            if (fixable := _fixable_failure(run)) is not None:
                # "ok" with advice: the pushback must not cost a repair, nor hide the question
                # when the run is at its repair limit; a second request_review is honoured.
                return {
                    "status": "ok",
                    "paused": False,
                    "advice": [{
                        "type": "fix_before_asking",
                        "detail": "Do not stop for this: the last refusal is a check on your own "
                        f"command, not a user setting, and you can fix it yourself: {fixable} "
                        "Correct only what it names (for speech windows use "
                        "update_speech_utterances) and continue. If you still cannot, call "
                        "request_review again.",
                    }],
                }
            return {
                "status": "waiting_review",
                "issues": [{"type": "owner_review", "detail": arguments["reason"]}],
            }
        if name == "finish_run":
            report = check_completion(ctx, run)
            return {
                "status": "ok" if report["status"] == "pass" else "error",
                **report,
                "completion_status": report["status"],
            } | {"status": "ok" if report["status"] == "pass" else "error"}
    except FrameFlowError as exc:
        # The coordinator handles these. A busy database is not the model's mistake: it must not
        # cost a repair, and the same command runs again.
        if exc.code in ("DATABASE_BUSY", "REVISION_CONFLICT", "ATTEMPT_FENCE_REJECTED"):
            raise
        if name == "review_audio_candidates":
            from frameflow.ai.audio_review import retryable

            if retryable(exc):
                # Every reviewer request failed with a provider error: the coordinator runs the
                # same tool call again later instead of charging a repair.
                raise
        issue: dict[str, Any] = {"type": str(exc.code), "detail": exc.message}
        if exc.field_errors:
            issue["field_errors"] = exc.field_errors
        if exc.details:
            issue["details"] = exc.details
        return {"status": "error", "issues": [issue]}
    except (ValueError, TypeError, KeyError):
        return {
            "status": "error",
            "issues": [
                {"type": "invalid_arguments", "detail": "Invalid tool arguments or media data."}
            ],
        }
    raise AssertionError("Registered tool has no implementation")
