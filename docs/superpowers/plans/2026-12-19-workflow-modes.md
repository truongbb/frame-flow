# Workflow Modes (Manual · AI review · AI auto) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each video runs in one of three modes, chosen by default in Settings and per video in Setup, shown as a pill on the video card. The two AI modes end at a self-reviewed preview and never render final.

**Architecture:** The mode decides what "Start" runs. Manual keeps the existing job chain. AI review runs the chain up to `translate`, then a hand-off starts an AI run. AI auto runs only download/proxy, then the AI run takes over with new tools: extraction, separation, voice library, layout. The AI run's completion gate and tool set depend on `mode`. The UI shows one progress strip, merging jobs and the AI run.

**Tech Stack:** Python 3.12, FastAPI, SQLite (engine/frameflow); React 19 + TypeScript + Vitest, Tauri 2 (apps/desktop).

**Spec:** `docs/superpowers/specs/2026-12-19-workflow-modes-design.md` (read it together with this plan).

## Global Constraints

- Modes: `manual | ai_review | ai_auto`. Pill colours: Manual neutral, AI review blue/info, AI auto purple (existing tone tokens).
- Manual behaviour does not change. The only exception is the TTS-time reference length check (Task 6).
- The AI modes never call `render_final` and never queue a provider `translate` job in ai_auto.
- Default run limits: `max_turns=40`, `max_repairs=5`. Create and resume accept `max_repairs` up to 10.
- Reference voice limit: **15 s**, using the existing `MIN_REFERENCE_MS=3000` and `MAX_REFERENCE_MS=15000` in `engine/frameflow/media/voice_reference.py`. Never auto-trim.
- AI runs execute one at a time (existing `runs.claim` order). There is no per-batch cost cap.
- AI auto uses the F5 provider with a reference from the library, even when the preset sets Azure.
- Results already saved are never deleted when the mode changes or a run pauses/resumes. Cues the user edited are locked for later runs.
- Tests: `.venv/bin/python -m pytest tests/engine -q -p no:cacheprovider --deselect tests/engine/test_runtime.py::test_engine_never_resolves_media_tools_or_spawns_sys_executable` (that test fails before this work); UI: `cd apps/desktop && PATH=/opt/homebrew/opt/node@24/bin:$PATH node_modules/.bin/vitest run ../../tests/ui`, plus `node_modules/.bin/tsc --noEmit`.
- After changing API schemas: `.venv/bin/python -m frameflow.api.export_openapi apps/desktop/src/lib/api/openapi.json` then `apps/desktop/node_modules/.bin/openapi-typescript apps/desktop/src/lib/api/openapi.json -o apps/desktop/src/lib/api/schema.d.ts`.
- The worktree carries large uncommitted earlier work. **Commit only after the user agrees**, staging only the files of the task. Commit steps below assume that agreement.
- Engine-only rebuild of the running app: `uv build --wheel --out-dir packaging/build/aarch64-apple-darwin/dist`, then `uv pip install --python <app>/Contents/Resources/runtime/python/bin/python3 --no-deps --reinstall <wheel>`, then `codesign --force --deep --sign - <app>`. UI rebuild: `vite build`, then `cargo build --release --target aarch64-apple-darwin --features tauri/custom-protocol` in `apps/desktop/src-tauri`, then copy the binary into `<app>/Contents/MacOS/`.

## Review Focus

1. **The AI connection is deleted or its key is missing when the hand-off fires.** The chain still completes, the video shows "Cần cấu hình AI", and nothing is left running. Test in Task 5.
2. **The user clicks Start twice, or Start-all-ready runs while a hand-off is pending.** At most one AI run is created per chain. Test in Task 5.
3. **The mode changes while a run is active.** The active run keeps its recorded `mode`; the new mode applies to the next Start only. Test in Task 1.
4. **The voice library is empty, or every reference is longer than 15 s, in ai_auto.** The run pauses with exactly one issue `voice_library_empty`, with no TTS job. Test in Task 4.
5. **The user edits a cue in the Editor between two AI runs.** The next run's `apply_segment_changes` rejects patches to that cue unless the run goal allows it. Test in Task 3.

---

### Task 1: Mode data, settings and per-video override

**Files:**
- Create: `engine/frameflow/db/migrations/0016_workflow_modes.sql`
- Create: `engine/frameflow/domain/workflow.py`
- Create: `engine/frameflow/db/repositories/workflow.py`
- Create: `engine/frameflow/api/routes/workflow.py`, `engine/frameflow/api/schemas/workflow.py`
- Modify: `engine/frameflow/api/routes/__init__.py` (register router), `engine/frameflow/api/schemas/sources.py` (summary/detail fields), `engine/frameflow/services/source_view.py`
- Test: `tests/engine/test_workflow_modes.py`

**Interfaces:**
- Produces:
  - `WorkflowMode(StrEnum)`: `manual`, `ai_review`, `ai_auto` (`domain/workflow.py`).
  - `WorkflowSettings(DomainModel)`: `default_mode: WorkflowMode = manual`, `ai_connection_id: str | None = None`, `max_turns: int = 40` (1–200), `max_repairs: int = 5` (0–10).
  - `get_workflow_settings(conn) -> WorkflowSettings` and `put_workflow_settings(tx, value: WorkflowSettings) -> WorkflowSettings`.
  - `set_source_workflow(tx, source_id: str, *, mode: WorkflowMode | None, note: str | None) -> None` (note ≤ 3000 chars).
  - `effective_mode(conn, source_id: str) -> WorkflowMode`: the source override, otherwise the default.
  - API: `GET/PUT /settings/workflow` (body `WorkflowSettings`); `PUT /sources/{source_id}/workflow` with body `{mode: WorkflowMode | null, note: str | null}`.
  - `SourceSummaryModel` gains `workflow_mode: WorkflowMode | None`, `effective_workflow_mode: WorkflowMode`, `workflow_note: str | None`.
- Migration: table `workflow_settings(id INTEGER PRIMARY KEY CHECK(id=1), value_json TEXT NOT NULL, updated_at TEXT NOT NULL)`; columns `source_videos.workflow_mode TEXT NULL CHECK(... IN ('manual','ai_review','ai_auto'))` and `source_videos.workflow_note TEXT NULL`; `ai_runs.mode TEXT NOT NULL DEFAULT 'manual_tab'`. Existing runs started from the Editor tab keep the legacy behaviour.

- [ ] **Step 1: Write failing tests** `test_default_mode_and_override`, `test_effective_mode_falls_back_to_default`, `test_note_length_limit`, `test_mode_change_does_not_alter_active_run_mode`:
```python
put_workflow_settings(tx, WorkflowSettings(default_mode="ai_auto"))
assert effective_mode(conn, s.id) == "ai_auto"
set_source_workflow(tx, s.id, mode="manual", note=None)
assert effective_mode(conn, s.id) == "manual"
# active run recorded with mode ai_review keeps it after the source switches to manual
assert runs.get_run(ctx, p.id, run_id).mode == "ai_review"
```
- [ ] **Step 2: Run** `pytest tests/engine/test_workflow_modes.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the migration, domain model, repository, routes and summary fields. Expose `mode` on `AIRunView`.
- [ ] **Step 4: Run** the test file plus `tests/engine/test_db_migrations.py`. Expected: PASS. Regenerate the OpenAPI types.
- [ ] **Step 5: Commit** `feat(workflow): mode settings and per-video override`.

### Task 2: Mode-aware AI runs: completion gate, prompt, limits

**Files:**
- Modify: `engine/frameflow/ai/runs.py` (`create_run`), `engine/frameflow/api/schemas/ai_runs.py` (`AIRunCreate.mode`, `max_repairs le=10`), `engine/frameflow/ai/tools.py` (`check_completion`, `initial_context`), `engine/frameflow/ai/prompts.py`
- Test: `tests/engine/ai/test_runs.py`, `tests/engine/ai/test_workflow_prompts.py` (new)

**Interfaces:**
- Consumes: `WorkflowMode` (Task 1).
- Produces:
  - `create_run(ctx, project_id, source_id, body)`, where `AIRunCreate` gains `mode: Literal["manual_tab","ai_review","ai_auto"] = "manual_tab"`.
  - `start_mode_run(tx, *, source, mode: WorkflowMode, settings: WorkflowSettings, note: str | None) -> str | None`: creates the run inside an existing transaction. Returns `None` when an active run exists (idempotent). Raises `AIConfigMissing` (new `FrameFlowError`, code `AI_CONFIG_MISSING`) when `settings.ai_connection_id` is missing or invalid.
  - `check_completion(ctx, run)`: `include_final=False` when `run["mode"] in ("ai_review","ai_auto")`, otherwise unchanged.
  - `workflow_prompt(mode: str) -> str`. `manual_tab` returns today's `WORKFLOW_PROMPT` verbatim. `ai_review`: start from existing draft subtitles and translation, then repair, speech plan, TTS, preview review, and stop with `finish_run` (no `render_final`). `ai_auto`: step 0 is `run_extraction` (and `run_separation` when music should be kept), voice via `list_voice_references`/`select_voice_reference`, layout via `set_subtitle_layout`, translate yourself with `apply_segment_changes`, the rest like ai_review. Both AI prompts drop "within the user's existing setup" and "change provider/reference" bans only as the tool set allows.
- [ ] **Step 1: Failing tests:**
  - `test_ai_mode_run_completes_after_preview_without_final`: gate with preview report `pass` and no final returns `status == "pass"` for `mode="ai_auto"`, and `incomplete` for `manual_tab`.
  - `test_ai_prompts_never_mention_render_final`: `"render_final" not in workflow_prompt("ai_review")` and the same for `ai_auto`.
  - `test_start_mode_run_is_idempotent_and_requires_connection`.
  - `test_create_accepts_ten_repairs`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** `initial_context` uses `workflow_prompt(run["mode"])` and the goal default per mode.
- [ ] **Step 4: Run** `pytest tests/engine/ai -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai): mode-aware completion and prompts`.

### Task 3: Lock user-edited cues for later AI runs

**Files:**
- Modify: `engine/frameflow/ai/content.py` (`apply_segment_changes`)
- Test: `tests/engine/ai/test_content.py`

**Interfaces:**
- A cue is locked when `user_edited_at IS NOT NULL AND (no AI write to that cue OR user_edited_at > its last AI write)`. Last AI write: max `created_at` of `ai_content_revisions` touching the cue.
- Locked patch/delete/merge/split targets fail with `ValidationFailed("Cue <ordinal> was edited by the user and is locked")`. The exception is when the run goal contains the literal opt-in `allow_user_edits`, which the Setup note UI never adds by itself.
- [ ] **Step 1: Failing test** `test_user_edited_cue_is_locked_for_next_run` (Review Focus 5): user saves an edit through `services/editor/save`, then a new run patches that cue and gets `ValidationFailed`; other cues apply.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the check inside the existing transaction of `apply_segment_changes`.
- [ ] **Step 4: Run** `pytest tests/engine/ai tests/engine/editor -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai): keep user-edited cues locked`.

### Task 4: New AI tools and per-mode tool sets

**Files:**
- Create: `engine/frameflow/ai/setup_tools.py`
- Modify: `engine/frameflow/ai/tools.py` (`tool_definitions(mode)`, `dispatch_tool`), `engine/frameflow/ai/coordinator.py:102-110` (pass `run["mode"]`)
- Test: `tests/engine/ai/test_setup_tools.py`

**Interfaces:**
- Consumes: the `extract`/`separate` job creation used by `services/source_start.py` and `media/extraction/service.prepare_extract_input`; `services/setup.set_source_voice_reference`; `ai/tools._update_render`.
- Produces (each returns the usual tool dict; job-backed ones return `{"status":"waiting_job","job_id":...}` like `synthesize_utterances`):
  - `run_extraction(ctx, run, *, mode: Literal["ocr","asr","hybrid"], region: dict | None = None) -> dict`. Saves an extraction config and queues `extract`. On completion, the new extraction becomes active only when no active cue has `user_edited_at`. Otherwise it returns `waiting_review` with issue `extraction_needs_approval`.
  - `run_separation(ctx, run) -> dict`: queues `separate`.
  - `list_voice_references(ctx, run) -> dict`: `{"status":"ok","references":[{asset_id, preset_name, duration_ms, transcript}]}`, only kind `voice_reference` with 3000 ≤ duration ≤ 15000. Duration comes from the stored WAV header (`wave` module); assets are 24 kHz mono PCM16.
  - `select_voice_reference(ctx, run, *, asset_id: str) -> dict`: copies the asset into the project (same path as Setup → Voice) and sets `voice.provider="f5"` and the reference fields under the run's editor-revision CAS. It updates `run["expected_editor_revision"]` from the result.
  - `set_subtitle_layout(ctx, run, *, subtitle_box: dict, masks: list[dict], style: dict, reason: str) -> dict`: merges into the render spec via `_update_render`.
  - `tool_definitions(mode: str = "manual_tab") -> list[dict]`. `manual_tab` is unchanged. `ai_review` adds `run_separation` and `set_subtitle_layout`. `ai_auto` adds all five. `dispatch_tool` rejects tools not in the run's set.
  - An empty library or no valid reference in ai_auto: `select_voice_reference`/`list_voice_references` return `waiting_review` with exactly one issue `{"type":"voice_library_empty","detail":"Add a 3–15 s voice to the library"}` (Review Focus 4).
- [ ] **Step 1: Failing tests:**
  - `test_tool_sets_per_mode`: name sets as above.
  - `test_run_extraction_activates_only_without_user_edits`.
  - `test_list_voice_references_filters_by_duration` (a 16 s WAV is excluded).
  - `test_select_voice_reference_sets_f5_and_bumps_revision`.
  - `test_empty_library_pauses_with_single_issue`.
  - `test_layout_tool_updates_render_spec`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** `setup_tools.py` and wire up the definitions and dispatch.
- [ ] **Step 4: Run** `pytest tests/engine/ai -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai): setup tools for AI auto`.

### Task 5: Start by mode and chain → run hand-off

**Files:**
- Create: `engine/frameflow/services/workflow_start.py`
- Modify: `engine/frameflow/services/source_start.py` (`start_source`, `start_ready_sources`), `engine/frameflow/jobs/service.py:188` (completion hook), `engine/frameflow/api/routes/setup.py` (start passes through), `engine/frameflow/api/schemas/setup.py`
- Test: `tests/engine/test_workflow_start.py`

**Interfaces:**
- Consumes: `effective_mode`, `get_workflow_settings` (Task 1); `start_mode_run`, `AIConfigMissing` (Task 2).
- Produces:
  - `start_source(...)` dispatches on `effective_mode`. `manual` is today's code path, byte-for-byte. `ai_review` builds the chain with `until="translated"` and stores `job_inputs.handoff = {"mode":"ai_review"}` on the chain's last job. `ai_auto` builds `[download?, proxy]` only (skip what is done) with the same hand-off marker `ai_auto`. If the source is already downloaded and has a proxy, it calls `start_mode_run` directly. The ai_auto setup check is limited to `require_downloaded` (no config/region/voice required).
  - `on_job_completed(tx, job) -> None` in `workflow_start.py`, called from `transition_job` when the state becomes `completed`. It reads the hand-off marker and calls `start_mode_run`. On `AIConfigMissing` it records `source_videos` status flag `workflow_blocked='ai_config_missing'` (new nullable column in migration 0016), and the job still completes.
  - `start_ready_sources`: an ai_auto source counts as ready when downloaded; ai_review needs today's setup minus voice.
  - The stage-rerun `start_from` is refused for AI modes with `ValidationFailed("Ask the AI to continue instead")`.
- [ ] **Step 1: Failing tests:**
  - `test_manual_start_unchanged`: same job kinds as before for a fixture source.
  - `test_ai_review_chain_stops_at_translate_then_starts_run`.
  - `test_ai_auto_runs_only_download_proxy_then_run`.
  - `test_handoff_without_connection_marks_blocked_and_completes` (Review Focus 1).
  - `test_double_start_creates_one_run` (Review Focus 2).
  - `test_start_ready_includes_downloaded_ai_auto`.
  - `test_stage_rerun_refused_in_ai_modes`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full engine suite (Global Constraints). Expected: PASS, with existing chain tests unchanged.
- [ ] **Step 5: Commit** `feat(workflow): start by mode with AI hand-off`.

### Task 6: Reference check at TTS time and library flag

**Files:**
- Modify: `engine/frameflow/media/voice_reference.py` (add `reference_duration_ms(path: Path) -> int` from the WAV header), `engine/frameflow/providers/tts_f5.py` (before inference), `engine/frameflow/api/schemas/presets.py` + preset asset view (`needs_replacement: bool`)
- Test: `tests/engine/localization/test_f5_local.py`, `tests/engine/test_api_presets.py`

**Interfaces:**
- F5 synthesis with a reference outside 3–15 s (plus the existing `DURATION_TOLERANCE_MS`) fails before inference with `AssetInvalid("The reference voice must be 3 to 15 seconds long. Replace it in Video setup → Voice.")`. No audio is produced.
- The preset asset view gets `needs_replacement = not 3000-tol <= duration <= 15000+tol` for `voice_reference`.
- [ ] **Step 1: Failing tests** `test_f5_refuses_reference_over_15s_before_inference` (fake engine records no `infer_chunk` call) and `test_preset_asset_flags_long_reference`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/engine/localization tests/engine/test_api_presets.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `fix(tts): refuse references outside 3–15 s at synthesis`.

### Task 7: Source status and unified progress from AI runs

**Files:**
- Modify: `engine/frameflow/services/source_view.py` (`build_source_summary`), `engine/frameflow/api/schemas/sources.py`
- Test: `tests/engine/test_workflow_modes.py`

**Interfaces:**
- `SourceSummaryModel` gains `ai_run: {id, mode, state, step, turn_count, max_turns, detail: str | None} | None` (latest run) and `workflow_status: Literal["none","ai_running","awaiting_approval","ai_needs_you","ai_config_missing"]`:
  - `ai_running`: the latest run is in `queued|running|waiting_job`.
  - `awaiting_approval`: the latest AI-mode run is `completed` and there is no completed final `render` job at the current `editor_revision`.
  - `ai_needs_you`: the latest run is in `waiting_review|waiting_auth|waiting_quota`.
  - `ai_config_missing`: `workflow_blocked` is set.
- `ai_run.detail` is a short human line: the current child-job step (e.g. "Generating voice · 12 / 26") or the run step.
- [ ] **Step 1: Failing test** `test_workflow_status_derivation` covering each value.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Regenerate the OpenAPI types.
- [ ] **Step 4: Run** the engine suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sources): workflow status and AI progress in summary`.

### Task 8: Settings → Workflow section

**Files:**
- Create: `apps/desktop/src/features/settings/WorkflowSection.tsx`
- Modify: `apps/desktop/src/features/settings/SettingsPage.tsx` (`SECTIONS`: add `["workflow","Workflow"]` before `ai-connections`), `apps/desktop/src/features/settings/api.ts` (`getWorkflowSettings`, `putWorkflowSettings`)
- Test: `tests/ui/features/settings/workflow-settings.test.tsx`

**Interfaces:**
- Segmented control (radio group, accessible name "Chế độ mặc định") with options labelled Manual / AI review / AI auto. AI connection select (required when the mode is AI; Save is disabled without it). Number inputs "Lượt tối đa" (1–200) and "Repair tối đa" (0–10).
- [ ] **Step 1: Failing test:** render, pick AI auto with no connection → Save disabled; pick a connection → PUT body `{default_mode:"ai_auto", ai_connection_id:"c1", max_turns:40, max_repairs:5}`.
- [ ] **Step 2: Run** vitest. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** vitest + tsc. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): workflow settings`.

### Task 9: Video Setup by mode

**Files:**
- Create: `apps/desktop/src/features/sources/WorkflowModePicker.tsx`, `apps/desktop/src/features/sources/AIChosenSettings.tsx`
- Modify: `apps/desktop/src/features/sources/VideoSetupPage.tsx`, `video-setup-model.ts`, `video-setup.css`, `api.ts` (`putSourceWorkflow`)
- Test: `tests/ui/features/sources/video-setup-modes.test.tsx`

**Interfaces:**
- The top block shows the mode radios with the one-line descriptions from spec §5.5, "Theo mặc định (<mode>)" when not overridden, the "Ghi chú cho AI" textarea (max 3000) and "Bắt đầu".
- ai_auto: hide all parameter groups. Show `AIChosenSettings` (read-only: extraction mode, subtitle box/masks, style, voice, separation, read from the source detail/render spec) once the AI has set them, with "Chuyển sang tự chỉnh" → `putSourceWorkflow(mode="ai_review")`.
- manual / ai_review: existing fields regrouped into collapsible sections in order Trích sub → Dịch → Giọng → Hình ảnh & âm thanh. In ai_review, Dịch and Giọng show the note "AI sẽ kiểm tra/sửa".
- [ ] **Step 1: Failing tests:** `ai_auto hides parameter groups and starts without setup`; `switch to manual control sets ai_review`; `manual shows four groups in order`.
- [ ] **Step 2: Run** vitest. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** vitest (sources + editor) + tsc. Expected: PASS, with existing setup tests updated only where the grouping changed the DOM.
- [ ] **Step 5: Commit** `feat(ui): video setup by workflow mode`.

### Task 10: Video card pills and unified stage strip

**Files:**
- Modify: `apps/desktop/src/features/sources/SourceCard.tsx`, `pipeline-stages.ts`, `labels.ts`
- Test: `tests/ui/features/sources/source-card-modes.test.tsx`, existing `pipeline-stages` tests

**Interfaces:**
- Mode pill: text Manual / AI review / AI auto with tones neutral/info/purple and a tooltip with the spec description. Status pill from `workflow_status` when not `none`: "AI đang chạy", "Chờ duyệt", "AI cần bạn", "Cần cấu hình AI" (links to Settings → Workflow).
- `pipelineStages(summary, ...)`: when `summary.ai_run` is active or completed in an AI mode, stages after download derive from AI-run evidence (extraction exists → Subtitles done; any translated cue → Translation done; AI voice track → Voice done; preview job → Preview), and the running stage takes `ai_run.detail`.
- In AI modes, the per-stage rerun buttons and "Regenerate subtitles" are hidden. A single "Yêu cầu AI sửa" action opens the Duyệt screen (Task 11).
- [ ] **Step 1: Failing tests:** pills per mode/status; stage strip from an AI run summary fixture; rerun buttons absent in ai_auto.
- [ ] **Step 2: Run** vitest. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** vitest + tsc. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): mode pills and AI-aware stage strip`.

### Task 11: Approval screen, Editor lock while AI runs

**Files:**
- Create: `apps/desktop/src/features/ai/ApprovalPage.tsx`, `engine/frameflow/api/routes/ai_runs.py` endpoint `POST /sources/{source_id}/ai-runs/continue`
- Modify: `apps/desktop/src/features/sources/SourceLayout.tsx` (tab "Duyệt" for AI modes), `apps/desktop/src/features/editor/EditorPage.tsx` (read-only + banner while `workflow_status == "ai_running"`), `apps/desktop/src/features/ai/ai-api.ts`
- Test: `tests/ui/features/ai/approval-page.test.tsx`, `tests/engine/ai/test_runs.py`

**Interfaces:**
- `POST /sources/{id}/ai-runs/continue {note: str | null}` → `start_mode_run(mode=last run's mode, note=<note + open issues + previous run summary>)`. Returns `AIRunView`. Refused while a run is active.
- The approval page shows: preview player (latest preview render artifact), AI summary (cues changed, cues translated, voice chosen, review outcomes per scope from the run), open issues, and buttons **Render final** (existing `renderFinal` action / render route, purpose `final`) and **Yêu cầu AI sửa tiếp** (textarea note).
- Editor during `ai_running`: inputs disabled, banner "AI đang chạy" with **Tạm dừng AI để sửa** → existing cancel run.
- [ ] **Step 1: Failing tests:** engine `test_continue_starts_new_run_with_issues_in_goal`, `test_continue_refused_while_active`; UI `approval shows summary and renders final`, `continue posts note`, `editor read-only while AI runs and pause cancels`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Regenerate the OpenAPI types.
- [ ] **Step 4: Run** the engine suite + vitest + tsc. Expected: PASS.
- [ ] **Step 5: Commit** `feat: approval screen and editor lock during AI runs`.

### Task 12: Build and live check

- [ ] **Step 1:** Run the full engine suite, vitest, tsc and ruff on the changed files. Expected: all pass (the pre-existing deselect is noted).
- [ ] **Step 2:** Rebuild the engine wheel and desktop binary into `FrameFlow-resume.app`, re-sign, then restart the app (Global Constraints).
- [ ] **Step 3:** In the app, set Settings → Workflow default AI auto with the Gemini connection. Add a 3–15 s Vietnamese reference to a preset. Add a new short video. Press Bắt đầu.
- [ ] **Step 4:** Observe the card: AI auto pill, strip progress, then "Chờ duyệt". Open Duyệt and confirm the preview and summary. Do not render final unless the user asks.
- [ ] **Step 5:** Write the observed results to `docs/2026-12-19-workflow-modes-live.md` (what ran, run id, any issue).
