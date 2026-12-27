"""Application tools: the model makes semantic decisions; the engine enforces scope."""

from __future__ import annotations

import json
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
                    "description": "SubtitleStyle fields, e.g. font_size_px, primary_color "
                    "(#RRGGBBAA), outline_px, alignment (1-9), margin_vertical_px.",
                },
                "reason": {"type": "string"},
            },
            ["subtitle_box", "masks", "style", "reason"],
        ),
    ]


_MODE_EXTRAS = {
    "manual_tab": (),
    "ai_review": ("run_separation", "set_subtitle_layout"),
    "ai_auto": (
        "run_extraction",
        "run_separation",
        "list_voice_references",
        "select_voice_reference",
        "set_subtitle_layout",
    ),
}


def tool_definitions(mode: str = "manual_tab") -> list[dict[str, Any]]:
    """Per-mode tool set. AI modes stop at an approved preview, so they never get render_final."""
    if mode not in _MODE_EXTRAS:
        raise ValueError(f"Unknown AI run mode {mode!r}")
    base = _base_definitions()
    if mode == "manual_tab":
        return base
    extras = [d for d in _setup_definitions() if d["name"] in _MODE_EXTRAS[mode]]
    if mode != "ai_auto":
        # Only AI auto chooses the mix; AI review keeps the user's audio setup.
        extras = [_without_music_mode(d) if d["name"] == "run_separation" else d for d in extras]
    base = [d for d in base if d["name"] != "render_final"]
    tail = [d for d in base if d["name"] in ("request_review", "finish_run")]
    return [d for d in base if d not in tail] + extras + tail


def _without_music_mode(definition: dict[str, Any]) -> dict[str, Any]:
    properties = {
        k: v for k, v in definition["parameters"]["properties"].items() if k != "music_mode"
    }
    return {**definition, "parameters": {**definition["parameters"], "properties": properties}}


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
            "Save separate spoken text; full utterance plan. "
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
            "synthesize_utterances",
            "Generate actual voice with the video's saved TTS/reference. "
            "Returns a child job; unchanged raw audio is reused. Overflow needs speech repair.",
            {"utterance_ids": strings},
        ),
        _definition(
            "analyze_audio", "Read measured audio/timing reports. These do not prove naturalness."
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
            "Adjust the subtitle style or logo masks using a complete valid render_spec. The "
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
            "render_final",
            "Render final output only after current source/translation/audio/preview gates pass.",
        ),
        _definition(
            "request_review",
            "Pause for user review when media capability, facts or quality remain uncertain.",
            {"reason": string},
            ["reason"],
        ),
        _definition(
            "finish_run",
            "Check final gates. Finishing requires reviewed final output, not model text.",
        ),
    ]


def source_context(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    _, source = media.scoped_source(ctx, run)
    active = (
        list_active_segments(ctx.db.connection(), source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    from frameflow.ai.content import get_speech_plan
    from frameflow.db.repositories.render_specs import get_render_spec

    spec = get_render_spec(ctx.db.connection(), source.id)
    return {
        "status": "ok",
        "source_id": source.id,
        "duration_ms": source.duration_ms,
        "editor_revision": source.editor_revision,
        "segments": [s.model_dump(mode="json") for s in active],
        "speech_plan": get_speech_plan(ctx, run),
        "candidates": media.candidate_views(ctx, run),
        "render_spec": spec.value.model_dump(mode="json") if spec else None,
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


_AI_MODES = ("ai_review", "ai_auto")
_DEFAULT_GOALS = {
    "manual_tab": "Localize, repair, render and review the final video.",
    "ai_review": "Review and repair the draft localization, then approve a preview.",
    "ai_auto": "Prepare the source, localize it and approve a preview.",
}


def initial_context(ctx: AppContext, run: dict[str, Any]) -> list[dict[str, Any]]:
    from frameflow.ai.runs import run_voice_engine

    mode = run.get("mode") or "manual_tab"
    return [
        {
            "role": "system",
            "content": workflow_prompt(mode, run_voice_engine(run, ctx.db.connection())),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "goal": run.get("goal") or _DEFAULT_GOALS[mode],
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
    return latest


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
    include_final: bool = False,
) -> dict[str, Any]:
    from frameflow.ai.content import get_speech_plan

    _, source = media.scoped_source(ctx, run)
    speech = get_speech_plan(ctx, run)
    reports = _latest_reports(ctx, run)
    issues = []
    for scope in ("source", "translation"):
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
    if not segments or any(
        not s.translated_text or s.translation_status != "complete" for s in segments
    ):
        issues.append(
            {
                "type": "translation_incomplete",
                "detail": "All active subtitles need current translations.",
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
    for scope, required in (("preview", include_preview), ("final", include_final)):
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
    return readiness(ctx, run, include_preview=True, include_final=run.get("mode") not in _AI_MODES)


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
    if value.subtitle_box != base.subtitle_box or value.subtitle_cover != base.subtitle_cover:
        raise ValidationFailed(fixed)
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
            raise ValidationFailed(fixed)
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


def _update_render(
    ctx: AppContext,
    run: dict[str, Any],
    render_spec: dict[str, Any],
    reason: str,
    *,
    allow_create: bool = False,
    allow_music_mode: bool = False,
    keep_region: bool = False,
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

    try:
        value = normalize_subtitle_box_masks(RenderSpecValue.model_validate(render_spec))
    except ValidationError as exc:
        # Name the fields: the AI has few repairs, and a bare refusal gives it nothing to fix.
        errors = [
            f"{'.'.join(map(str, e['loc'])) or 'render_spec'}: {e['msg']}" for e in exc.errors()[:5]
        ]
        raise ValidationFailed(
            "Render setup does not match the render schema: " + "; ".join(errors)
        ) from None
    if not reason.strip():
        raise ValidationFailed("Explain the render setup correction")
    # Render-only revisions are tracked by the change receipt; source text remains unchanged.
    with ctx.db.transaction() as tx:
        source = assert_run_write(tx, run)
        prior = get_render_spec(tx.conn, source.id)
        if prior is None and not allow_create:
            raise ValidationFailed("Save the video's render setup first")
        base = prior.value if prior is not None else default_render_spec_value()
        audio = (
            value.audio.model_copy(update={"music_mode": base.audio.music_mode})
            if allow_music_mode
            else value.audio
        )
        if (
            value.transform != base.transform
            or value.watermarks != base.watermarks
            or audio != base.audio
        ):
            raise ValidationFailed(
                "AI may adjust subtitles/masks; preserve user transform, logos and audio setup"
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
    return {"status": "ok", "render_spec_revision": source.editor_revision, "reason": reason}


def dispatch_tool(
    ctx: AppContext, run: dict[str, Any], name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Never trust model-provided project/run identifiers or filesystem paths."""
    from frameflow.ai.content import apply_segment_changes, save_speech_plan

    known = {t["name"]: t for t in tool_definitions(run.get("mode") or "manual_tab")}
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
        if name == "get_source_context":
            return source_context(ctx, run)
        if name == "get_frames":
            return media.get_frames(ctx, run, **arguments)
        if name == "get_audio_excerpt":
            return media.audio_excerpt(ctx, run, **arguments)
        if name == "apply_segment_changes":
            return {
                "status": "ok",
                **apply_segment_changes(ctx, run, command_id=run["command_id"], **arguments),
            }
        if name == "save_speech_plan":
            return {
                "status": "ok",
                **save_speech_plan(ctx, run, command_id=run["command_id"], **arguments),
            }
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
        if name == "get_quality_report":
            return {
                "status": "ok",
                "report": check_completion(ctx, run),
            }
        if name == "update_render_spec":
            return _update_render(ctx, run, keep_region=True, **arguments)
        if name == "render_preview":
            return media.enqueue_render(ctx, run)
        if name == "render_final":
            gate = readiness(ctx, run, include_preview=True)
            if gate["status"] != "pass":
                return {"status": "error", "issues": gate["issues"]}
            return media.enqueue_render(ctx, run, final=True)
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
            return {
                "status": "ok",
                "frames": result["frames"],
                "audio_evidence_id": audio["evidence_id"],
                "media": result["media"] + audio["media"],
                "coverage": "sampled frames/audio only",
            }
        if name == "request_review":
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
        if exc.code in ("REVISION_CONFLICT", "ATTEMPT_FENCE_REJECTED"):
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
