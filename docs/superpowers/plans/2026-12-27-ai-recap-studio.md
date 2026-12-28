# AI Recap Studio Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an AI Recap Studio inside the existing FrameFlow desktop app that imports one or many videos, creates reviewed Vietnamese third-person narration, renders each clip, and assembles a final video while leaving the existing source/editor workflow unchanged.

**Architecture:** Recap is a project-scoped bounded context under `/projects/{project_id}/recap`, with its own domain tables, artifact manifest, job queue and worker. It calls existing source download, ASR, AI connection, TTS and FFmpeg capabilities through small adapters; existing `source_videos`, `Job`, editor JSON and render snapshots are not extended with recap state. MVP execution is serial, checkpointed and revision-fenced.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLite migrations, existing FrameFlow worker/FFmpeg/TTS/AI provider code, React 19, React Router, TypeScript, Vitest, pytest.

**Spec:** [docs/superpowers/specs/2026-12-27-ai-recap-studio-design.md](/Users/buibatruong/Documents/Projects/frame-flow/docs/superpowers/specs/2026-12-27-ai-recap-studio-design.md)

## Global Constraints

- The current `add link → setup → step pipeline → editor → render` flow keeps its routes, tables, job kinds and behavior.
- Recap is a child of an existing FrameFlow project and every API request validates `X-FrameFlow-Project` through the existing project dependency.
- Recap artifacts use a contained `recap/<recap_id>/...` namespace and are never shared across FrameFlow projects.
- MVP runs one RecapWorker stage at a time; a failed item does not fail other items.
- A job publishes output only when its frozen revision and input hash still match.
- The default output keeps each source video timeline. If narration does not fit a scene, rewrite first, then bounded time-stretch; otherwise block for review.
- Cloud AI is opt-in and the UI must show the data class being sent. Whole-video upload to a provider is out of scope for MVP.
- Every new public API model is included in generated `openapi.json` and `schema.d.ts`.

## Review Focus

- A recap route must reject a valid recap ID belonging to another FrameFlow project. Test in Task 2 with a cross-project request.
- A stale script/narration job must not publish over a newer revision. Test the revision fence in Tasks 3–5.
- A cancelled FFmpeg/TTS process must leave no registered output artifact. Test cancellation and late-result behavior in Tasks 3 and 6.
- A batch with one failed item must still render/retry the remaining items. Test item isolation in Tasks 2–3 and the UI state in Task 8.
- A source with no usable ASR or low scene confidence must become `needs_review` with an actionable error, never a fabricated script. Test in Task 4.

---

### Task 1: Add recap domain, schema and feature capability

**Files:**
- Create: `engine/frameflow/db/migrations/0021_ai_recap.sql`
- Create: `engine/frameflow/domain/recap.py`
- Create: `engine/frameflow/db/repositories/recap.py`
- Create: `engine/frameflow/api/schemas/recap.py`
- Modify: `engine/frameflow/domain/enums.py`
- Modify: `engine/frameflow/db/rows.py`
- Modify: `engine/frameflow/config.py`
- Modify: `engine/frameflow/api/capabilities.py`
- Test: `tests/engine/test_recap_repository.py`, `tests/engine/test_db_migrations.py`, `tests/engine/test_recap_capability.py`

**Interfaces:**
- Produce `RecapProject`, `RecapItem`, `RecapScript`, `RecapNarration`, `RecapRender`, `RecapTimeline`, `RecapArtifact`, `RecapJob` and `RecapJobAttempt` domain models.
- Produce repository functions `create_recap_project`, `get_recap_project_for_project`, `list_recap_items`, `insert_recap_item`, `update_recap_item_status`, `insert_script_version`, `insert_narration`, `insert_recap_render`, `insert_recap_job`, `claim_next_recap_job`, and `record_recap_attempt`.
- Produce `recap_enabled(settings: SidecarSettings) -> bool`, controlled by `FRAMEFLOW_AI_RECAP_STUDIO` and surfaced in `/capabilities`.

- [ ] **Step 1: Write migration and repository tests.** Assert all recap tables/indexes exist after migration, UUID ownership is enforced by repository queries, script versions are immutable, and item/project revisions increment on writes.
- [ ] **Step 2: Run the focused tests and verify they fail** because the migration, models and repository functions do not exist.
- [ ] **Step 3: Implement `0021_ai_recap.sql` and the domain/repository layer.** Keep recap columns normalized where they are queried; keep user-editable settings and scene mappings in validated JSON columns. Add explicit status enums for project/item/script/narration/render/job states.
- [ ] **Step 4: Add the feature capability and API schemas.** The capability is false by default in tests and does not change existing capabilities when disabled.
- [ ] **Step 5: Run `pytest tests/engine/test_recap_repository.py tests/engine/test_db_migrations.py tests/engine/test_recap_capability.py -v`.** Expected: PASS, with the existing migration suite still passing.
- [ ] **Step 6: Commit** `feat: add recap domain and storage contracts`.

### Task 2: Build import and project-scoped recap API

**Files:**
- Create: `engine/frameflow/api/routes/recap.py`
- Create: `engine/frameflow/services/recap/__init__.py`
- Create: `engine/frameflow/services/recap/ingest.py`
- Create: `engine/frameflow/media/recap_ingest.py`
- Modify: `engine/frameflow/api/routes/__init__.py`
- Modify: `engine/frameflow/security/paths.py`
- Test: `tests/engine/test_recap_api.py`, `tests/engine/test_recap_ingest.py`

**Interfaces:**
- Routes use the existing `ProjectDep` and paths under `/projects/{project_id}/recap`.
- Produce `POST /projects/{project_id}/recap`, `GET/DELETE /projects/{project_id}/recap/{recap_id}`, `POST .../items/import`, `GET .../items`, and `DELETE .../items/{item_id}`.
- Produce `import_local_video(project, recap_id, path) -> RecapItem` and `import_video_url(project, recap_id, url, credentials) -> RecapItem`.
- Produce `normalize_recap_input(source_path, work_dir) -> NormalizedVideo` with duration, stream metadata, normalized path and SHA-256.

- [ ] **Step 1: Write API tests.** Cover project creation, file import, a newline-separated URL list, malformed URL rejection, path containment, duplicate checksum handling, cross-project 404, and one bad item not aborting the rest.
- [ ] **Step 2: Run `pytest tests/engine/test_recap_api.py tests/engine/test_recap_ingest.py -v` and verify failure.**
- [ ] **Step 3: Implement the routes and ingest adapter.** Reuse existing source-service URL adapter/credential handling and FFmpeg probe/normalization, but write files only under the recap namespace and never create a `source_video` row.
- [ ] **Step 4: Add the import acknowledgement field and validation.** Persist the user’s rights acknowledgement on the recap project/item before a download job can be queued; do not transmit it to providers.
- [ ] **Step 5: Run the focused tests and existing source import tests.** Expected: PASS with no changes to source routes.
- [ ] **Step 6: Commit** `feat: add project-scoped recap import API`.

### Task 3: Add checkpointed RecapWorker and lifecycle controls

**Files:**
- Create: `engine/frameflow/jobs/recap_worker.py`
- Create: `engine/frameflow/jobs/recap_handlers.py`
- Create: `engine/frameflow/jobs/recap_runtime.py`
- Create: `engine/frameflow/services/recap/jobs.py`
- Modify: `engine/frameflow/api/app.py`
- Modify: `engine/frameflow/api/context.py`
- Test: `tests/engine/test_recap_worker.py`, `tests/engine/test_recap_jobs.py`

**Interfaces:**
- Produce `RecapWorker.run_once() -> bool`, `start_recap_worker_hook(ctx)`, `stop_recap_worker_hook(ctx)`, and `enqueue_recap_stage(tx, project_id, recap_id, item_id, stage, input_hash) -> RecapJob`.
- Produce `cancel_recap_job(ctx, recap_id, job_id)`, `retry_recap_job(ctx, recap_id, job_id)`, and `resume_recap_item(ctx, item_id)`.
- Stages are `import`, `understand`, `script`, `narration`, `clip_render`, and `assemble`; only committed stages are resumable.

- [ ] **Step 1: Write worker tests.** Assert serial claim order, checkpoint creation, stale revision rejection, cancellation before handler execution, cancellation during a subprocess, retry from the last checkpoint, `needs_review` for unknown provider outcome, and no duplicate publish after restart.
- [ ] **Step 2: Run `pytest tests/engine/test_recap_worker.py tests/engine/test_recap_jobs.py -v` and verify failure.**
- [ ] **Step 3: Implement the separate worker.** Use a separate lock/thread and existing `CancelToken`/subprocess helpers, but do not register recap jobs in the existing `Job` enum/table or make `JobWorker` dispatch them. Keep progress events project/recap scoped.
- [ ] **Step 4: Add startup/shutdown hooks and API lifecycle handlers.** The feature flag prevents new jobs, while an already-running job can finish or be cancelled.
- [ ] **Step 5: Run focused worker tests plus `tests/engine/test_worker.py`.** Expected: PASS and no change in existing worker behavior.
- [ ] **Step 6: Commit** `feat: add checkpointed recap worker`.

### Task 4: Implement understanding, transcript and scene map

**Files:**
- Create: `engine/frameflow/services/recap/understanding.py`
- Create: `engine/frameflow/services/recap/scenes.py`
- Create: `engine/frameflow/services/recap/language.py`
- Modify: `engine/frameflow/media/extraction/asr.py`
- Modify: `engine/frameflow/media/extraction/backends/__init__.py`
- Modify: `engine/frameflow/api/routes/recap.py`
- Test: `tests/engine/test_recap_understanding.py`, `tests/engine/test_recap_scenes.py`

**Interfaces:**
- Produce `understand_item(ctx, item_id) -> UnderstandingResult`, `detect_source_language(transcript) -> str`, and `build_scene_map(video_path, cues) -> list[Scene]`.
- Produce `GET .../transcript`, `GET .../scenes`, and `POST .../understand` routes.
- `UnderstandingResult` includes transcript artifact, language, timestamped cues, scene confidence and model/config hash.

- [ ] **Step 1: Write tests with deterministic ASR cues and synthetic shot boundaries.** Cover Japanese, Korean, Chinese and Vietnamese language labels, no-audio input, OCR-only input, scene gaps, and low-confidence `needs_review`.
- [ ] **Step 2: Run focused tests and verify failure.**
- [ ] **Step 3: Implement the adapter.** Reuse the current extraction ASR/OCR contracts and FFmpeg probing; pass the detected `ja`, `ko`, `zh` or `vi` language through the existing `AsrBackend.transcribe(language=...)` protocol instead of using the current hard-coded language constant. Add a lightweight shot-boundary detector over sampled frames. Do not claim full visual understanding when confidence is low.
- [ ] **Step 4: Add optional multimodal provider input.** Sample frames only when the selected AI connection explicitly supports media; use existing `generate_turn`/protocol conversion and persist the provider request reference without credentials.
- [ ] **Step 5: Run focused tests and existing extraction tests.** Expected: PASS.
- [ ] **Step 6: Commit** `feat: add recap understanding pipeline`.

### Task 5: Generate and review Vietnamese third-person scripts

**Files:**
- Create: `engine/frameflow/services/recap/scripts.py`
- Create: `engine/frameflow/ai/recap_prompts.py`
- Modify: `engine/frameflow/api/routes/recap.py`
- Test: `tests/engine/test_recap_scripts.py`, `tests/engine/ai/test_recap_prompts.py`

**Interfaces:**
- Produce `draft_script(ctx, item_id, style, connection_id) -> RecapScript` and `regenerate_script(ctx, script_id, instructions) -> RecapScript`.
- Produce `validate_script_segments(script, scene_map, duration_ms) -> ScriptValidation`.
- Routes: `POST .../items/{item_id}/scripts`, `PUT .../scripts/{script_id}`, and `POST .../scripts/{script_id}/regenerate`.

- [ ] **Step 1: Write tests.** Assert the prompt includes source language, scene timestamps, Vietnamese third-person constraints and “do not invent”; malformed provider JSON is rejected; edits create a new version; scripts with missing scene coverage become `needs_review`.
- [ ] **Step 2: Run focused tests and verify failure.**
- [ ] **Step 3: Implement structured script generation.** Use existing AI connection/provider protocol, parse a strict JSON scene-segment response, preserve raw provider text for diagnostics, and keep manual edits as immutable versions.
- [ ] **Step 4: Implement duration validation.** Give each scene a narration budget; allow a bounded speed factor, but return a blocking validation result when text still cannot fit.
- [ ] **Step 5: Run focused tests and existing AI runtime tests.** Expected: PASS with no changes to existing AI runs.
- [ ] **Step 6: Commit** `feat: add reviewed recap scripts`.

### Task 6: Add narration, voice selection and audio mix

**Files:**
- Create: `engine/frameflow/services/recap/narration.py`
- Create: `engine/frameflow/services/recap/audio_mix.py`
- Modify: `engine/frameflow/providers/registry.py` only to expose a read-only narration adapter
- Modify: `engine/frameflow/api/routes/recap.py`
- Test: `tests/engine/test_recap_narration.py`, `tests/engine/test_recap_audio_mix.py`

**Interfaces:**
- Produce `list_recap_voices(project)`, `preview_narration(item_id, script_id, voice_id, options)`, `synthesize_narration(item_id, script_id, voice_id, options)`, and `build_mix_spec(item_id, original_volume, narration_volume, muted, ducking)`.
- Routes: `GET .../voices`, `POST .../narration/preview`, `POST .../narration`, and `PUT .../mix`.

- [ ] **Step 1: Write tests.** Cover voice availability errors, cache hits, script revision fencing, scene fit/rewrite request, original mute, volume bounds, ducking on/off and output duration.
- [ ] **Step 2: Run focused tests and verify failure.**
- [ ] **Step 3: Implement the narration adapter.** Reuse the existing TTS provider registry and fitting/audio normalization code; cache by script hash, voice ID and voice configuration. Do not mutate the existing localization tables.
- [ ] **Step 4: Implement mix spec and audio filter construction.** Keep `original_muted` explicit, normalize volumes to 0–1 and reject NaN/out-of-range values before FFmpeg.
- [ ] **Step 5: Run focused tests and existing localization/TTS tests.** Expected: PASS.
- [ ] **Step 6: Commit** `feat: add recap narration and audio mix`.

### Task 7: Render clips and assemble the final timeline

**Files:**
- Create: `engine/frameflow/services/recap/render.py`
- Create: `engine/frameflow/services/recap/assembly.py`
- Modify: `engine/frameflow/media/render/encoder.py` only for a reusable filter helper if required
- Modify: `engine/frameflow/api/routes/recap.py`
- Test: `tests/engine/test_recap_render.py`, `tests/engine/test_recap_assembly.py`, `tests/engine/media/test_recap_ffmpeg.py`

**Interfaces:**
- Produce `render_recap_clip(ctx, item_id, narration_id) -> RecapArtifact`, `validate_timeline(item_order, item_ids) -> None`, and `assemble_recap(ctx, recap_id, timeline_version) -> RecapArtifact`.
- Routes: `POST .../items/{item_id}/render`, `PUT .../timeline`, and `POST .../assemble`.

- [ ] **Step 1: Write unit tests.** Assert atomic temp output/publish, source and narration durations, mute/volume filter parameters, hard-cut ordering, duplicate/missing item rejection and stale timeline rejection.
- [ ] **Step 2: Run unit tests and verify failure.**
- [ ] **Step 3: Implement clip render using existing FFmpeg tool resolution and cancellation-aware subprocess execution.** Publish only after ffprobe validation and a manifest transaction; register no partial file.
- [ ] **Step 4: Implement assembly.** Normalize compatible streams, concat clips in the frozen order, write a final manifest and expose clip/final artifact download through a recap route guarded by project ownership.
- [ ] **Step 5: Run media tests with `pytest -m requires_ffmpeg tests/engine/media/test_recap_ffmpeg.py -v` and the unit tests.** Expected: PASS; skip only when the repository’s existing FFmpeg marker is unavailable.
- [ ] **Step 6: Commit** `feat: render and assemble recap videos`.

### Task 8: Add the Recap Studio desktop workflow

**Files:**
- Create: `apps/desktop/src/features/recap/RecapRoute.tsx`
- Create: `apps/desktop/src/features/recap/RecapPage.tsx`
- Create: `apps/desktop/src/features/recap/api.ts`
- Create: `apps/desktop/src/features/recap/types.ts`
- Create: `apps/desktop/src/features/recap/recap-store.ts`
- Create: `apps/desktop/src/features/recap/ImportPanel.tsx`
- Create: `apps/desktop/src/features/recap/UnderstandingPanel.tsx`
- Create: `apps/desktop/src/features/recap/ScriptPanel.tsx`
- Create: `apps/desktop/src/features/recap/VoiceMixPanel.tsx`
- Create: `apps/desktop/src/features/recap/RenderPanel.tsx`
- Modify: `apps/desktop/src/app/router.tsx`
- Modify: `apps/desktop/src/app/paths.ts`
- Modify: `apps/desktop/src/app/AppShell.tsx` or the existing project navigation component
- Modify: `apps/desktop/src/lib/api/openapi.json`, `apps/desktop/src/lib/api/schema.d.ts`
- Modify: `apps/desktop/src/i18n/en.ts`, `apps/desktop/src/i18n/vi.ts`
- Test: `tests/ui/features/recap/recap-route.test.tsx`, `tests/ui/features/recap/recap-store.test.ts`, `tests/ui/features/recap/recap-panels.test.tsx`

**Interfaces:**
- Add `paths.recap(projectId, recapId?)` and typed API functions matching Task 2–7 routes.
- `recap-store` owns selected item, active step, script version, mix settings, per-item progress and error state; it must not import the existing studio store.

- [ ] **Step 1: Write UI tests.** Cover feature flag hidden state, import rows with independent errors, script approval gate, voice/mix controls, per-item retry/cancel, reorder and final output state.
- [ ] **Step 2: Run `pnpm --filter desktop test -- --run tests/ui/features/recap` and verify failure.**
- [ ] **Step 3: Add project child routes and API client/types.** Lazy-load RecapRoute; preserve all existing child routes and source links.
- [ ] **Step 4: Implement the panels and store.** Keep the visual language of the current app, make the active item/status explicit, and prevent narration/render actions until the script is approved and dependencies are ready.
- [ ] **Step 5: Regenerate API artifacts with `make api-types`.** Review only recap additions in `openapi.json` and `schema.d.ts`.
- [ ] **Step 6: Run UI tests and `pnpm --filter desktop typecheck`.** Expected: PASS.
- [ ] **Step 7: Commit** `feat: add AI Recap Studio UI`.

### Task 9: Integrate deletion, cleanup, capability rollout and compatibility checks

**Files:**
- Modify: `engine/frameflow/services/deletion.py`
- Modify: `engine/frameflow/api/deletion.py`
- Modify: `engine/frameflow/jobs/cleanup.py`
- Modify: `engine/frameflow/api/routes/projects.py`
- Modify: `engine/frameflow/api/app.py`
- Modify: `engine/frameflow/acceptance/report.py` if recap appears in diagnostics
- Test: `tests/engine/test_recap_deletion.py`, `tests/engine/test_workspace_deletion.py`, `tests/engine/test_recap_compatibility.py`

**Interfaces:**
- Produce `delete_recap_project(ctx, project_id, recap_id) -> DeletionResult` with running-job protection and manifest-based file cleanup.
- Extend project deletion only to cascade recap rows/artifacts owned by the project; do not change source artifact pinning semantics.

- [ ] **Step 1: Write deletion and compatibility tests.** Cover deletion with running job, cancelled job recovery, orphan temp files, project deletion cascade, feature flag off, migration from schema 20, and all existing source/editor tests unchanged.
- [ ] **Step 2: Run focused tests and verify failure.**
- [ ] **Step 3: Implement cleanup/deletion integration.** Use the existing worker lock and pending-file-deletion pattern; never delete a file outside the project root or a manifest-owned recap namespace.
- [ ] **Step 4: Add the capability rollout behavior.** When disabled, hide the route and reject recap mutations with a stable capability error; existing project routes remain available.
- [ ] **Step 5: Run `pytest tests/engine/test_recap_deletion.py tests/engine/test_recap_compatibility.py tests/engine/test_workspace_deletion.py -v` and the full engine suite.** Expected: PASS.
- [ ] **Step 6: Commit** `feat: finish recap cleanup and rollout gates`.

### Task 10: End-to-end verification and release gate

**Files:**
- Create: `tests/engine/e2e/test_recap_vertical_slice.py`
- Create: `tests/ui/features/recap/recap-e2e.test.tsx`
- Modify: `docs/phase-1-release-checklist.md` or add `docs/ai-recap-release-checklist.md`

- [ ] **Step 1: Add an offline vertical-slice fixture.** Use a short synthetic MP4, deterministic ASR cues, a fake AI connection, a fake TTS provider and FFmpeg when available; assert transcript → reviewed script → narration → clip → assembly.
- [ ] **Step 2: Run the engine suite, UI suite, typecheck, lint and API artifact check.**

```bash
rtk make engine-test
rtk make engine-lint
rtk make engine-typecheck
rtk make ui-typecheck
rtk make ui-lint
rtk make ui-test
rtk make api-types-check
```

- [ ] **Step 3: Run a manual compatibility pass.** Open an existing project, complete its current source/editor/render flow, then enable Recap Studio and run a one-item recap in the same app session. Record that old project data and outputs are unchanged.
- [ ] **Step 4: Run packaging/sidecar tests.** Verify the feature flag default, bundled runtime imports and no new unpinned dependency.
- [ ] **Step 5: Commit** `test: verify recap vertical slice and compatibility gate`.

## Execution Order and Delivery Slices

1. Tasks 1–3 deliver a testable import and resumable job foundation.
2. Tasks 4–6 deliver the single-item understanding → script → narration vertical slice.
3. Task 7 delivers playable clip and final assembly artifacts.
4. Task 8 delivers the desktop UX.
5. Task 9 closes deletion, rollout and compatibility behavior.
6. Task 10 is the release gate.

Do not start the next slice until the preceding slice’s focused tests pass. Keep all changes on a feature branch and preserve unrelated existing work in the checkout.
