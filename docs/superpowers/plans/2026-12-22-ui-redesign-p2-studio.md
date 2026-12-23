# UI redesign Phase 2: Video studio — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to carry out this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the five per-video tabs (Setup, Subtitle extraction, Editor, Duyệt, Logs) with one studio screen at `projects/:projectId/sources/:sourceId`. Every capability those tabs offer today must still be there.

**Architecture:** `features/studio/` has five parts:

- a top bar;
- a rail of six panels;
- a stage that shows `FramePicker`+`RegionEditor` until the preview can play, and `VideoCanvas` after;
- a docked `SubtitleTimeline`;
- a panel host.

One vanilla zustand **studio store** composes three existing pieces: the editor store (`features/editor/store.ts`), the setup model (`video-setup-model.ts`) and the extraction form (`extraction-form.ts`). It exposes:

- one "owner" adapter for `render_spec` and `localization_settings`;
- one `saveAll()` sequence. After each committed write, it rebases the other drafts and the undo history.

The old page shells are deleted. Their inner components are reused, restyled with the P1 primitives, and their strings move to `studio.*` keys.

**Tech Stack:**

- React 19.2 and react-router 7 (data router from P1);
- zustand 5 (vanilla stores);
- Tailwind v4 + shadcn/ui (`components/ui/*`, P1) and `components/app/*` (P1);
- `lucide-react`, used through `components/app/icons.ts` (P1);
- `useT` / `translate` and the `i18n/engine.ts` helpers (P1);
- vitest + Testing Library (`tests/ui`).

**Spec:** `docs/superpowers/specs/2026-12-22-ui-redesign-design.md`, section 4 "Video studio".

**Contract:** `docs/superpowers/plans/2026-12-22-ui-redesign-contract.md`, including "Amendments after plan review".

**P1 plan:** `docs/superpowers/plans/2026-12-22-ui-redesign-p1-foundation.md`. P1 is merged before this plan starts.

## Global Constraints

**Stack and scope**
- React 19.2, react-router 7, zustand 5, Vite, Tauri 2. Tests use vitest + Testing Library under `tests/ui`.
- No engine or API changes. Every studio action reuses an existing call; no new endpoints.
- No new product features, no change to the AI workflow logic, no version bump. The minimum window size stays as it is today.
- No capability of today's five tabs may be lost, or hidden behind more clicks than now. That covers every field, action, warning, conflict dialog and job-progress indicator.

**Strings and i18n**
- No hard-coded user-visible strings. Use `t()` in components and `translate()` in stores and helpers.
- Every string is added under `studio.*` in both `i18n/vi.ts` and `i18n/en.ts`.
- Strings in P2-owned shared files (`lib/ui/{FramePicker,RegionEditor,JobProgress}.tsx`) are appended at the end of `common` with the prefix `common.p2`.
- Toasts keep `notify(message: string, tone?)` and receive translated text.
- Engine text goes through `jobKindLabel(t, kind)`, `jobStateLabel(t, state)`, `jobStepLabel(t, step)` and `errorMessage(t, code, fallback)` from `@/i18n/engine`. Unknown text is shown as received.
- Every file a task translates is removed from `LEGACY_UNTRANSLATED` in `apps/desktop/eslint.config.js`, in that same task. Lint ("no JSX literal strings") must pass.

**Components and icons**
- An icon-only control is always an `IconButton`, which gives it a tooltip and an `aria-label`. Extra tooltip detail goes in its `tooltip` prop; the accessible name stays the label. Text stays on primary actions, destructive confirmations and form labels.
- Every `Slider` gets an `aria-label` (or `aria-labelledby`); P1's `Slider` copies it onto each thumb, which is where `role="slider"` sits.
- Features import icons only from `components/app/icons.ts`. P2 may add entries there but never changes existing ones.
- Overlays (dialog, alert-dialog, popover, dropdown-menu, tooltip) share one layer, `z-100`, and toasts sit at `z-110`. There is no Combobox: use `select`, or `popover` plus a list.

**Design scales**
- Type: `xs 11 / sm 12 / base 13 / md 14 / lg 16 / xl 20 / 2xl 24` px.
- Control heights: `h-7` 28 px for dense panel controls, `h-8` 32 px by default, `h-9` 36 px for primary page actions.
- Radii: `sm 4 / md 6 / lg 8 / xl 12`. Spacing: `--spacing: 4px`.
- Arbitrary Tailwind values are banned by lint.

**Forms**
- The label sits above the control, in a single column (`Field`).
- Short related fields go in a `FieldPair`.
- Groups are `Section`s with an icon.
- The left edges of every control in a panel line up.

**Legacy CSS**
- Migrated screens use only components and utilities, never legacy class names.
- P1 moves the studio stylesheets' `import` lines into `styles/index.css` (legacy layer). P2 deletes a stylesheet by removing its `@import` there and deleting the file, once nothing uses its classes.

**Testing and build**
- The unsaved-changes guard is in scope: P1 provides it and P2 wires it in.
- The default test locale is `en`. Vietnamese is covered by dedicated tests.
- `make check` stays green. Release CI builds with `pnpm --filter desktop build` (`tsc --noEmit && vite build`).
- Run one test file with `pnpm --filter desktop test <file-substring>`. Vitest's `include` is `../../tests/ui/**/*.test.{ts,tsx}` (apps/desktop/vitest.config.ts:12).

## Review Focus

1. **The editor revision moves during a save.** An AI job or a second window can commit between our setup PUT and our editor PUT. The user expects a conflict banner and the draft kept. The foreign revision must never be absorbed silently. Pinned in Task 4: `stops with an editor conflict when the server moved past our own write`.
2. **A reference clip is pending without a transcript, alongside other edits.** Save writes everything else and keeps the clip, then warns. The studio stays dirty (VideoSetupPage.tsx:517-538). Pinned in Task 4: `saves everything but a reference clip that still has no transcript`. "Save and leave" / "Save and close" must not drop the clip: the leave dialog stays open and says the transcript is missing. Pinned in Task 14: `Save and leave keeps the dialog open while a reference clip has no transcript` and its window-close twin.
3. **Save is triggered twice.** For example Cmd+S plus a click, or Save-and-leave during a save. Exactly one sequence runs. Pinned in Task 4: `runs one save sequence when saveAll is called twice`.
4. **Digits are typed in a text field.** In segment text, a transcript or a note, the digit must be typed, not switch panels. Pinned in Task 5: `does not switch panels when 1–6 is typed in a text field`.
5. **The user goes from one dirty video to another**, through the breadcrumb or the library. The guard asks first. After leaving, no draft, reference clip or AI note leaks into the next video. Pinned in Task 14: `asks before leaving for another video and starts the next video clean`.

---

## File structure

New (`apps/desktop/src/`):

| File | Responsibility |
|---|---|
| `features/studio/primary-action.ts` | Pure `primaryAction(input)` (the spec's 10 ordered rules), `startBlockers(input)`, `buildPrimaryActionInput(...)`. |
| `features/studio/save-model.ts` | Pure helpers: `hasPlayablePreview`, `specOwner`, `rebaseValue`, `specOf`, plus the `SavePart` and `SaveAllResult` types. |
| `features/studio/studio-store.ts` | `createStudioStore`. Holds the setup and extraction slices, the owner adapter, and the reference/engine/note edits. Provides `saveAll`, `discardAll`, `startPipeline`, `changeMode`, a UI slice and the video actions. Exports `extractionValue` (the OCR area is derived from the subtitle box) and the selectors `selectDirty`, `selectUnsaved`, `selectConflict` and `selectCanSave`. |
| `features/studio/colors.ts` | `rgbOf`, `withRgb` (moved from VideoSetupPage.tsx:60-62). |
| `features/studio/StudioContext.tsx` | `StudioProvider`, `useStudioContext()`, `useStudio(selector)`, `useEditorState(selector)`. |
| `features/studio/StudioRoute.tsx` | Route element, keyed by generation + source, and `LegacySourceRedirect`. |
| `features/studio/Studio.tsx` | Layout: top bar, rail, stage + timeline, panel host, banners, guard and shortcuts. |
| `features/studio/StudioCrumbs.tsx` | Back chevron and batch/video crumbs, portalled into the shell's `NavigationSlot` / `BreadcrumbSlot` as SourceLayout.tsx:43-49 does today. |
| `features/studio/TopBar.tsx`, `PrimaryActionButton.tsx` | Save-state badge, undo/redo/save, `⋯`, primary action. |
| `features/studio/MoreMenu.tsx`, `PresetDialog.tsx` | `⋯` menu, and the preset apply/save dialog (from `PresetMenu`, VideoSetupPage.tsx:388-421). |
| `features/studio/Rail.tsx`, `use-studio-shortcuts.ts` | The six rail buttons. Shortcuts 1–6, Cmd/Ctrl+S, Cmd/Ctrl+Z, Shift+Cmd/Ctrl+Z, Cmd/Ctrl+Y, Space and Delete (from EditorPage.tsx:166-198). |
| `features/studio/Stage.tsx`, `StageRegionEditor.tsx`, `StageActions.tsx` | Canvas or picker, the source ↔ edited toggle and draw mode. Region editing on `FramePicker` with `SubtitleSample`. Render preview / export (from ApproximationNotice.tsx). |
| `features/studio/Timeline.tsx` | The docked `SubtitleTimeline`, or an `EmptyState`. |
| `features/studio/StudioBanners.tsx` | One banner list plus `AlertDialog`s for every conflict, warning and lock state. |
| `features/studio/panels/RegionsPanel.tsx` | Boxes, logo masks, watermarks, mask fields, transform, recalculate region. |
| `features/studio/panels/TextStylePanel.tsx` | Size, colours, outline, background, sample line. |
| `features/studio/panels/{SubtitlesPanel,ExtractionSection,PendingExtraction}.tsx` | Extraction config, start/progress, pending accept/keep, segment inspector, follow-playhead. |
| `features/studio/panels/{AudioPanel,ReferenceVoice}.tsx` | Mix, separation, engine, provider/voice, reference voice, voice settings, voice track. |
| `features/studio/panels/AIPanel.tsx` | Mode picker + note, AI-chosen settings, `AIRunPanel`, approval state. |
| `features/studio/panels/LogsPanel.tsx` | Job/step log (from SourceLogsPage.tsx). |
| `features/ai/ApprovalState.tsx` | Approval content from `ApprovalPage` (ApprovalPage.tsx:18-146), without the page chrome. |
| `features/editor/AudioFields.tsx` | Controlled `AudioMixFields` and `VoiceSettingsFields`, extracted from `AudioInspector`. |
| `features/editor/OverlayFields.tsx` | Controlled `MaskFields`, `WatermarkFields` and `TransformFields`, extracted from `OverlayInspector`. |

New tests, in `tests/ui/features/studio/`:

- `primary-action.test.ts`, `save-model.test.ts`, `studio-store.test.ts`, `support.tsx`;
- `studio-shell.test.tsx`, `stage.test.tsx`, `top-bar.test.tsx`, `banners.test.tsx`, `guard.test.tsx`, `redirects.test.tsx`, `vi-locale.test.tsx`;
- one test per panel: `regions-panel.test.tsx`, `text-style-panel.test.tsx`, `subtitles-panel.test.tsx`, `audio-panel.test.tsx`, `ai-panel.test.tsx`, `logs-panel.test.tsx`.

Modified:

- `app/paths.ts`;
- `projectChildRoutes()` in `app/router.tsx` (P1's file; P2 edits only the `sources/:sourceId` subtree);
- `features/editor/{model,store,project-persistence,actions,SubtitleInspector,SubtitleTimeline,OverlayInspector,AudioInspector}.ts(x)`;
- `features/editor/preview/VideoCanvas.tsx` (strings only);
- `features/ai/{AIRunPanel,AIRunChanges,ReviewGuidance}.tsx`;
- `features/sources/{video-setup-model,extraction-form,WorkflowModePicker,AIChosenSettings,VoiceEngineField}.ts(x)`;
- `lib/ui/{FramePicker,RegionEditor,JobProgress}.tsx` (P2-owned per the contract amendment);
- `i18n/vi.ts` and `i18n/en.ts` (`studio.*` and `common.p2*` only);
- `components/app/icons.ts` (additions only);
- `apps/desktop/eslint.config.js` (removals from `LEGACY_UNTRANSLATED` only);
- `app/useUnsavedChangesGuard.tsx` and `components/app/ConfirmLeaveDialog.tsx` (P1 files; one additive, backward-compatible change in Task 14: `LeaveBlockedError` and an optional `error` line), with `tests/ui/app/unsaved-changes-guard.test.tsx`;
- `styles/index.css` (removing the five studio `@import` lines, Task 15 only);
- `tests/ui/features/editor/fixtures.ts`.

Deleted in Task 15:

- `features/sources/{SourceLayout,VideoSetupPage,ExtractionSetupPage,SourceLogsPage}.tsx`;
- `features/editor/{EditorPage,ApproximationNotice,OverlayInspector,AudioInspector}.tsx`;
- `features/ai/ApprovalPage.tsx`;
- `features/sources/{video-setup.css,workspace-repair.css,extraction-logs.css}`;
- `features/editor/editor-inspectors.css`;
- `features/ai/ai-run.css`.

Every remaining importer of these files, source and test, is listed with its migration in Task 15's Files table; test importers are migrated by Tasks 6, 7, 9, 10, 11 and 13 before Task 15 deletes anything.

Before P1, these stylesheets' only importers were P2 files: AIRunPanel.tsx:14, ApprovalPage.tsx:12, ExtractionSetupPage.tsx:24, SourceLogsPage.tsx:9, SourceLayout.tsx:10, VideoSetupPage.tsx:29-30 and EditorPage.tsx:24-25.

Consumed unchanged (owned by P3): `features/sources/PipelineStartDialog.tsx`, `features/jobs/JobActions.tsx`, `features/sources/SourceCard.tsx`.

### Icons added to `components/app/icons.ts` (only where the name is absent)

| Entry | lucide icon |
|---|---|
| `stageSource` | `scan-eye` |
| `stageOutput` | `monitor-play` |
| `drawBox` | `square-dashed-mouse-pointer` |
| `timeline` | `gantt-chart` |
| `remove` | `x` |
| `upload` | `upload` |
| `transcriptFile` | `file-text` |
| `split` | `scissors` |
| `merge` | `merge` |
| `approve` | `check-check` |
| `playhead` | `locate-fixed` |
| `pause` | `pause` |
| `crop` | `crop` |
| `flip` | `flip-horizontal-2` |
| `watermark` | `stamp` |
| `mask` | `square-dashed` (the same component as `Icons.region`) |

### Message keys

All keys live under `studio`, grouped by area:

- `loading`, `topbar`, `primary`, `menu`, `rail`, `stage`, `timeline`, `banners`, `save`, `errors`;
- one group per panel: `regions`, `text`, `subtitles`, `audio`, `ai`, `approval`, `logs`.

Each task names its keys and pins the English copy wherever a test asserts it. Vietnamese reuses today's wording where it exists, for example `studio.approval.title` = "Duyệt kết quả AI" (ApprovalPage.tsx:101). Where today's copy is English-only, the task supplies the Vietnamese.

---

### Task 1: `primaryAction` pure function

**Files:**
- Create: `apps/desktop/src/features/studio/primary-action.ts`
- Test: `tests/ui/features/studio/primary-action.test.ts`

**Interfaces:**
- Consumes:
  - `canStartFrom(status: SetupStatus, withoutSetup?: boolean): boolean` (video-setup-model.ts:143);
  - `ACTIVE_JOB_STATES` (features/jobs/states.ts:5);
  - the types `SetupStatus`, `SourceDetail`, `WorkflowMode`, `JobKind`, `JobState` and `EditorStoreState`.
- Produces:
  ```ts
  export interface PrimaryActionInput {
    setupStatus: SetupStatus;
    workflowStatus: SourceDetail["workflow_status"];
    workflowMode: WorkflowMode;                               // effective_workflow_mode
    reviewReasons: string[];                                  // review.reasons
    /** review.job_id/job_state when state ∈ failed|cancelled|waiting_review, whatever setup_status is (VideoSetupPage.tsx:498).
     *  errorCode = "PROVIDER_OUTCOME_UNKNOWN" when review.reasons has it, else current_job?.error_code ?? null (VideoSetupPage.tsx:644). */
    retryJob: { id: string; state: JobState; errorCode: string | null } | null;
    activeJob: { id: string; kind: JobKind; state: JobState; cancellable: boolean } | null;
    pendingExtraction: boolean;
    dirty: boolean; conflict: boolean;
    translationsPresent: boolean;                             // some segment voice_enabled && translated_text?.trim() (EditorPage.tsx:315)
    voiceReady: boolean;                                      // preview.dependencies.voice_track.state === "current"
  }
  export type PrimaryAction =
    | { kind: "save" } | { kind: "resolveConflict" }
    | { kind: "progress"; reason: "downloading"; jobId: string | null }
    | { kind: "cancel"; jobId: string; jobKind: JobKind; cancellable: boolean }
    | { kind: "reviewSubtitles" }
    | { kind: "retry"; jobId: string; jobState: JobState; errorCode: string | null }
    | { kind: "reviewAI" } | { kind: "start"; mode: WorkflowMode }
    | { kind: "generateVoice" } | { kind: "export" } | { kind: "openOutput" } | { kind: "none" };
  export function primaryAction(i: PrimaryActionInput): PrimaryAction;
  /** A retryable job that is not the primary action (e.g. waiting_review while setup is in review), shown as a secondary Retry; null when there is none or it is already primary. */
  export function secondaryRetry(i: PrimaryActionInput): { jobId: string; jobState: JobState; errorCode: string | null } | null;
  export type StartBlocker = "aiRunning" | "referenceMissing" | "referencePending" | "setupIncomplete" | "notStartable";
  export function startBlockers(i: { setupStatus: SetupStatus; workflowMode: WorkflowMode; aiRunning: boolean;
    referenceMissing: boolean; referencePending: boolean; setupErrorCount: number }): StartBlocker[];
  export function buildPrimaryActionInput(detail: SourceDetail, editor: EditorStoreState | null,
    flags: { dirty: boolean; conflict: boolean }): PrimaryActionInput;
  ```

- [ ] **Step 1: Write the failing test.** Write one `it` per row of the spec's table, plus the precedence tests.
  - Helper `input(over)` defaults to `setupStatus: "needs_setup"`, `workflowStatus: "none"`, `workflowMode: "manual"`, no jobs and every flag false.
  - Helper `job(kind)` returns `{ id: \`j-${kind}\`, kind, state: "running", cancellable: true }`.

```ts
it("1 dirty or conflicted drafts make Save (or resolve) win over everything", () => {
  expect(primaryAction(input({ dirty: true, setupStatus: "review", activeJob: job("render") }))).toEqual({ kind: "save" });
  expect(primaryAction(input({ conflict: true, dirty: true }))).toEqual({ kind: "resolveConflict" });
});
it("2 downloading shows progress and no action", () =>
  expect(primaryAction(input({ setupStatus: "downloading", activeJob: job("download") }))).toEqual({ kind: "progress", reason: "downloading", jobId: "j-download" }));
it("3 a queued or running pipeline, voice or render job offers Cancel", () => {
  for (const kind of ["extract", "translate", "tts", "render", "preview_render"] as const)
    expect(primaryAction(input({ setupStatus: "processing", activeJob: job(kind) }))).toMatchObject({ kind: "cancel", jobKind: kind });
});
it("4 a pending extraction asks to review new subtitles", () =>
  expect(primaryAction(input({ setupStatus: "review", pendingExtraction: true }))).toEqual({ kind: "reviewSubtitles" }));
it("5 failed offers Retry of the failed job, carrying its error code", () =>
  expect(primaryAction(input({ setupStatus: "failed", retryJob: { id: "j1", state: "failed", errorCode: "PROVIDER_OUTCOME_UNKNOWN" } })))
    .toEqual({ kind: "retry", jobId: "j1", jobState: "failed", errorCode: "PROVIDER_OUTCOME_UNKNOWN" }));
it.each(["failed", "cancelled"] as const)("5 a %s review job offers Retry whatever the setup status", (state) => {
  for (const setupStatus of ["review", "ready_to_start", "done"] as const)
    expect(primaryAction(input({ setupStatus, translationsPresent: true, retryJob: { id: "j2", state, errorCode: null } })))
      .toEqual({ kind: "retry", jobId: "j2", jobState: state, errorCode: null });
});
it("5 a waiting_review job is primary only when setup failed; otherwise it stays a secondary retry", () => {
  const retryJob = { id: "j3", state: "waiting_review" as const, errorCode: "TTS_FAILED" };
  expect(primaryAction(input({ setupStatus: "failed", retryJob }))).toEqual({ kind: "retry", jobId: "j3", jobState: "waiting_review", errorCode: "TTS_FAILED" });
  expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, retryJob })).kind).toBe("generateVoice");
  expect(secondaryRetry(input({ setupStatus: "review", translationsPresent: true, retryJob }))).toEqual({ jobId: "j3", jobState: "waiting_review", errorCode: "TTS_FAILED" });
  expect(secondaryRetry(input({ setupStatus: "failed", retryJob }))).toBeNull();   // already the primary action
});
it("5 failed without a retryable job gives none (Start new pipeline stays in ⋯)", () =>
  expect(primaryAction(input({ setupStatus: "failed" }))).toEqual({ kind: "none" }));
it("buildPrimaryActionInput derives retryJob and its error code like VideoSetupPage.tsx:498,644", () => {
  const base = { review: { job_id: "r1", job_state: "cancelled", job_kind: "tts", reasons: [] } };
  expect(buildPrimaryActionInput(fx.sourceDetail({ ...base, current_job: { id: "r1", error_code: "TTS_FAILED" } }), null, { dirty: false, conflict: false }).retryJob)
    .toEqual({ id: "r1", state: "cancelled", errorCode: "TTS_FAILED" });
  expect(buildPrimaryActionInput(fx.sourceDetail({ review: { ...base.review, reasons: ["PROVIDER_OUTCOME_UNKNOWN"] } }), null, { dirty: false, conflict: false }).retryJob?.errorCode)
    .toBe("PROVIDER_OUTCOME_UNKNOWN");
  expect(buildPrimaryActionInput(fx.sourceDetail({ review: { ...base.review, job_state: "completed" } }), null, { dirty: false, conflict: false }).retryJob).toBeNull();
});
it("6 AI awaiting approval opens the AI review", () =>
  expect(primaryAction(input({ setupStatus: "review", workflowMode: "ai_review", workflowStatus: "awaiting_approval" }))).toEqual({ kind: "reviewAI" }));
it("6 manual mode never offers AI review", () =>
  expect(primaryAction(input({ setupStatus: "review", workflowStatus: "awaiting_approval", translationsPresent: true }))).toEqual({ kind: "generateVoice" }));
it("7 ready_to_start starts; needs_setup starts only when canStartFrom allows it (ai_auto)", () => {
  expect(primaryAction(input({ setupStatus: "ready_to_start" }))).toEqual({ kind: "start", mode: "manual" });
  expect(primaryAction(input({ setupStatus: "needs_setup", workflowMode: "ai_auto" }))).toEqual({ kind: "start", mode: "ai_auto" });
  expect(primaryAction(input({ setupStatus: "needs_setup" }))).toEqual({ kind: "none" });
});
it("8 review with translations and no current voice generates voice", () =>
  expect(primaryAction(input({ setupStatus: "review", translationsPresent: true }))).toEqual({ kind: "generateVoice" }));
it("9 review with a current voice exports the full video", () =>
  expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, voiceReady: true }))).toEqual({ kind: "export" }));
it("10 done opens the output folder", () =>
  expect(primaryAction(input({ setupStatus: "done" }))).toEqual({ kind: "openOutput" }));
it("precedence with the real canStartFrom: restarting from review/done is not primary", () => {
  expect(canStartFrom("review")).toBe(true); expect(canStartFrom("done")).toBe(true);
  expect(primaryAction(input({ setupStatus: "review", translationsPresent: true })).kind).toBe("generateVoice");
  expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, voiceReady: true })).kind).toBe("export");
  expect(primaryAction(input({ setupStatus: "done", voiceReady: true })).kind).toBe("openOutput");
});
it("startBlockers says why Start is disabled (VideoSetupPage.tsx:557-561)", () => {
  expect(startBlockers({ setupStatus: "ready_to_start", workflowMode: "manual", aiRunning: false, referenceMissing: true, referencePending: false, setupErrorCount: 1 }))
    .toEqual(["referenceMissing", "setupIncomplete"]);
  expect(startBlockers({ setupStatus: "needs_setup", workflowMode: "ai_auto", aiRunning: false, referenceMissing: false, referencePending: false, setupErrorCount: 3 })).toEqual([]);
});
it("buildPrimaryActionInput takes the active job from current_job, else from jobs", () => {
  const d = fx.sourceDetail({ current_job: null, jobs: [{ id: "t1", kind: "tts", state: "running" }] });
  expect(buildPrimaryActionInput(d, null, { dirty: false, conflict: false }).activeJob).toMatchObject({ id: "t1", kind: "tts", cancellable: true });
});
```

- [ ] **Step 2: Run** `pnpm --filter desktop test primary-action`.

  Expected: FAIL with "Failed to resolve import @/features/studio/primary-action".
- [ ] **Step 3: Implement `primary-action.ts`.**

  **`primaryAction`** evaluates the rules in order and returns at the first match:

  | Rule | Matches when |
  |---|---|
  | 1 | `conflict` → `resolveConflict`; otherwise `dirty` → `save` |
  | 3 | the job kind is `extract\|translate\|tts\|render\|preview_render` and its state is in `ACTIVE_JOB_STATES` |
  | 6 | `workflowMode !== "manual" && workflowStatus === "awaiting_approval"` |
  | 7 | `(setupStatus === "ready_to_start" \|\| setupStatus === "needs_setup") && canStartFrom(setupStatus, workflowMode === "ai_auto")` |
  | 8 | `setupStatus === "review" && translationsPresent && !voiceReady` |
  | 9 | `setupStatus === "review" && voiceReady` |

  The other rules follow the test cases above.

  **`buildPrimaryActionInput`**
  - It reads:
    - `detail.review`, `detail.current_job`, `detail.jobs` and `detail.pending_extraction`;
    - `editor?.history?.present.segments`;
    - `editor?.derivedResources?.preview.dependencies.voice_track.state`.
  - It sets `cancellable` to true for `detail.current_job`. Today that job is cancelled through `JobActions cancelOnly` (VideoSetupPage.tsx:642).
  - It also sets `cancellable` for `tts`, `render` and `preview_render` jobs.

  **`startBlockers`** returns these blockers, in this order:
  - `"aiRunning"`;
  - `"referenceMissing"`;
  - `"referencePending"`;
  - `"setupIncomplete"` when `workflowMode !== "ai_auto" && setupErrorCount > 0`;
  - `"notStartable"` when `!canStartFrom(setupStatus, workflowMode === "ai_auto")`.
- [ ] **Step 4: Run** `pnpm --filter desktop test primary-action`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/studio/primary-action.ts tests/ui/features/studio/primary-action.test.ts
git commit -m "feat(studio): primaryAction rules"
```

---

### Task 2: Editor draft rebase, discard and conflict marking

**Why.** The spec (line 314) asks to rebase through "the editor store's existing server-ahead / reload-keeping-draft path". No such path exists:

- `refresh()` only sets `serverAhead: true` (store.ts:130-131);
- a later save then fails its CAS check (store.ts:256-276);
- `rebaseLayout` (store.ts:21-28) rebases only the layout, and only at the same revision.

This task adds that rebase, in the same style. It also adds a discard that really clears the stash: today `dispose()` writes a dirty draft back to the stash (store.ts:357-363, via `stash` at store.ts:83-88).

**Files:**
- Modify: `apps/desktop/src/features/editor/model.ts`, after `setLocalization` (model.ts:530-540)
- Modify: `apps/desktop/src/features/editor/store.ts` — the interface at store.ts:34-65 and the returned object at store.ts:150-364
- Test: `tests/ui/features/editor/model.test.ts`, `tests/ui/features/editor/store.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // model.ts
  export interface RebaseKeep { spec: boolean; localization: boolean }
  /** Copies reference_asset_id/reference_artifact_id/reference_sha256/reference_text from `server.voice` onto `settings.voice`. */
  export function withServerReference(settings: LocalizationSettings | null, server: LocalizationSettings | null): LocalizationSettings | null;
  /** Moves a draft onto `server` (same active extraction, newer revision). Segment commands are kept; render_spec and
   *  localization keep the draft's pending values only where `keep` says this draft owns them, else take the server's. */
  export function rebaseDraft(d: EditorDraft, server: EditorState, keep: RebaseKeep): EditorDraft;
  // store.ts — added to EditorStoreState
  rebaseOnto(server: EditorState, keep: RebaseKeep): "rebased" | "conflict";
  markConflict(currentRevision: number): void;
  discardDraft(): void;
  ```

- [ ] **Step 1: Write the failing tests.**

```ts
// model.test.ts
it("rebaseDraft keeps segment commands and the owned spec, and takes the server revision", () => {
  const server0 = fixtureEditorState();
  let d = patchSegment(draftFromState(server0), "a", { translated_text: "mới" });
  d = { ...d, render_spec: { ...d.render_spec, subtitle_box: BOX } };
  const server1 = { ...server0, editor_revision: 5, render_spec: { ...server0.render_spec, subtitle_box: BOX } };
  const r = rebaseDraft(d, server1, { spec: true, localization: true });
  expect(r.expected_editor_revision).toBe(5);
  expect(r.commands).toEqual(d.commands);
  expect(isDirty(r)).toBe(true);
  expect(toSaveRequest(r).render_spec.subtitle_box).toEqual(BOX);
});
it("rebaseDraft takes the server spec and localization when the draft does not own them", () => {
  const server0 = fixtureEditorState();
  const d = updateAudio(draftFromState(server0), { voice_volume: 0.3 });
  const r = rebaseDraft(d, { ...server0, editor_revision: 5 }, { spec: false, localization: false });
  expect(r.render_spec.audio).toEqual(completeRenderSpec(server0.render_spec).audio);
  expect(isDirty(r)).toBe(false);
});
it("withServerReference replaces only the reference fields", () => {
  const base = fixtureEditorState().localization_settings!;
  const draft = { ...base, voice: { ...base.voice, provider: "f5", reference_artifact_id: null, reference_text: null } };
  const server = { ...base, voice: { ...base.voice, provider: "vizip", reference_asset_id: "as1", reference_artifact_id: "ar1", reference_sha256: "h", reference_text: "xin chào" } };
  const r = withServerReference(draft, server)!;
  expect(r.voice.provider).toBe("f5");
  expect([r.voice.reference_asset_id, r.voice.reference_artifact_id, r.voice.reference_sha256, r.voice.reference_text]).toEqual(["as1", "ar1", "h", "xin chào"]);
  expect(withServerReference(null, server)).toBeNull();
});
// store.test.ts — uses this file's existing fixture() helper (store.test.ts:13-41)
it("rebaseOnto moves past, present and future onto the server revision", async () => {
  const { store } = fixture();
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
  store.getState().apply((d) => patchSegment(d, "a", { translated_text: "hai" }));
  store.getState().undo();
  const server = { ...store.getState().derivedResources!.editor, editor_revision: 5 };
  expect(store.getState().rebaseOnto(server, { spec: true, localization: true })).toBe("rebased");
  const h = store.getState().history!;
  for (const d of [...h.past, h.present, ...h.future]) expect(d.expected_editor_revision).toBe(5);
  expect(store.getState().derivedResources!.editor.editor_revision).toBe(5);
  expect(store.getState().serverAhead).toBe(false);
  store.getState().redo();
  expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("hai");
});
it("rebaseOnto refuses a different active extraction", async () => {
  const { store } = fixture();
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
  const server = { ...store.getState().derivedResources!.editor, editor_revision: 5, active_extraction_id: "x2" };
  expect(store.getState().rebaseOnto(server, { spec: true, localization: true })).toBe("conflict");
  expect(store.getState().conflict).toEqual({ currentRevision: 5 });
  expect(store.getState().history!.present.expected_editor_revision).toBe(4);   // draft untouched
});
it("markConflict sets conflict and stashes the draft", async () => {
  const { store, p } = fixture();
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
  store.getState().markConflict(7);
  expect(store.getState().conflict).toEqual({ currentRevision: 7 });
  expect(p.stash).toHaveBeenLastCalledWith(store.getState().history!.present);
});
it("discardDraft clears the stash and dispose does not write it back", async () => {
  const { store, p } = fixture();
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
  store.getState().discardDraft();
  vi.mocked(p.stash).mockClear();
  store.getState().dispose();
  expect(p.clearStash).toHaveBeenCalled();
  expect(p.stash).not.toHaveBeenCalled();
  expect(isDirty(store.getState().history!.present)).toBe(false);
});
```

- [ ] **Step 2: Run** `pnpm --filter desktop test features/editor/model features/editor/store`.

  Expected: FAIL, because `rebaseDraft` and `withServerReference` are not exported and `rebaseOnto` is not a function.
- [ ] **Step 3: Implement.**

  **`rebaseDraft`** keeps `segments`, `commands` and `next_draft_seq`, and sets:

  | Field | Value |
  |---|---|
  | `base` | `server` |
  | `expected_editor_revision` | `server.editor_revision` |
  | `expected_active_extraction_id` | `server.active_extraction_id` |
  | `render_spec` | `keep.spec ? d.render_spec : completeRenderSpec(server.render_spec)` |
  | `localization_settings` | `keep.localization ? withServerReference(d.localization_settings, server.localization_settings) : server.localization_settings` |
  | `localization_dirty` | `!deepEqual(localization_settings, server.localization_settings)` |

  **`rebaseOnto`**
  - If `server.active_extraction_id !== present.expected_active_extraction_id`, call `markConflict(server.editor_revision)` and return `"conflict"`.
  - Otherwise:
    - map `past`, `present` and `future` through `rebaseDraft`, as `rebaseLayout` does;
    - set `derivedResources.editor = server` and keep `preview`;
    - set `serverAhead: false` and `layoutConflict: null`;
    - call `schedule()`.

  **`markConflict(rev)`** sets `conflict: { currentRevision: rev }` and calls `p.stash(present)`. This mirrors store.ts:275-277.

  **`discardDraft`**
  - Clears `stashTimer`.
  - Calls `p.clearStash()` and `p.clearUnsupportedStash()`.
  - Sets `history: createHistory(draftFromState(derivedResources.editor))`.
  - Sets `conflict: null`, `layoutConflict: null`, `serverAhead: false`, `unsupportedStash: null` and `fieldErrors: {}`.
- [ ] **Step 4: Run** the same command. Expected: PASS, and the existing store and model tests still pass.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor/model.ts apps/desktop/src/features/editor/store.ts tests/ui/features/editor/model.test.ts tests/ui/features/editor/store.test.ts
git commit -m "feat(editor): rebase a draft and its history onto a newer revision; real discard"
```

---

### Task 3: Owner and rebase helpers

**Why.** Two facts drive these helpers:

- **`localization_settings` is written from two places.** The setup payload sends it (video-setup-model.ts:138), and so does the editor save when `localization_dirty` is set (model.ts:576-577). The spec's "one owner per `render_spec`" rule (spec:300-305) therefore applies to it too.
- **The setup PUT also writes the extraction config.** It sets the extraction `mode` and `region` (equal to the subtitle box) and bumps the config revision (engine `services/setup.py:105-123,189-205`). So the extraction form must be rebased as well.

**Files:**
- Create: `apps/desktop/src/features/studio/save-model.ts`
- Modify: `tests/ui/features/editor/fixtures.ts`. Add `fixturePlayablePreview(state = fixtureEditorState())`, which calls `fixturePreview(state, { playback: { artifact_id: "playback", kind: "source", sha256: "a" }, geometry: <the 1920×1080 geometry from preview-components.test.tsx:114-127> })`.
- Test: `tests/ui/features/studio/save-model.test.ts`

**Interfaces:**
- Produces:
  ```ts
  export function hasPlayablePreview(p: PreviewManifest | null | undefined): boolean;   // !!p && p.playback !== null && p.geometry !== null
  export type SpecOwner = "setup" | "editor";
  export function specOwner(editorReady: boolean, preview: PreviewManifest | null | undefined): SpecOwner; // "editor" iff editorReady && hasPlayablePreview
  /** 3-way merge per top-level key: keys where `draft` differs from `oldBase` keep the draft value; the rest take `newBase`. */
  export function rebaseValue<T extends object>(draft: T, oldBase: T, newBase: T): T;
  /** Runs an editor model operation (they touch only render_spec, model.ts:456-528) on a bare spec. */
  export function specOf(fn: (d: EditorDraft) => EditorDraft): (s: DraftRenderSpec) => DraftRenderSpec;
  export type SavePart = "setup" | "reference" | "extraction" | "editor";
  export type SaveAllResult = { ok: true; referenceWaiting: boolean } | { ok: false; part: SavePart; error: unknown };
  ```

- [ ] **Step 1: Write the failing test.**

```ts
it("a manifest without playback or geometry is not a playable preview", () => {
  expect(hasPlayablePreview(fixturePreview())).toBe(false);          // fixtures.ts:52-58 default nulls
  expect(hasPlayablePreview(fixturePlayablePreview())).toBe(true);
  expect(specOwner(true, fixturePreview())).toBe("setup");
  expect(specOwner(false, fixturePlayablePreview())).toBe("setup");
  expect(specOwner(true, fixturePlayablePreview())).toBe("editor");
});
it("rebaseValue keeps the user's changed keys and takes the server for the rest", () => {
  const oldBase = formFromConfig(null); const draft = { ...oldBase, sample_fps: 3 };
  const newBase = { ...oldBase, mode: "ocr" as const, region: BOX };
  expect(rebaseValue(draft, oldBase, newBase)).toEqual({ ...newBase, sample_fps: 3 });
});
it("specOf applies an editor operation to a bare spec", () => {
  const spec = completeRenderSpec(fixtureEditorState().render_spec);
  expect(specOf((d) => updateTransform(d, { mirror: true }))(spec).transform.mirror).toBe(true);
});
```

- [ ] **Step 2: Run** `pnpm --filter desktop test save-model`. Expected: FAIL (the module is missing).
- [ ] **Step 3: Implement.**
  - `rebaseValue` compares keys with `stableJson` (video-setup-model.ts:114-118).
  - `specOf` builds `{ ...draftFromState(EMPTY_STATE), render_spec: s }` and returns `fn(draft).render_spec`. `EMPTY_STATE` is a module constant `EditorState` with no segments.
- [ ] **Step 4: Run** `pnpm --filter desktop test save-model`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/studio/save-model.ts tests/ui/features/studio/save-model.test.ts tests/ui/features/editor/fixtures.ts
git commit -m "feat(studio): owner and rebase helpers"
```

---

### Task 4: Studio store and the single Save sequence

**Files:**
- Create: `apps/desktop/src/features/studio/studio-store.ts`
- Modify: `apps/desktop/src/features/sources/video-setup-model.ts:123-129`. `setupErrors` returns `MessageKey[]` (`"studio.errors.boxRequired"`, `"studio.errors.boxTooSmall"`). `SETUP_STATUS_LABEL` (:148-156) is left alone, because `SourceCard` (P3) imports it.
- Modify: `apps/desktop/src/features/sources/extraction-form.ts:24-41`. `validateExtractionForm` returns `Record<string, MessageKey[]>` with these keys: `studio.errors.{regionRequired,regionOutside,sampleFps,mergeGap,chooseModelOcr,chooseModelAsr,installModel}`.
- Modify: `apps/desktop/src/features/editor/project-persistence.ts:46` and `features/editor/actions.ts`. Messages passed to `notify` and messages of thrown errors go through `translate("studio.…")`.
- Test: `tests/ui/features/studio/studio-store.test.ts`. Also update the model test that reads the `setupErrors` output (`tests/ui/features/sources/video-setup.test.tsx:50-56`) to expect keys.

**Interfaces:**
- Consumes:
  - from Tasks 2–3: `rebaseOnto`, `markConflict`, `discardDraft`, `rebaseValue`, `specOwner`, `specOf`, `SavePart`, `SaveAllResult`;
  - from `features/sources/api.ts`: `getSource` (:30), `getEditorState` (:56), `saveSetup` (:60), `startSource` (:64), `putSourceWorkflow` (:68), `putSourceVoiceEngine` (:73), `uploadSourceVoiceReference` (:80), `saveExtractionConfig` (:43);
  - `listModels` (`features/settings/api.ts`, `GET /models`);
  - from `video-setup-model.ts`: `draftFromServer`, `setupPayload`, `sameDraft`, `applyPreset`, `setupErrors`, `OCR_MODES` (:33);
  - from `extraction-form.ts`: `formFromConfig`, `withDefaultModels`, `sameForm`, `validateExtractionForm`;
  - from `features/editor/actions.ts`: `renderPreview`, `exportFullVideo`, `generateAllVoices`, `rebuildVoiceTrack`;
  - `translate` and `notify`.
- Produces:
  ```ts
  export interface PendingReference { file: File | null; transcript: string }
  /** One drawing target: the OCR search area is the subtitle box (see extractionValue), so there is no separate OCR target. */
  export type DrawTarget = "boxes";
  /** The extraction value that is validated, compared and saved. Its region is never edited on its own:
   *  OCR modes read inside the subtitle box (engine services/setup.py:105-123), other modes send null. */
  export function extractionValue(form: ExtractionFormValue, subtitleBox: NormRect | null): ExtractionFormValue;
  // = { ...form, region: OCR_MODES.has(form.mode) ? subtitleBox : null }
  export interface StudioState {
    status: "loading" | "ready" | "error"; error: ApiError | null;
    detail: SourceDetail | null; models: ModelState[];
    setup: { draft: SetupDraft | null; baseline: SetupDraft | null; conflict: boolean };
    extraction: { form: ExtractionFormValue | null; baseline: ExtractionFormValue | null; savedRevision: number | null;
                  serverErrors: Record<string, string[]>; conflict: number | null };
    engineEdit: VoiceEngine | null | undefined; noteEdit: string | null; reference: PendingReference;
    saving: boolean; saveFailure: { part: SavePart; message: string } | null; busy: boolean;
    ui: { stageMode: StageMode; draw: DrawTarget | null; boxKind: SetupBoxKind; selectedBoxId: string | null;
          currentMs: number; timelineVisible: boolean; follow: boolean };
    video: { jobId: string | null; busy: "preview" | "export" | "voice" | "rebuild" | null; notice: string | null; error: string | null };
    load(): Promise<void>; reloadDetail(): Promise<void>;
    owner(): SpecOwner; spec(): DraftRenderSpec; localization(): LocalizationSettings | null;
    editSpec(fn: (s: DraftRenderSpec) => DraftRenderSpec, key?: string): void;
    editLocalization(s: LocalizationSettings): void;
    setExtraction<K extends Exclude<keyof ExtractionFormValue, "region">>(k: K, v: ExtractionFormValue[K]): void;
    setEngine(e: VoiceEngine | null): Promise<void>; setNote(n: string | null): void; setReference(r: PendingReference): void;
    applyPresetValue(p: PresetValue): void;
    setUi(patch: Partial<StudioState["ui"]>): void;
    saveAll(): Promise<SaveAllResult>; discardAll(): void;
    reloadDiscarding(part: "setup" | "extraction"): Promise<void>;
    startPipeline(until: PipelineUntil): Promise<void>;
    changeMode(mode: WorkflowMode | null): Promise<void>;
    renderPreview(): Promise<void>; exportFull(): Promise<void>; generateVoice(): Promise<void>; rebuildVoiceTrack(): Promise<void>;
  }
  export function createStudioStore(deps: { api: ApiLike; projectId: string; sourceId: string;
    editor: StoreApi<EditorStoreState> }): StoreApi<StudioState>;
  /** Drafts that block Start, the AI draft actions and the stage actions. A changed AI note is NOT part of it (VideoSetupPage.tsx:493, 626). */
  export function selectDirty(s: StudioState, e: EditorStoreState): boolean;
  /** selectDirty, or a changed AI note. Drives everything about saving: the badge, Save (selectCanSave) and the leave/close guard. */
  export function selectUnsaved(s: StudioState, e: EditorStoreState): boolean;
  export function selectConflict(s: StudioState, e: EditorStoreState): boolean;
  export function selectCanSave(s: StudioState, e: EditorStoreState): boolean;
  ```

- [ ] **Step 1: Write the failing tests.**

  Setup for these tests:
  - Use `createMockApi()`, the editor fixtures, and a real `createEditorStore` built on `createEditorPersistence(api, "p1", "s1", memoryStorage)`.
  - `loadStudio(api)` creates both stores, awaits `editor.load()` and `studio.load()`, and returns `{ studio, editor }`.
  - `baseApi({ editor, preview, detail, models })` mocks `GET /sources/s1`, `GET /sources/s1/editor`, `GET /sources/s1/preview` and `GET /models` (`{ models }`). `detail` defaults to `fx.sourceDetail()`, whose `extraction_config` is `null`; `models` defaults to `[]`. `fx.model()` is an installed default OCR model (`rapidocr-v1`). Re-registering a route with `api.on` inside a reply changes what later GETs return; the tests use that to model the server after a write.
  - `loadStudio(api, { storage })` takes an optional `Storage` (default `memoryStorage()`) for the editor persistence.
  - `memoryStorage()` is a `Map`-backed `Storage`. `extractionConfig(over)` returns a full `ExtractionConfig` (`revision 1`, `mode "ocr"`, `region null`, `sample_fps 2`, `ocr_merge_gap_ms 750`, `asr_model_id null`, `ocr_model_id null`, `source_hash null`) merged with `over`.
  - `BOX` is a valid `NormalizedRect`, such as `{ x: 0.1, y: 0.8, width: 0.8, height: 0.1 }`. Types come from `@/lib/api/types` (`SetupPut`, `EditorSaveRequest`); `draftStorageKey` comes from `features/editor/project-persistence.ts:22`.
  - Every test below must fail against a missing or stubbed store. None is comment-only.

```ts
it("saves a subtitle box and a subtitle line in one editor PUT, without a conflict, once the preview plays", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
    .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { studio, editor } = await loadStudio(api);
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/editor"]);
  const body = writes[0].body as EditorSaveRequest;
  expect(body.render_spec.subtitle_box).toEqual(BOX);
  expect(body.commands).toEqual([expect.objectContaining({ op: "patch", id: "a", translated_text: "Xin chào" })]);
  expect(editor.getState().conflict).toBeNull();
});
it("before the preview plays, setup carries the box and the editor PUT follows on the new revision without overwriting it", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state) });
  api.on("PUT", "/sources/s1/setup", (b) => {
    const body = b as SetupPut;
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings });
    return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
  }).on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 6, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { studio, editor } = await loadStudio(api);
  expect(studio.getState().owner()).toBe("setup");
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/setup", "PUT /sources/s1/editor"]);
  const body = writes[1].body as EditorSaveRequest;
  expect(body.expected_editor_revision).toBe(5);
  expect(body.render_spec.subtitle_box).toEqual(BOX);
});
it("uploads a reference voice and saves a segment edit on the revision the upload returned", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const L5 = { ...state.localization_settings!, voice: { ...state.localization_settings!.voice, reference_artifact_id: "ref-5" } };
  const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
  api.on("POST", "/sources/s1/voice-reference", () => {
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, localization_settings: L5 });
    return { editor_revision: 5, localization_settings: L5 };
  }).on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 6, localization_settings: L5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { studio, editor } = await loadStudio(api);
  studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "xin chào" });
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["POST /sources/s1/voice-reference", "PUT /sources/s1/editor"]);
  expect((writes[0].body as FormData).get("expected_editor_revision")).toBe("4");
  const put = writes[1].body as EditorSaveRequest;
  expect(put.expected_editor_revision).toBe(5);
  expect(put.localization_settings?.voice.reference_artifact_id ?? "ref-5").toBe("ref-5");  // absent, or L5's id — never the old one
  expect(studio.getState().reference).toEqual({ file: null, transcript: "" });
});
it("rebases the extraction form after setup wrote the config, keeping the user's fps", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const detail = fx.sourceDetail({ extraction_config: null });
  const api = baseApi({ editor: state, preview: fixturePreview(state), detail, models: [fx.model()] });
  api.on("PUT", "/sources/s1/setup", (b) => {
    const body = b as SetupPut;
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
    api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: BOX }) }));
    return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
  }).on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 2 }));
  const { studio } = await loadStudio(api);
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  studio.getState().setExtraction("sample_fps", 3);
  await expect(studio.getState().saveAll()).resolves.toMatchObject({ ok: true });
  const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/extraction-config")!;
  expect(put.body).toMatchObject({ expected_revision: 1, region: BOX, sample_fps: 3 });
});
it("setup owner: moving the subtitle box moves the OCR area through the setup PUT alone", async () => {
  const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
  const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
  const config = (revision: number, region: typeof OLD) => extractionConfig({ revision, mode: "ocr", region, ocr_model_id: "rapidocr-v1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ extraction_config: config(1, OLD) }), models: [fx.model()] });
  api.on("PUT", "/sources/s1/setup", (b) => {
    const body = b as SetupPut;   // the engine sets config.region = subtitle_box for OCR modes (services/setup.py:105-123, 189-205)
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
    api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: config(2, body.render_spec.subtitle_box!) }));
    return { editor_revision: 5, extraction_config_revision: 2, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
  });
  const { studio, editor } = await loadStudio(api);
  expect(studio.getState().owner()).toBe("setup");
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  expect(extractionValue(studio.getState().extraction.form!, studio.getState().spec().subtitle_box ?? null).region).toEqual(BOX);
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/setup"]);   // no second, competing region write
  const body = writes[0].body as SetupPut;
  expect(body.render_spec.subtitle_box).toEqual(BOX);
  expect(body.extraction_mode).toBe("ocr");
  expect(body.extraction_region ?? null).toBeNull();                                          // the engine derives it; never a mismatching value
  expect(studio.getState().extraction.savedRevision).toBe(2);
  expect(studio.getState().extraction.baseline?.region).toEqual(BOX);
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
});
it("editor owner: moving the subtitle box writes the OCR area and the box in the same Save, and undo takes both back", async () => {
  const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
  const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
  const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
    detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OLD, ocr_model_id: "rapidocr-v1" }) }) })
    .on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 2 }))
    .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { studio, editor } = await loadStudio(api);
  expect(studio.getState().owner()).toBe("editor");
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }), "gesture:boxes");
  expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
  editor.getState().undo();
  expect(extractionValue(studio.getState().extraction.form!, studio.getState().spec().subtitle_box ?? null).region).toEqual(OLD);
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);                   // box and OCR area went back together
  editor.getState().redo();
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/extraction-config", "PUT /sources/s1/editor"]);
  expect(writes[0].body).toMatchObject({ expected_revision: 1, mode: "ocr", region: BOX });
  expect((writes[1].body as EditorSaveRequest).render_spec.subtitle_box).toEqual(BOX);
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
});
it("stops at the first failure and names the part", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state) })
    .fail("PUT", "/sources/s1/setup", { status: 409, code: "REVISION_CONFLICT" });
  const { studio, editor } = await loadStudio(api);
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "setup" });
  expect(api.calls.filter((c) => c.method !== "GET").map((c) => c.path)).toEqual(["/sources/s1/setup"]);
  expect(studio.getState().setup.conflict).toBe(true);
  expect(studio.getState().saveFailure?.part).toBe("setup");
});
it("stops with an editor conflict when the server moved past our own write", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state) });
  api.on("PUT", "/sources/s1/setup", (b) => {
    const body = b as SetupPut;
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 6 });           // someone else wrote rev 6
    return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
  });
  const { studio, editor } = await loadStudio(api);
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "editor" });
  expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/editor")).toBe(false);
  expect(editor.getState().conflict?.currentRevision).toBe(6);
  expect(editor.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("Xin chào");
});
it("saves everything but a reference clip that still has no transcript", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
    .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { studio, editor } = await loadStudio(api);
  studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "" });
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: true });
  expect(api.calls.some((c) => c.path === "/sources/s1/voice-reference")).toBe(false);
  expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
});
it("runs one save sequence when saveAll is called twice", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
  const put = api.defer("PUT", "/sources/s1/editor");
  const { studio, editor } = await loadStudio(api);
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  const first = studio.getState().saveAll();
  const second = studio.getState().saveAll();
  await waitFor(() => expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(1));
  put.resolve({ state: { ...state, editor_revision: 5 }, id_map: {} });
  const [a, b] = await Promise.all([first, second]);
  expect(a).toEqual(b);
  expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(1);
});
it("is not dirty for a video without an extraction config, but can save it once the form is valid", async () => {
  const boxed = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const state = { ...boxed, render_spec: { ...boxed.render_spec, subtitle_box: BOX } };   // OCR reads inside this box
  const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePlayablePreview(state), detail: fx.sourceDetail({ extraction_config: null }), models: [fx.model()] }));
  expect(selectDirty(studio.getState(), editor.getState())).toBe(false);   // ExtractionSetupPage.tsx:95 counted savedRevision===null as dirty
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);
  const empty = await loadStudio(baseApi({ editor: boxed, preview: fixturePlayablePreview(boxed), detail: fx.sourceDetail({ extraction_config: null }) }));
  expect(selectCanSave(empty.studio.getState(), empty.editor.getState())).toBe(false);   // no box and no OCR model: nothing valid to create
});
it("derives the OCR search area from the subtitle box; a stored area that differs is not a change", async () => {
  const OTHER = { x: 0.2, y: 0.1, width: 0.5, height: 0.1 };
  const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX } };
  const detail = fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OTHER, ocr_model_id: "rapidocr-v1" }) });
  const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePlayablePreview(state), detail, models: [fx.model()] }));
  const s = studio.getState();
  expect(extractionValue(s.extraction.form!, s.spec().subtitle_box ?? null).region).toEqual(BOX);
  expect(extractionValue({ ...s.extraction.form!, mode: "asr" }, BOX).region).toBeNull();
  expect(selectUnsaved(s, editor.getState())).toBe(false);
});
it("discardAll drops setup, extraction, engine, note, reference and editor drafts and clears the stash", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const storage = memoryStorage();
  const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePreview(state) }), { storage });
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  studio.getState().setExtraction("sample_fps", 3);
  studio.getState().setEngine("kokoro");
  studio.getState().setNote("x");
  studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "a" });
  editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
  studio.getState().discardAll();
  const s = studio.getState();
  expect(selectDirty(s, editor.getState())).toBe(false);
  expect(selectUnsaved(s, editor.getState())).toBe(false);
  expect([s.engineEdit, s.noteEdit, s.reference]).toEqual([undefined, null, { file: null, transcript: "" }]);
  expect(storage.getItem(draftStorageKey("s1"))).toBeNull();
});
it("keeps an unsaved setup draft when the detail reloads and follows the server when clean", async () => {   // VideoSetupPage.tsx:479-485
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state) });
  const { studio } = await loadStudio(api);
  api.on("GET", "/sources/s1", fx.sourceDetail({ source: { title: "Renamed" } }));
  await studio.getState().reloadDetail();
  expect(studio.getState().setup.draft).toEqual(studio.getState().setup.baseline);       // clean → follows
  studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
  await studio.getState().reloadDetail();
  expect(studio.getState().spec().subtitle_box).toEqual(BOX);                            // dirty → kept
});
it("starts the pipeline with the expected revisions after saving a changed note", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ extraction_config: null, workflow_mode: "ai_review" }) })
    .on("PUT", "/sources/s1/workflow", (b) => b)
    .on("POST", "/sources/s1/start", { started: true });
  const { studio } = await loadStudio(api);
  studio.getState().setNote("x");
  await studio.getState().startPipeline("preview_rendered");
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow", "POST /sources/s1/start"]);
  expect(writes[0].body).toEqual({ mode: "ai_review", note: "x" });
  expect(writes[1].body).toEqual({ expected_editor_revision: 4, expected_extraction_config_revision: null, until: "preview_rendered" });
});
it("a note-only edit is unsaved and saveable, and Save writes only the note, without blocking Start", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });   // no subtitle box, no extraction config, no models
  const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ workflow_mode: "ai_review", workflow_note: null }) });
  api.on("PUT", "/sources/s1/workflow", (b) => {
    api.on("GET", "/sources/s1", fx.sourceDetail({ workflow_mode: "ai_review", workflow_note: "giữ tên riêng" }));
    return { mode: "ai_review", effective_mode: "ai_review", note: (b as { note: string }).note };
  });
  const { studio, editor } = await loadStudio(api);
  expect(selectCanSave(studio.getState(), editor.getState())).toBe(false);     // nothing to save yet
  studio.getState().setNote("giữ tên riêng");
  expect(selectDirty(studio.getState(), editor.getState())).toBe(false);       // Start/AI draft gates unchanged (VideoSetupPage.tsx:493)
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(true);      // badge and guard
  expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);      // untouched setup/extraction errors do not block it
  await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow"]);   // no editor sync, no extraction write
  expect(writes[0].body).toEqual({ mode: "ai_review", note: "giữ tên riêng" });
  expect(studio.getState().noteEdit).toBeNull();
  expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  expect(editor.getState().conflict).toBeNull();
});
it("in ai_auto a voice-engine change is saved at once, as today", async () => {   // VideoSetupPage.tsx:566-570
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ workflow_mode: "ai_auto", effective_workflow_mode: "ai_auto" }) })
    .on("PUT", "/sources/s1/voice-engine", (b) => b);
  const { studio, editor } = await loadStudio(api);
  await studio.getState().setEngine("kokoro");
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine")?.body).toMatchObject({ voice_engine: "kokoro" });
  expect(studio.getState().engineEdit).toBeUndefined();
  expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
});
```

- [ ] **Step 2: Run** `pnpm --filter desktop test studio-store`. Expected: FAIL (the module is missing).
- [ ] **Step 3: Implement `createStudioStore`.**

  **Loading and adoption.**
  - `load()` fetches `getSource` and `listModels` in parallel.
  - The store subscribes to `editor`. `adopt()` runs whenever `derivedResources.editor` or `detail` changes. It follows VideoSetupPage.tsx:479-485 and ExtractionSetupPage.tsx:61-71:
    - the new setup baseline is `draftFromServer(editorState, detail)`;
    - the new extraction baseline is `withDefaultModels(formFromConfig(detail.extraction_config ?? null), models)`, and `savedRevision` is `detail.extraction_config?.revision ?? null`;
    - a slice whose draft equals its old baseline follows the new baseline; a dirty slice keeps its draft.

  **Owner adapter.**
  - `owner()` returns `specOwner(editor.status === "ready", editor.derivedResources?.preview)`.
  - When the owner is `"editor"`:
    - `editSpec(fn, key)` calls `editor.apply((d) => ({ ...d, render_spec: fn(d.render_spec) }), key)`;
    - `editLocalization(s)` calls `editor.apply((d) => setLocalization(d, s))`.
  - When the owner is `"setup"`, both write to `setup.draft`.
  - The extraction mode has a single control, in the Subtitles panel:
    - the setup draft's `extraction_mode` is never edited directly;
    - every setup payload is built as `setupPayload({ ...setup.draft, extraction_mode: form.mode }, editorState, detail)`;
    - `applyPresetValue(p)` runs `applyPreset({ render_spec: spec(), localization_settings: localization(), extraction_mode: form.mode }, p)`, then writes the result through `editSpec`, `editLocalization` and `setExtraction("mode", …)`.
  - **The OCR search area has one source: the subtitle box.** The engine already treats them as one ("The subtitle box is the OCR region", services/setup.py:105-123): every setup PUT rewrites `config.region` to the box and rejects a different `extraction_region`.
    - `extraction.form.region` is never edited: `setExtraction` does not accept `"region"`, and there is no separate OCR drawing target.
    - Everything that reads the extraction value uses `extractionValue(form, spec().subtitle_box)`: validation, the change check and the PUT body. So whichever owner holds the box (setup draft before the preview plays, editor draft after) also holds the OCR area, and the editor's undo/redo moves both.
    - The change check compares `extractionValue(form, spec().subtitle_box)` with `extractionValue(baseline, serverBox)`, where `serverBox = editor.derivedResources.editor.render_spec.subtitle_box`. A stored area that already differs from the box (drawn on the old Extraction tab) therefore does not make a freshly opened video dirty; the next extraction write replaces it with the box.
    - The setup payload keeps leaving `extraction_region` out, so the engine derives it.

  **`saveAll()`.** If a sequence is already in flight, return it. Otherwise set `saving` and run these steps in order:

  1. **setup.**
     - If `owner() === "setup"` and `!sameDraft(setup.draft, setup.baseline)`, call `saveSetup(...)` and adopt the response into the setup draft and baseline (VideoSetupPage.tsx:519-522).
     - For any owner: if `engineEdit !== undefined && engineEdit !== detail.voice_engine`, call `putSourceVoiceEngine`, then reset `engineEdit`. This was part of Save setup (VideoSetupPage.tsx:524-527).
     - If the note changed (`noteEdit !== null && noteEdit !== (detail.workflow_note ?? "")`), call `putSourceWorkflow(api, p, s, { mode: detail.workflow_mode, note: noteEdit || null })` and set `noteEdit = null`. Today the note is written only by Start or a mode change (VideoSetupPage.tsx:541, 553). Save now writes it too, so the new leave guard never drops a typed note.
  2. **reference.** If `reference.file && reference.transcript.trim()`, call `uploadSourceVoiceReference(api, p, s, currentEditorRevision, file, transcript)` and reset `reference`. A file without a transcript is skipped, and the result gets `referenceWaiting: true`.
  3. **sync.** Runs after a committed setup PUT (step 1) or reference upload (step 2), the two writes that return a new `editor_revision`. The note and voice-engine PUTs leave the editor revision alone (engine api/routes/workflow.py:46-82), so a Save that wrote only those skips this step.
     - Fetch `server = await getEditorState(...)`.
     - If `server.editor_revision` is not the revision our last write returned, call `editor.markConflict(server.editor_revision)` and return `{ ok: false, part: "editor" }`.
     - Otherwise:
       - call `editor.rebaseOnto(server, { spec: owner === "editor", localization: owner === "editor" })`; if it returns `"conflict"`, the result has `part: "editor"`;
       - call `reloadDetail()`;
       - rebase the setup baseline from `draftFromServer(server, detail)`;
       - rebase the extraction form with `rebaseValue(form, oldBaseline, newBaseline)` and the new `savedRevision`.
  4. **extraction.** Let `value = extractionValue(form, spec().subtitle_box)`. Runs if the extraction value changed (the check above) `|| savedRevision === null`, and only when `validateExtractionForm(value, models)` reports no errors. It runs before the editor PUT, so when the editor owns the box a moved box and its OCR area are written in the same Save; if the editor PUT then fails, the editor draft stays dirty and the next Save writes both again.
     - Call `saveExtractionConfig(api, p, s, savedRevision, value)`. On success, adopt the response as the form, the baseline and `savedRevision`.
     - On `REVISION_CONFLICT`, set `extraction.conflict` (ExtractionSetupPage.tsx:111-116).
     - On a 422 with field errors, set `serverErrors` and strip the `body.` prefix (:35-37).
  5. **editor.** If `isDirty(editor.history.present)`, call `editor.save()`. A `conflict` or `invalid` outcome returns `{ ok: false, part: "editor" }`.

  The first failure stops the sequence. It sets `saveFailure: { part, message }`, where `message` is the error message or `translate("studio.save.conflict")`.

  The sequence ends with:
  - `reloadDetail()` and `editor.refreshResources()`;
  - one toast: `notify(translate("studio.save.saved"))`, or `notify(translate("studio.save.referenceWaiting"), "warning")` when a clip was skipped.

  **Selectors.**
  - `selectDirty` is true when any of these holds:
    - `owner === "setup" && !sameDraft(setup)`;
    - the voice engine changed;
    - `reference.file !== null`;
    - the extraction value changed (derived region, see the owner adapter);
    - `isDirty(editor.present)`.
  - The note is deliberately **not** part of `selectDirty`, so Start stays enabled with a typed note, as today (VideoSetupPage.tsx:493, 626); `startPipeline` writes the note itself.
  - `selectUnsaved` = `selectDirty || noteChanged`, where `noteChanged = noteEdit !== null && noteEdit !== (detail.workflow_note ?? "")`. It is the one "is there something to save" signal: the top-bar badge, `selectCanSave` and the leave/close guard all use it. `selectDirty` stays for the gates that must ignore a note: the primary action's `dirty` input (rule 1), Start, the AI draft actions and the stage actions.
  - `setEngine(e)`: when `detail.effective_workflow_mode === "ai_auto"`, it saves at once, as today (VideoSetupPage.tsx:566-570): `putSourceVoiceEngine(…, e)`, then `reloadDetail()`, leaving `engineEdit` undefined. AI auto has no Save step for it. In the other modes it only sets `engineEdit`.
  - `selectConflict` is true when any of these is set: `setup.conflict`, `extraction.conflict !== null`, `editor.conflict`, `editor.layoutConflict`, `editor.unsupportedStash`.
  - `selectCanSave` is true when all of these hold:
    - not saving, and `!selectConflict`;
    - `selectUnsaved`, or `savedRevision === null` with a valid extraction value (Save then creates the config);
    - the setup draft is unchanged or `setupErrors` is empty. An untouched new video without a box can still save a note or a subtitle edit; today's Save setup also needed a changed draft (VideoSetupPage.tsx:287);
    - the extraction value is unchanged or has no client errors. An untouched, invalid form is skipped by step 4 and does not block the rest.

  **Other actions.**
  - `startPipeline(until)` saves a changed note with `putSourceWorkflow`. It then calls `startSource(...)` with `expected_editor_revision` and `expected_extraction_config_revision`, followed by `reloadDetail()`. It notifies with the started copy (VideoSetupPage.tsx:540-551).
  - `changeMode(m)` follows VideoSetupPage.tsx:552-556.
  - `reloadDiscarding("setup")` follows VideoSetupPage.tsx:562-565; `"extraction"` follows ExtractionSetupPage.tsx:153.

  **Video actions.**
  - They wrap the four `actions.ts` calls, pass the `editor` store, and set `video.jobId`.
  - When the job ends, they call `editor.refreshResources()` (ApproximationNotice.tsx:25-46).
  - A stale voice track with `engine_changed` uses `generateAllVoices` (ApproximationNotice.tsx:67).
- [ ] **Step 4: Run** `pnpm --filter desktop test studio-store video-setup`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/studio apps/desktop/src/features/sources/video-setup-model.ts apps/desktop/src/features/sources/extraction-form.ts apps/desktop/src/features/editor apps/desktop/src/i18n tests/ui/features/studio tests/ui/features/sources/video-setup.test.tsx
git commit -m "feat(studio): studio store with ordered save and rebase"
```

---

### Task 5: Studio shell (route, paths, crumbs, top bar skeleton, rail, shortcuts)

**Files:**
- Modify: `apps/desktop/src/app/paths.ts:1-14`
- Modify: `projectChildRoutes()` in `apps/desktop/src/app/router.tsx` (P1 already sets `handle={{ focus: true }}` on `sources/:sourceId`). Restructure the `sources/:sourceId` route so the studio index does not render inside SourceLayout's tabs:
  ```tsx
  <Route path="sources/:sourceId" handle={{ focus: true }}>
    <Route index element={<StudioRoute />} />
    <Route element={<SourceLayout />}>{/* setup, extraction, editor, logs — unchanged until Task 15 */}</Route>
  </Route>
  ```
- Create: `features/studio/{StudioRoute,StudioContext,Studio,StudioCrumbs,TopBar,Rail}.tsx` and `features/studio/use-studio-shortcuts.ts`
- Modify: `i18n/vi.ts` and `i18n/en.ts` (`studio.loading`, `studio.topbar.*`, `studio.rail.*`)
- Test: `tests/ui/features/studio/support.tsx`, `tests/ui/features/studio/studio-shell.test.tsx`

**Interfaces:**
- Consumes:
  - from P1: `IconButton`, `Toolbar`, `StatusBadge`, `Icons`, `useT`, `useFocusMode`, `renderApp` (with `locale` and `native`), and `NavigationSlot` / `BreadcrumbSlot`. P1's AppShell keeps both slots.
  - P1 extras that are already on the branch (components/app/IconButton.tsx, components/ui/slider.tsx), used by every later task:
    ```ts
    // IconButton: `tooltip` adds already-translated detail under the label in the tooltip (e.g. why Save or Start is disabled).
    // The accessible name stays `label`; `tooltip` never changes it, so tests keep querying getByRole("button", { name: <label> }).
    type IconButtonProps = { icon: LucideIcon; label: MessageKey | string; variant?: "ghost" | "outline" | "default";
      size?: "sm" | "md"; pressed?: boolean; shortcut?: string; tooltip?: ReactNode } & ButtonProps;
    // Slider (Radix): role="slider" sits on each thumb, so the root's `aria-label` / `aria-labelledby` is copied onto every thumb.
    // Always pass one; tests then query getByRole("slider", { name: <that label> }) (Task 7 speed, Task 10 volumes).
    function Slider(props: ComponentProps<typeof SliderPrimitive.Root>): JSX.Element;
    ```
  - `useCurrentProject` (project-store.ts:41) and `getBatch` (`features/jobs/api.ts`, `GET /batches/:id`).
  - `useApi`, `useGeneration` and `useEditorEvents`.
  - `createEditorStore` + `createEditorPersistence`, as in EditorPage.tsx:67-74.
  - `createStudioStore` (Task 4).
- Produces:
  ```ts
  // app/paths.ts
  export type StudioPanel = "regions" | "text" | "subtitles" | "audio" | "ai" | "logs";
  export const STUDIO_PANELS: readonly StudioPanel[];   // in that order
  export function parsePanel(v: string | null): StudioPanel | null;
  paths.source(projectId: string, sourceId: string, panel?: StudioPanel): string;
  // StudioContext.tsx
  export interface StudioContextValue { api: ApiLike; projectId: string; sourceId: string;
    studio: StoreApi<StudioState>; editor: StoreApi<EditorStoreState>;
    player: RefObject<VideoCanvasHandle | null>; panel: StudioPanel; setPanel(p: StudioPanel): void }
  export function useStudioContext(): StudioContextValue;
  export function useStudio<T>(sel: (s: StudioState) => T): T;
  export function useEditorState<T>(sel: (s: EditorStoreState) => T): T;
  // Studio.tsx
  export function Studio(props: { api: ApiLike; projectId: string; sourceId: string; events: EditorEventSource }): JSX.Element;
  // tests/ui/features/studio/support.tsx
  export function studioApi(o?: { setupStatus?: SetupStatus; preview?: "none" | "playable"; editor?: Partial<EditorState>;
    detail?: DeepPartial<SourceDetail> }): MockApi;
  export function renderStudio(o: { api: MockApi; panel?: StudioPanel; locale?: Locale; native?: NativeBridge }): ReturnType<typeof renderApp>;
  ```
- The default panel, when `?panel` is missing or invalid, is `"regions"`.
- `paths.source` encodes each id with `encodeURIComponent`, as the other paths do.
- **Crumbs.** `StudioCrumbs` portals its parts into the shell top bar. The shell shows the project crumb.
  - The back link goes into `NavigationSlot` and is marked with the class `breadcrumb-parent`. That marker class is what makes the shell hide its own back link (P1 keeps `group-has-[.breadcrumb-parent]`; see "Needed from P1").
  - The batch link and the video title go into `BreadcrumbSlot`.
  - This keeps today's mechanism (SourceLayout.tsx:43-49), so the breadcrumb is not duplicated.
- **Studio top bar.** It holds the save-state badge, undo/redo/save, `⋯` and the primary action.
- **English copy:**

  | Key | English |
  |---|---|
  | `studio.rail.regions` | "Regions & masks" |
  | `studio.rail.text` | "Text style" |
  | `studio.rail.subtitles` | "Subtitles" |
  | `studio.rail.audio` | "Audio & voice" |
  | `studio.rail.ai` | "AI" |
  | `studio.rail.logs` | "Logs" |
  | `studio.rail.label` | "Studio panels" |
  | `studio.topbar.backToProject` | "Back to project" |
  | `studio.topbar.backToBatch` | "Back to batch" |
  | `studio.topbar.saved` | "Saved" |
  | `studio.topbar.unsaved` | "Unsaved changes" |
  | `studio.topbar.saving` | "Saving…" |
  | `studio.topbar.undo` | "Undo" |
  | `studio.topbar.redo` | "Redo" |
  | `studio.topbar.save` | "Save" |
  | `studio.topbar.more` | "More actions" |

- **Vietnamese copy** (used by the Task 15 test):

  | Key | Vietnamese |
  |---|---|
  | `studio.rail.regions` | "Vùng & che" |
  | `studio.rail.text` | "Kiểu chữ" |
  | `studio.rail.subtitles` | "Phụ đề" |
  | `studio.rail.audio` | "Âm thanh & giọng" |
  | `studio.rail.ai` | "AI" |
  | `studio.rail.logs` | "Nhật ký" |
  | `studio.topbar.save` | "Lưu" |

- [ ] **Step 1: Write the failing tests.**

```ts
it("opens the studio at the source route in focus mode with the selected panel", async () => {
  const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
  expect(await screen.findByRole("button", { name: "Subtitles" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("complementary")).toBeNull();                         // P1 focus mode renders no <aside>
  await user.click(screen.getByRole("button", { name: "Audio & voice" }));
  expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
});
it("switches panels with 1–6 and keeps the editor draft", async () => {
  const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
  const field = await screen.findByLabelText("Translated text");
  fireEvent.change(field, { target: { value: "Bản nháp" } });
  (document.activeElement as HTMLElement | null)?.blur();
  await user.keyboard("4");
  expect(screen.getByRole("button", { name: "Audio & voice" })).toHaveAttribute("aria-pressed", "true");
  expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
  await user.keyboard("3");
  expect(await screen.findByLabelText("Translated text")).toHaveValue("Bản nháp");
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
});
it("does not switch panels when 1–6 is typed in a text field", async () => {
  const { user } = renderStudio({ api: studioApi(), panel: "subtitles" });
  const field = await screen.findByLabelText("Translated text");
  await user.click(field);
  await user.keyboard("4");
  expect((field as HTMLTextAreaElement).value.endsWith("4")).toBe(true);
  expect(screen.getByRole("button", { name: "Subtitles" })).toHaveAttribute("aria-pressed", "true");
});
it("shows project, batch and video in one breadcrumb and goes back to the batch", async () => {
  const api = studioApi({ detail: { source: { batch_id: "b1", title: "Clip 1" } } })
    .on("GET", "/batches/b1", fx.batchView({ batch: { id: "b1", name: "Batch A" } }));
  const { user, location } = renderStudio({ api });
  const crumbs = within(await screen.findByRole("navigation", { name: "Breadcrumb" }));
  expect(await crumbs.findByText("Batch A")).toBeInTheDocument();
  expect(crumbs.getByText("Clip 1")).toBeInTheDocument();
  expect(crumbs.getByRole("link", { name: "Alpha" })).toBeInTheDocument();          // fx.project() name
  expect(screen.getAllByRole("link", { name: /Back to batch/ })).toHaveLength(1);
  await user.click(screen.getByRole("link", { name: /Back to batch/ }));
  expect(location()).toBe("/projects/p1/batches/b1");
});
it("undo and redo follow the editor history and the badge returns to Saved", async () => {
  const { user } = renderStudio({ api: studioApi(), panel: "subtitles" });
  const field = await screen.findByLabelText("Translated text");
  const before = (field as HTMLTextAreaElement).value;
  const undo = screen.getByRole("button", { name: "Undo" });
  const redo = screen.getByRole("button", { name: "Redo" });
  expect(undo).toBeDisabled(); expect(redo).toBeDisabled();
  fireEvent.change(field, { target: { value: "Đổi" } });
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  await user.click(undo);
  expect(screen.getByLabelText("Translated text")).toHaveValue(before);
  expect(screen.getByText("Saved")).toBeInTheDocument();
  expect(redo).toBeEnabled();
  await user.click(redo);
  expect(screen.getByLabelText("Translated text")).toHaveValue("Đổi");
});
it("paths.source builds the studio URL", () => {
  expect(paths.source("p 1", "s/1")).toBe("/projects/p%201/sources/s%2F1");
  expect(paths.source("p1", "s1", "ai")).toBe("/projects/p1/sources/s1?panel=ai");
});
```

  `studioApi` mocks the same endpoints as `routeApi` (video-setup.test.tsx:177-184), plus:
  - `GET /sources/s1/preview` (`fixturePreview` / `fixturePlayablePreview`);
  - `GET /models` (`{ models: [] }`) and `GET /presets` (`[]`);
  - the providers, workflow and voice-engines settings endpoints, with the same paths and replies `video-setup-modes.test.tsx` uses today;
  - the AI-run list, returning `[]`.
- [ ] **Step 2: Run** `pnpm --filter desktop test studio-shell`.

  Expected: FAIL with `paths.source is not a function`, and no "Subtitles" button is found.
- [ ] **Step 3: Implement.**

  **`StudioRoute`** reads `projectId`/`sourceId`, `useApi()`, `useGeneration()` and `useEditorEvents()`. It renders `<Studio key={\`${generation}:${projectId}:${sourceId}\`} …/>`. This keying comes from EditorPage.tsx:44-48 and replaces SourceLayout's remount (SourceLayout.tsx:23-28).

  **`Studio`**
  - Creates both stores in `useMemo([api, projectId, sourceId])`, loads them, subscribes to `events` (the editor's `onJobEvent`), and disposes them on unmount, as EditorPage.tsx:138-147 does.
  - Reloads on terminal job events for this source (VideoSetupPage.tsx:473-478).
  - Re-reads the source every 3 s while `workflow_status === "ai_running"` (EditorPage.tsx:94-98), and calls `editor.refreshResources()` when that lock clears (EditorPage.tsx:101-105).
  - Keeps the panel in `?panel=`, written with `useSearchParams` and `replace: true`.
  - In this task the stage/timeline column holds placeholder slots.
  - While loading it shows a `role="status"` with `studio.loading`. On a load error it shows `ErrorBanner` with a retry that reloads both stores.

  **`Rail`**
  - A `Toolbar` of six `IconButton`s, with `pressed={panel === p}` and `shortcut={String(i + 1)}`.
  - Icons, in order: `Icons.region`, `Icons.textStyle`, `Icons.subtitles`, `Icons.audio`, `Icons.ai`, `Icons.logs`. Logs is pinned to the bottom with `mt-auto`.

  **`useStudioShortcuts`**
  - Ignores events whose target is `input`, `textarea`, `select` or `[contenteditable]`, and digits pressed with a modifier.
  - Keeps the EditorPage key map. Save calls `studio.saveAll()`.

  **Undo/redo** call `editor.undo()` / `editor.redo()`. Each is disabled when there is no past/future, or while saving (EditorPage.tsx:331-332).

  **The badge** is a `StatusBadge` showing saving, unsaved (`selectUnsaved`, so a typed AI note counts) or saved.

  **Save** is an `IconButton` (`Icons.save`, label `studio.topbar.save`, `shortcut="Mod+S"`), disabled unless `selectCanSave`. Its `tooltip` names what blocks it (a conflict, or the first setup/extraction error) when disabled for a reason other than "nothing to save".

  **Lint.** Remove nothing from `LEGACY_UNTRANSLATED`; these files are new.
- [ ] **Step 4: Run** `pnpm --filter desktop test studio-shell`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/app/paths.ts apps/desktop/src/app/router.tsx apps/desktop/src/features/studio apps/desktop/src/i18n apps/desktop/src/components/app/icons.ts tests/ui/features/studio
git commit -m "feat(studio): route, crumbs, rail, panel URL and shortcuts"
```

---

### Task 6: Stage, timeline, stage actions, and the shared frame and progress primitives

**Files:**
- Create: `features/studio/{Stage,StageRegionEditor,StageActions,Timeline}.tsx`
- Modify: `features/editor/SubtitleTimeline.tsx`. Restyle it with utilities and `t()`; the props stay as they are (SubtitleTimeline.tsx:47-52).
- Modify: `features/editor/preview/VideoCanvas.tsx`. Its `aria-label`s become `studio.stage.*` keys with the same English copy: "Video preview", "Vietnamese voice", "Background audio", "Original vocals".
- Modify: `lib/ui/FramePicker.tsx`, `lib/ui/RegionEditor.tsx` and `lib/ui/JobProgress.tsx` (all P2-owned). Restyle each with utilities and translate its strings under `common.p2*`, appended at the end of `common`:

  | File | Key (`common.p2.*`, one nested `p2` group at the end of `common`) | English | Vietnamese |
  |---|---|---|---|
  | FramePicker.tsx:29-30 | `frameTime` (label text and the range's `aria-label`) | "Frame time" | "Thời điểm khung hình" |
  | FramePicker.tsx:32 | `frameHelp` | "Choose a frame with visible subtitles to position the boxes. This changes the preview frame only." | "Chọn khung hình có phụ đề để đặt các khung. Việc này chỉ đổi khung hình xem trước." |
  | FramePicker.tsx:33-34 | `frameShape` | "Frame shape" | "Tỉ lệ khung hình" |
  | RegionEditor.tsx:64 | `maxAreas` | "At most {n} areas" | "Tối đa {n} vùng" |
  | RegionEditor.tsx:79 | `regionTooSmall` | "Region too small" | "Vùng quá nhỏ" |
  | JobProgress.tsx:29 | `waitingProgress` | "Waiting for progress" | "Đang chờ tiến độ" |

  Keep the `region-surface` test id and every prop. These components are also used by P3 screens (PresetEditor, ModelsSection, ModelOnboarding, SourceCard), and their call sites do not change.
- Modify: `apps/desktop/eslint.config.js`. Remove these from `LEGACY_UNTRANSLATED`:
  - `src/lib/ui/{FramePicker,RegionEditor,JobProgress}.tsx`;
  - `src/features/editor/SubtitleTimeline.tsx`;
  - `src/features/editor/preview/VideoCanvas.tsx`.
- Test: `tests/ui/features/studio/stage.test.tsx`. These existing tests keep passing: `tests/ui/lib/ui/region-editor.test.tsx` and `tests/ui/support/job-progress.test.tsx`.
- Modify: `tests/ui/features/editor/preview-components.test.tsx`. **Migrate, not drop**, its `ApproximationNotice voice engine` describe (:203-224) into `stage.test.tsx` as the two tests below, then delete that describe and the `ApproximationNotice` import (:13), plus any import only it used. Why migrate: the "Voice needs regenerating" line is shipped behaviour that moves into `StageActions` (ApproximationNotice.tsx:59), so its coverage must move with it; deleting it would leave the notice untested. This happens here, not in Task 15, so the file never imports a deleted module.

**Interfaces:**
- Consumes:
  - `FramePicker` (FramePicker.tsx:12-16, with `controlsInChildren`);
  - `RegionEditor` (RegionEditor.tsx:5-20);
  - `VideoCanvas` (VideoCanvas.tsx:27-42);
  - `useDraftAss`, used as in EditorPage.tsx:150-153;
  - from `video-setup-model.ts`: `boxesFromSpec`, `applyBoxes`, `fontSizeForBox`, `SUBTITLE_BOX_ID`, `DEFAULT_FONT_SIZE_PX`, `SAMPLE_LINE`, `newId`;
  - `hasPlayablePreview`;
  - the studio `ui` slice and the video actions.
- Produces:
  ```ts
  export function Stage(): JSX.Element;
  export function StageRegionEditor(props: { target: DrawTarget }): JSX.Element;
  export function SubtitleSample(props: { style: SubtitleStyle; rect: NormRect; frameHeight: number }): JSX.Element; // from VideoSetupPage.tsx:70-80
  export function StageActions(): JSX.Element;
  export function Timeline(): JSX.Element;
  ```
- Rules:
  - **Canvas or picker.** The stage shows `VideoCanvas` when `hasPlayablePreview(preview) && ui.draw === null`. Otherwise it shows `StageRegionEditor` with `target = ui.draw ?? "boxes"`.
  - **Picker source.** `FramePicker` gets `videoArtifactId={detail.proxy_artifact_id ?? detail.source_artifact_id}`, `thumbnailArtifactId={detail.thumbnail_artifact_id}` and the source's `width`/`height`, as VideoSetupPage.tsx:607-608 does. So the "Frame time" range is shown whenever the video resolves (in tests: `fx.sourceDetail()` has `source_artifact_id: "sa1"`, which the fake native resolves).
  - **The video stays mounted.** While the preview is playable, `VideoCanvas` stays mounted. It is hidden with the `hidden` attribute, never unmounted, both in draw mode and across panel changes.
  - **Source ↔ edited toggle.** An `IconButton` that flips `ui.stageMode` between `output` and `source`. It is labelled `studio.stage.showSource` "Show original frame" or `studio.stage.showEdited` "Show edited frame" (EditorPage.tsx:312-314). It appears only when the preview is playable.
  - **Frame scrubbing.** In picker mode this is FramePicker's "Frame time" range (FramePicker.tsx:29-32). In canvas mode it is the video's own controls.
  - **Drawing boxes.** `StageRegionEditor` with `target "boxes"` reproduces `updateBoxes`/`remove` (VideoSetupPage.tsx:141-163):
    - a new subtitle box replaces the old one;
    - the first box drawn sets an untouched font size;
    - logos and watermarks accumulate;
    - every change is written as `studio.editSpec((s) => applyBoxes(s, next), "gesture:boxes")`;
    - `SubtitleSample` is drawn inside the subtitle box.

    There is no separate OCR-region target: the OCR search area is the subtitle box (Task 4, owner adapter), so drawing it is drawing the subtitle box through `editSpec`, whichever owner holds the spec. ExtractionSetupPage.tsx:195-199's own region editor is not reproduced.
  - **Leaving draw mode.** While `ui.draw !== null`, the stage shows a "Done drawing" button (`studio.stage.doneDrawing`) that sets `ui.draw = null`; Escape does the same. Over a playable preview this returns to the canvas.
  - **Stage actions.** Under the stage:
    - the preview line "Rendered preview: {state}" and the 60-second note (ApproximationNotice.tsx:51-58);
    - **Render preview** and **Export full video**;
    - "Voice needs regenerating" (ApproximationNotice.tsx:59);
    - **Review video**, which now opens `panel=ai` (ApproximationNotice.tsx:64).

    These are disabled while the studio is dirty, while `video.busy` is set, while the AI is running, or while a render, preview or TTS job is pending (ApproximationNotice.tsx:39-41, EditorPage.tsx:310).
  - **Timeline.** Rendered only while `ui.timelineVisible`.
    - With no segments it shows an `EmptyState`: icon `Icons.subtitles`, title `studio.timeline.empty` "No subtitles yet", description `studio.timeline.emptyHint` "Run subtitle extraction in the Subtitles panel to see them here.", and an action `studio.timeline.openSubtitles` "Open Subtitles".
    - Otherwise it shows `SubtitleTimeline` with `follow={ui.follow}` and `onSeek={(ms) => player.current?.seek(ms)}`. `ui.currentMs` is written from `VideoCanvas.onTime`.

- [ ] **Step 1: Write the failing tests.**

```ts
it("uses the frame picker and region editor until the preview can play", async () => {
  renderStudio({ api: studioApi({ preview: "none" }) });
  expect(await screen.findByTestId("region-surface")).toBeInTheDocument();
  expect(screen.queryByLabelText("Video preview")).toBeNull();
  expect(screen.queryByRole("button", { name: "Show original frame" })).toBeNull();
});
it("uses the video canvas once the preview plays, with the source ↔ edited toggle", async () => {
  const { user } = renderStudio({ api: studioApi({ preview: "playable" }) });
  await user.click(await screen.findByRole("button", { name: "Show original frame" }));
  expect(screen.getByRole("button", { name: "Show edited frame" })).toBeInTheDocument();
});
it("keeps the same video element across panel changes", async () => {
  const { user } = renderStudio({ api: studioApi({ preview: "playable" }) });
  const video = await screen.findByLabelText("Video preview");
  await user.keyboard("3"); await user.keyboard("4"); await user.keyboard("1");
  expect(screen.getByLabelText("Video preview")).toBe(video);
  expect(video.isConnected).toBe(true);
});
it("draw mode over a playable preview keeps the video mounted and returns to playback", async () => {
  const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "regions" });
  const video = await screen.findByLabelText("Video preview");
  await user.click(screen.getByRole("button", { name: "Draw subtitle box" }));       // Task 7's control; sets ui.draw = "boxes"
  expect(screen.getByTestId("region-surface")).toBeInTheDocument();
  expect(video.isConnected).toBe(true);
  expect(video.closest("[hidden]")).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Done drawing" }));
  expect(screen.queryByTestId("region-surface")).toBeNull();
  expect(screen.getByLabelText("Video preview")).toBe(video);
  expect(video.closest("[hidden]")).toBeNull();
});
it("shows the timeline empty-state before subtitles exist and the docked timeline after", async () => {
  const empty = renderStudio({ api: studioApi({ editor: { segments: [] } }) });
  expect(await screen.findByText("No subtitles yet")).toBeInTheDocument();
  await empty.user.click(screen.getByRole("button", { name: "Open Subtitles" }));
  expect(empty.location()).toBe("/projects/p1/sources/s1?panel=subtitles");
  empty.unmount();
  renderStudio({ api: studioApi() });
  expect(await screen.findByRole("grid", { name: "Subtitles" })).toBeInTheDocument();   // SubtitleTimeline.tsx:124; the default panel is Regions, so this is the timeline
  expect(screen.queryByText("No subtitles yet")).toBeNull();
});
it("disables Render preview and Export full video while the draft is dirty", async () => {
  renderStudio({ api: studioApi({ preview: "playable" }), panel: "subtitles" });
  const render = await screen.findByRole("button", { name: "Render preview" });
  const exportFull = screen.getByRole("button", { name: "Export full video" });
  expect(render).toBeEnabled(); expect(exportFull).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Translated text"), { target: { value: "Đổi" } });
  expect(render).toBeDisabled(); expect(exportFull).toBeDisabled();
});
it("groups video controls with preview and exports the full video without a preview gate", async () => {   // port voice-progress.test.tsx:13
  const api = studioApi({ preview: "none" }).on("POST", "/sources/s1/render", { job_id: "final", snapshot_id: "snap", job_revision: 1 });
  const { user } = renderStudio({ api });
  const actions = within(await screen.findByRole("group", { name: "Video actions" }));
  expect(actions.getByRole("button", { name: "Render preview" })).toBeVisible();
  await user.click(actions.getByRole("button", { name: "Export full video" }));
  expect(await screen.findByText("Full video export queued.")).toBeVisible();
  expect(api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/render")?.body)
    .toEqual({ expected_editor_revision: 4, voice_artifact_ids: null });
});
it("frame picker labels follow the locale", async () => {
  renderStudio({ api: studioApi({ preview: "none" }), locale: "vi" });
  expect(await screen.findByRole("slider", { name: "Thời điểm khung hình" })).toBeInTheDocument();
  expect(screen.getByText("Chọn khung hình có phụ đề để đặt các khung. Việc này chỉ đổi khung hình xem trước.")).toBeInTheDocument();
  expect(screen.queryByRole("slider", { name: "Frame time" })).toBeNull();
  expect(screen.queryByText(/Choose a frame with visible subtitles/)).toBeNull();
});
// ported from preview-components.test.tsx:203-224 (ApproximationNotice voice engine)
const voiceTrack = (engine_changed: boolean) => {
  const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  return { dependencies: { ...base.dependencies, voice_track: { state: "current" as const, artifact_id: "track", engine_changed } } };
};
it("tells the user the voice needs regenerating after an engine change", async () => {
  renderStudio({ api: studioApi({ preview: "playable", editor: voiceTrack(true) }) });
  const actions = within(await screen.findByRole("group", { name: "Video actions" }));
  expect(actions.getByText("Voice needs regenerating")).toBeVisible();
});
it("stays quiet while the voice engine is unchanged", async () => {
  renderStudio({ api: studioApi({ preview: "playable", editor: voiceTrack(false) }) });
  const actions = within(await screen.findByRole("group", { name: "Video actions" }));
  expect(actions.getByRole("button", { name: "Render preview" })).toBeInTheDocument();
  expect(screen.queryByText("Voice needs regenerating")).toBeNull();
});
```

- [ ] **Step 2: Run** `pnpm --filter desktop test studio/stage`. Expected: FAIL.
- [ ] **Step 3: Implement** the rules above.
- [ ] **Step 4: Run** `pnpm --filter desktop test studio/stage preview-components SubtitleTimeline region-editor job-progress && pnpm --filter desktop lint`. Expected: PASS, with 0 lint errors.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/studio apps/desktop/src/features/editor apps/desktop/src/lib/ui apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/studio tests/ui/features/editor/preview-components.test.tsx
git commit -m "feat(studio): stage, timeline and stage actions; translate frame and progress primitives"
```

---

### Task 7: Regions & masks panel

**Files:**
- Create: `features/studio/panels/RegionsPanel.tsx`, `features/editor/OverlayFields.tsx`
- Modify: `features/editor/OverlayInspector.tsx`, which becomes a thin wrapper over `OverlayFields` until Task 15 deletes it with `EditorPage`, its last source importer. Its test importer is handled in this task's Step 4.
- Modify: `apps/desktop/eslint.config.js`. Remove `src/features/editor/OverlayInspector.tsx` from `LEGACY_UNTRANSLATED`.
- Test: `tests/ui/features/studio/regions-panel.test.tsx`
- Modify: `tests/ui/features/editor/inspector-components.test.tsx`: remove the five ported overlay/recalculate tests and the `OverlayInspector` import (Step 4).

**Interfaces:**
- Consumes:
  - `studio.spec()` and `studio.editSpec`;
  - `ui.boxKind`, `ui.selectedBoxId` and `ui.draw`;
  - `setSubtitleCover`, `subtitleCover` and `boxesFromSpec` (video-setup-model.ts:46-111);
  - `applySubtitleRegion`, `upsertMask`, `removeMask`, `upsertWatermark`, `removeWatermark` and `updateTransform` (model.ts:481-522), each called through `specOf`.
- Produces:
  - `RegionsPanel`;
  - `MaskFields({ mask, isSubtitleCover, onChange(patch), onRemove })`;
  - `WatermarkFields({ watermark, onChange(patch), onRemove })`;
  - `TransformFields({ transform, onChange(patch, key) })` (from OverlayInspector.tsx:212-490): crop preset, mirror, and speed, with the typed value and the slider kept in sync.
- Sections, each a `Section` with an icon:
  1. **Boxes** (`Icons.region`), from VideoSetupPage.tsx:219-232:
     - "Draw subtitle box" and "Draw logo box". Each sets `ui.boxKind` and `ui.draw = "boxes"`.
     - A box list with a select button per box and a remove `IconButton` "Remove {label}".
     - The "Original subtitles" select (Blur / Solid fill).
     - Setup errors, shown with `t(key)`.
  2. **Watermarks** (`Icons.watermark`):
     - "Draw watermark", the watermark list, the text field, the opacity control and the image note (VideoSetupPage.tsx:270-282).
     - "Add text" and "Add image". The image is uploaded to `/projects/:p/assets` (OverlayInspector.tsx:90-116, 156-188).
  3. **Masks** (`Icons.mask`):
     - "Add mask", the "Selected overlay" select, and `MaskFields` with the keyframe notice and "Use static area" (OverlayInspector.tsx:134-293).
     - "Recalculate subtitle region", which calls the two endpoints at OverlayInspector.tsx:44-73. Its OCR hint links to `paths.source(p, s, "subtitles")` instead of `#…/extraction` (:130).
  4. **Framing** (`Icons.crop`): `TransformFields` for output shape (CROPS, VideoSetupPage.tsx:55, 264-268), mirror (:262-263) and speed.
- The frame picker stays on the stage; this placement was left to the builder.
- **`ai_auto` before processing.** When `effective_workflow_mode === "ai_auto"` and `setup_status` is `downloading`, `needs_setup` or `ready_to_start`, the panel shows `AIChosenSettings` and `studio.ai.autoExplain` instead of the form. This matches VideoSetupPage.tsx:178-191.
- Strings live under `studio.regions.*`. Names the tests assert keep today's English.

- [ ] **Step 1: Write the failing tests.** These are the acceptance tests for the spec's Regions & masks list. Ported tests keep their assertions; only the render (now `renderStudio`) and the save button (now the top bar's "Save") change.

| New test | Ported from |
|---|---|
| `saves the drawn box with the expected revisions in one request` | video-setup.test.tsx:317 |
| `redrawing the subtitle box replaces it and moves its blur mask` | video-setup.test.tsx:146 |
| `draws a logo box that becomes a mask and keeps the subtitle box` | video-setup.test.tsx:132 |
| `keeps watermark creation and editing inside its own compact section` | video-setup.test.tsx:104 |
| `uploads an image watermark using the project asset endpoint` | inspector-components.test.tsx:155 |
| `adds a default mask, switches crop mode and edits mirror/speed` | inspector-components.test.tsx:132 |
| `keeps typed video speed and slider in sync while rejecting out-of-range values` | inspector-components.test.tsx:104 |
| `puts the detected region on the subtitle box and its blur, as an undoable draft edit` | inspector-components.test.tsx:231 |
| `explains when no caption positions were detected and links to Subtitles` | inspector-components.test.tsx:251 |
| `switches the subtitle cover between blur and solid fill` | new (VideoSetupPage.tsx:228-230) |
| `writes to the setup draft before the preview plays and to the editor draft after` | new: compare `studio.setup.draft.render_spec.subtitle_box` with `editor.history.present.render_spec.subtitle_box` |
| `ai_auto shows the AI-chosen settings instead of the box form before processing` | video-setup-modes.test.tsx:63 (the regions half) |

- [ ] **Step 2: Run** `pnpm --filter desktop test regions-panel`. Expected: FAIL.
- [ ] **Step 3: Implement** the panel. The draw-kind buttons use `aria-pressed`.
- [ ] **Step 4: Run** `pnpm --filter desktop test regions-panel inspector-components`. Expected: PASS.

  Then delete from `inspector-components.test.tsx` the five tests ported above (:104, :132, :155, :231, :251, i.e. the `overlay inspector` and `recalculate subtitle region` describes) and its `OverlayInspector` import (:5). After this the test file no longer imports `OverlayInspector`, which Task 15 deletes.
- [ ] **Step 5: Commit**

  `git add` the touched paths, then:

```bash
git commit -m "feat(studio): regions and masks panel"
```

---

### Task 8: Text style panel

**Files:**
- Create: `features/studio/panels/TextStylePanel.tsx` and `features/studio/colors.ts`
- Modify: `features/editor/SubtitleInspector.tsx:305-328`. Remove the font-size block; it moves to this panel.
- Test: `tests/ui/features/studio/text-style-panel.test.tsx`

**Interfaces:**
- Consumes: `studio.editSpec` with `specOf(updateSubtitleStyle)` (model.ts:464), and `rgbOf` / `withRgb`.
- Produces: `TextStylePanel`.
- Fields:
  - **Subtitle size.** `studio.text.size` "Subtitle size (px)":
    - a number input clamped to 8..200 (VideoSetupPage.tsx:242-243);
    - help text "Applies to every subtitle in this video." (SubtitleInspector.tsx:327);
    - edits coalesce under the key `"style:font_size"`.
  - **Colours.** A `FieldPair` with "Text colour" and "Outline colour".
  - **Outline.** "Outline (px)", 0..20 in steps of 0.5.
  - **Background.**
    - A `Switch` "Background behind subtitles"; turning it on sets `#000000B3`.
    - "Background colour" (VideoSetupPage.tsx:252-255).
  - **Preview sample line.** The `studio.text.showSample` button "Show sample on the video" sets `ui.draw = "boxes"`. The stage then shows `SubtitleSample` with `SAMPLE_LINE` inside the subtitle box. That is the only place the sample exists today (VideoSetupPage.tsx:206).
- Not added: font-family and position controls. Today they exist in neither Setup nor Editor; the font family is edited only in presets (preset-form.ts:9), and the position is the subtitle box. See issue 5.

- [ ] **Step 1: Write the failing tests.**
  - `edits size, text and outline colours, outline width and background, keeping alpha`: `#11223344` with `#aabbcc` picked becomes `#AABBCC44`.
  - `clamps the size to 8..200`.
  - `shows the sample line inside the subtitle box on the stage`: `within(getByTestId("region-surface")).getByText("Phụ đề tiếng Việt mẫu…")`.
  - `coalesces size typing into one undo step`.
- [ ] **Step 2: Run** `pnpm --filter desktop test text-style-panel`. Expected: FAIL.
- [ ] **Step 3: Implement** the panel.
- [ ] **Step 4: Run** `pnpm --filter desktop test text-style-panel inspector-components`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git commit -m "feat(studio): text style panel"
```

---

### Task 9: Subtitles panel

**Files:**
- Create: `features/studio/panels/{SubtitlesPanel,ExtractionSection,PendingExtraction}.tsx`
- Modify: `features/editor/SubtitleInspector.tsx`. Restyle and translate with `t()`; the props stay as they are (SubtitleInspector.tsx:20-34).
- Modify: `apps/desktop/eslint.config.js`. Remove `src/features/editor/SubtitleInspector.tsx` from `LEGACY_UNTRANSLATED`.
- Test: `tests/ui/features/studio/subtitles-panel.test.tsx`. Delete `tests/ui/features/sources/extraction-setup.test.tsx` once it is fully ported.
- Modify: `tests/ui/features/editor/inspector-components.test.tsx`: remove the two ported subtitle tests (:76, :91) (Step 4).

**Interfaces:**
- Consumes:
  - `startExtraction` (sources/api.ts:47), `activateExtraction` (:51) and `cancelJob` (`features/jobs/api.ts`);
  - `useJob` and `useSyncStore`, as in ExtractionSetupPage.tsx:73-87;
  - `JobProgress` and `FieldErrors`;
  - `jobStateLabel(t, state)` and `jobStepLabel(t, step)` from `@/i18n/engine`;
  - the studio `extraction` slice and `setUi`;
  - `formatBytes(n, locale)`.
- Produces: `SubtitlesPanel`, `ExtractionSection` and `PendingExtraction`.
- Layout:
  1. **`PendingExtraction`** (ExtractionSetupPage.tsx:130-171).
     - "Use new subtitles" calls `activateExtraction` with `expected_active_extraction_id`, `expected_editor_revision` and `replace_edited: true`.
     - "Keep current subtitles" calls `cancelJob(pending.job_id)`.
     - A `REVISION_CONFLICT` shows "Subtitles changed — review again".
     - When no extraction is pending but one is active, it shows "Current subtitles are active", without the old Editor link.
  2. **`ExtractionSection`**, a `Section` with `Icons.subtitles`, titled "Extraction settings".
     - The "Mode" select offers four modes: Embedded subtitles / On-screen text (OCR) / Speech (ASR) / OCR + speech. Changing it applies `withDefaultModels` (:177-180).
     - "Sample FPS" and "OCR merge gap (ms)" share a `FieldPair`.
     - OCR and ASR model selects, shown according to the mode. A model that is not installed is a disabled option labelled "… — install in Settings" (:31-34, 140-144).
     - Field errors.
     - "Draw OCR search area" sets `ui.boxKind = "subtitle"` and `ui.draw = "boxes"`: the OCR area is the subtitle box (Task 4). Its help text (`studio.subtitles.ocrAreaHelp`) is :194's, with the sentences about a separate, unblurred area replaced by "OCR reads inside the subtitle box first, then checks the full frame for captions that move between scenes." / "OCR đọc trong khung phụ đề trước, rồi quét cả khung hình để bắt phụ đề đổi vị trí giữa các cảnh."
     - For OCR modes the section shows the area it will use: `studio.subtitles.ocrAreaIsBox` "OCR search area: the subtitle box" / "Vùng quét OCR: khung phụ đề", or, without a box, the `studio.errors.regionRequired` error with a "Draw OCR search area" action.
     - Status lines: "Save before starting", "Waiting for download", and "An extraction is already running" (:187-189).
     - "Start extraction" calls `startExtraction(api, p, s, savedRevision, source.source_hash)` and keeps the error mapping of :118-129.
     - The extraction `JobProgress` (:190-191).
  3. **Segments.**
     - `SubtitleInspector`, keyed by the selected segment id.
     - A "Follow playhead" `Switch` (EditorPage.tsx:366-373) that sets `ui.follow`.
     - The list itself is the docked timeline.
- **Saving.** The extraction config is saved by the top-bar Save (step 4 of `saveAll`). "Start extraction" is disabled while the studio is dirty or `savedRevision === null`, which matches today's `canStart` (ExtractionSetupPage.tsx:97).

- [ ] **Step 1: Write the failing tests.**
  - **Ports.** Port every test in extraction-setup.test.tsx:25-156 under the same name, rendering with `renderStudio({ panel: "subtitles" })`. Where a test clicks "Save settings", it now clicks the top bar's "Save".
  - **Acceptance tests:**
    - `edits source and translation text, timing, set-to-playhead, split, merge, delete and approve`: drive `SubtitleInspector` and assert the ops in `editor.history.present.commands` (`patch|split|merge|delete`);
    - `queues retranslate and regenerate voice for one line`: the POST paths from features/editor/actions.ts:9-48;
    - `follow-playhead keeps the playing subtitle in view`: port the SubtitleTimeline follow case;
    - `keeps the newly merged subtitle selected instead of jumping to the first line`: port inspector-components.test.tsx:91;
    - `plays the media artifact rather than requesting the voice database row as a file`: port inspector-components.test.tsx:76;
    - `drawing the OCR search area draws the subtitle box`: click "Draw OCR search area", draw on `region-surface` as video-setup.test.tsx:317 does, click the top bar's "Save", and assert the one `PUT /sources/s1/setup` carries the drawn rect as `render_spec.subtitle_box` and no `extraction_region`.
    - Ported tests that drew a separate OCR region on the old Extraction tab now draw the subtitle box, and assert `region` equal to that box in the `PUT /sources/s1/extraction-config` body.
- [ ] **Step 2: Run** `pnpm --filter desktop test subtitles-panel`. Expected: FAIL.
- [ ] **Step 3: Implement** the panel.
- [ ] **Step 4: Run** `pnpm --filter desktop test subtitles-panel inspector-components SubtitleTimeline`. Expected: PASS.

  Then delete the two ported tests from `inspector-components.test.tsx` (:76 and :91), and any import only they used.

  Then run `git rm tests/ui/features/sources/extraction-setup.test.tsx`.
- [ ] **Step 5: Commit**

```bash
git commit -m "feat(studio): subtitles panel"
```

---

### Task 10: Audio & voice panel

**Files:**
- Create: `features/studio/panels/{AudioPanel,ReferenceVoice}.tsx`, `features/editor/AudioFields.tsx`
- Modify: `features/editor/AudioInspector.tsx`, which becomes a wrapper over `AudioFields`.
- Modify: `features/sources/VoiceEngineField.tsx`. Restyle and translate with `t()`.
- Modify: `apps/desktop/eslint.config.js`. Remove `AudioInspector.tsx` and `VoiceEngineField.tsx` from `LEGACY_UNTRANSLATED`.
- Test: `tests/ui/features/studio/audio-panel.test.tsx`
- Delete: `tests/ui/features/editor/inspector-components.test.tsx`, once its last four tests (:18, :40, :187, :210) are ported here. It is the last test importer of `ApproximationNotice` and `AudioInspector` (Step 4).

**Interfaces:**
- Consumes:
  - `studio.spec().audio`, `studio.localization()`, `editSpec(specOf(updateAudio))` and `editLocalization`;
  - `studio.setEngine` and `studio.setReference`;
  - `clearSourceVoiceReference` (sources/api.ts:87);
  - `listPresetAssets` and `fetchPresetAssetBlob` (features/presets/api.ts);
  - `getProviderSettings`, `getVoiceEngines` and `getWorkflowSettings`;
  - the `GlossaryEditor` helpers;
  - `studio.generateVoice()` and `studio.rebuildVoiceTrack()`;
  - `getEditorState` with `editor.rebaseOnto`.
- Produces:
  - `AudioMixFields({ audio, separation: "not_needed" | "ready" | "missing", onChange(patch, key) })`. It shows the music mode and the original, voice and vocals volumes; the separated modes are disabled while separation is missing. Taken from AudioInspector.tsx:48-115 and VideoSetupPage.tsx:256-261.
  - `VoiceSettingsFields({ settings, onChange })`. It holds the provider, model and voice id, the glossary, max voice speed, gap borrowing and auto-shortening (AudioInspector.tsx:116-205).
  - `ReferenceVoice(props)`. It combines the reference part of `VoicePanel`, `TranscriptField`, `ReferenceAudio` and the library pick (VideoSetupPage.tsx:296-386, 584-594).
- Sections:
  1. **Mix** (`Icons.audio`).
  2. **Voice** (`Icons.voice`):
     - `VoiceEngineField`, shown for clone providers (`CLONE_PROVIDERS`, VideoSetupPage.tsx:58);
     - the provider and voice selects (:329-336);
     - `VoiceSettingsFields`;
     - the "AI will check/fix" note, shown in `ai_review` (:87).
  3. **Reference voice** (`Icons.voice`): `ReferenceVoice`.
     - "Remove reference" is disabled while the studio is dirty, matching today's `locked` (VideoSetupPage.tsx:646). It calls `clearSourceVoiceReference(…, editorRevision)`, then `editor.rebaseOnto(await getEditorState(…), keep)`, then `reloadDetail()`.
     - The immediate "Save reference voice" appears only in `ai_auto` (VideoSetupPage.tsx:571-583, 628-631) and uses the same rebase.
     - Otherwise, a pending clip stays in `studio.reference` until Save.
  4. **Voice track** (`Icons.voice`):
     - the full voice-track player (AudioInspector.tsx:15-23, 46), including its load-error line and the **Retry audio** button that calls `media.renew()` (AudioInspector.tsx:20-21). Keep the label "Retry audio" (`studio.audio.retryAudio`) and the audio `aria-label` "Full voice track";
     - **Generate voice** (EditorPage.tsx:315-322);
     - **Rebuild voice track**, or **Regenerate voice** when `engine_changed` (ApproximationNotice.tsx:65-72);
     - the voice `JobProgress` and its error line (EditorPage.tsx:218-223). Error codes go through `errorMessage(t, code, fallback)`.
- The readiness error "Add and save a reference voice (clip + what it says) before starting local voice cloning." (VideoSetupPage.tsx:641) is shown in this panel. The same condition is a `StartBlocker`, which feeds the primary-action tooltip.

- [ ] **Step 1: Write the failing tests.**

  Port these tests under their current names. Render with `renderStudio({ panel: "audio" })`, and use the top bar's "Save" instead of the old save button:

  | Source file | Lines |
  |---|---|
  | `video-setup.test.tsx` | 187, 220, 230, 269, 301 |
  | `video-setup-modes.test.tsx` | 49, 79, 88, 117, 132, 147, 159, 165 |
  | `inspector-components.test.tsx` | 18, 40, 187, 210 |
  | `voice-progress.test.tsx` | 52, 68 |

  Add two new tests:
  - `removes the reference voice and keeps working on the new revision`;
  - `retries a voice track that failed to load`:

```ts
it("retries a voice track that failed to load", async () => {
  // at the top of audio-panel.test.tsx (hoisted by Vitest):
  //   vi.mock("@/features/editor/preview/useMediaUrl", () => ({ useMediaUrl: vi.fn(() => ({ url: "blob:ok", error: false, renew: vi.fn() })) }));
  //   import { useMediaUrl } from "@/features/editor/preview/useMediaUrl";
  const media = { url: null as string | null, error: true, renew: vi.fn() };
  vi.mocked(useMediaUrl).mockImplementation(() => media);
  const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const editor = { dependencies: { ...base.dependencies, voice_track: { engine_changed: false, artifact_id: "vt1", state: "current" as const } } };
  const { user } = renderStudio({ api: studioApi({ preview: "playable", editor }), panel: "audio" });   // AudioInspector.tsx:37 reads the editor state's dependencies
  expect(await screen.findByText("Voice audio could not be loaded.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Retry audio" }));
  expect(media.renew).toHaveBeenCalledTimes(1);
});
```
- [ ] **Step 2: Run** `pnpm --filter desktop test audio-panel`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm --filter desktop test audio-panel inspector-components`. Expected: PASS.

  Then delete the last four tests of `inspector-components.test.tsx`, all ported above: :18 and :40 (they render `ApproximationNotice`) and :187 and :210 (they render `AudioInspector`). Nothing is left in the file, so `git rm tests/ui/features/editor/inspector-components.test.tsx`. This removes the last test importers of `ApproximationNotice` (:13) and `AudioInspector` (:4) before Task 15 deletes them. Re-run `pnpm --filter desktop test audio-panel` and expect PASS.
- [ ] **Step 5: Commit** with `git commit -m "feat(studio): audio and voice panel"`.

---

### Task 11: AI panel and approval state

**Files:**
- Create: `features/studio/panels/AIPanel.tsx`, `features/ai/ApprovalState.tsx` (moved from `ApprovalPage.tsx`)
- Modify (restyle and `t()`; props unchanged):
  - `features/ai/{AIRunPanel,AIRunChanges,ReviewGuidance}.tsx`;
  - `features/sources/{WorkflowModePicker,AIChosenSettings}.tsx`.
- Modify: `apps/desktop/eslint.config.js`. Remove those five files from `LEGACY_UNTRANSLATED`.
- Test: `tests/ui/features/studio/ai-panel.test.tsx`.
- Modify: `tests/ui/features/ai/approval-page.test.tsx` (imports `ApprovalPage` and `EditorPage`): remove the eight tests ported here; :108 and :131 stay until Task 13.
- Modify: `tests/ui/features/ai/ai-run-panel.test.tsx`. It keeps its direct `AIRunPanel` tests, but two of its tests render the `EditorPage` that Task 15 deletes: `recovers an existing run and retains a local subtitle edit when its server revision moves` (:72-94) and `can save pending subtitle approvals from AI Workflow before resuming with the saved revision` (:115-139). Both are migrated into `ai-panel.test.tsx` in this task (code below), then deleted from `ai-run-panel.test.tsx` together with its `EditorPage` import (:3) and its `VideoCanvas` mock (:12), which only those two tests needed (the remaining tests render `AIRunPanel` alone). Both are migrated rather than dropped because the behaviour they pin (AI resume gated on a saved, current draft) now lives in the AI panel.

**Interfaces:**
- Consumes:
  - `studio.startPipeline`, `studio.changeMode`, `studio.noteEdit`;
  - `changeAIRun`, `continueAIRun`, `renderFinal`, `getAIRunSummary`, `listAIRuns` (features/ai/ai-api.ts);
  - `useJob`.
- Produces:
  - `AIPanel`;
  - `ApprovalState({ api, projectId, sourceId })`. It keeps the data, polling and actions of ApprovalPage.tsx:18-146, but sits under a `Section` title instead of a page `h2`.
- Layout, top to bottom:
  1. **Approval state.** Shown first, above everything else, when `effective_workflow_mode !== "manual" && workflow_status === "awaiting_approval"`.
  2. **Mode.** `WorkflowModePicker` with these props:
     - `mode`, `effectiveMode`, `defaultMode`;
     - `note` = `studio.noteEdit ?? detail.workflow_note`;
     - `onNoteChange = setNote`, `onModeChange = changeMode`;
     - `action` (AI modes only): a "Start" button that calls `startPipeline("preview_rendered")`, plus the AI-running hint (VideoSetupPage.tsx:622-627).
  3. **What sits under the picker depends on the mode:**
     - manual mode: `studio.ai.manualExplain`, "AI is off for this video. Pick an AI mode to let it translate, voice and check the result.";
     - `ai_auto`: `AIChosenSettings` with `onSwitch = () => changeMode("ai_review")` (VideoSetupPage.tsx:632).
  4. **AI run.** `AIRunPanel` mounts on the first visit and then stays mounted, hidden when another panel is open (as `visitedAI` does, EditorPage.tsx:79-84, 395-412). Its props:
     - `editorRevision` = `editor.history.present.expected_editor_revision`, `editorState` = `editor.derivedResources?.editor`, and `onSourceChange` = `editor.refreshResources` (EditorPage.tsx:398, 410-411). `onSourceChange` is what notices a revision moved by the run and sets `serverAhead`;
     - `draftBlocked` = `selectDirty || saving || selectConflict || serverAhead`, and `draftBlockReason` from EditorPage.tsx:402-405, as `studio.ai.blockedSaving` "Saving editor changes…", `studio.ai.blockedConflict` "Your editor draft differs from the saved video. Resolve the editor conflict before resuming; your draft is kept." (conflict, layout conflict, server ahead or unsupported stash) and `studio.ai.blockedUnsaved` "Subtitle approvals and other editor changes have not been saved yet. Save them here to enable Resume run.";
     - `onSaveDraft` = `studio.saveAll` when `selectCanSave`;
     - `onReviewDraft` = `() => setPanel("subtitles")`;
     - `onListenAudio` = `() => setPanel("audio")`.
- The panel is always on the rail.
- English copy for strings that are Vietnamese-only today:

  | Key | English |
  |---|---|
  | `studio.approval.title` | "Review AI result" |
  | `studio.approval.renderFinal` | "Render final" |
  | `studio.approval.askAI` | "Ask AI to keep fixing" |
  | `studio.approval.note` | "Note for the AI" |
  | `studio.ai.start` | "Start" |
  | `studio.ai.note` | "Note for the AI" (the `WorkflowModePicker` note label; Vietnamese keeps "Ghi chú cho AI", WorkflowModePicker.tsx:37) |
  | `studio.ai.pause` | "Pause AI to edit" |
  | `studio.approval.cuesChanged` | `{ one: "AI changed {count} line", other: "AI changed {count} lines" }` |

  The Vietnamese values keep today's text (ApprovalPage.tsx:101-140, VideoSetupPage.tsx:625-627).

- [ ] **Step 1: Write the failing tests.**
  - Port these under their current names, rendering with `renderStudio({ panel: "ai" })`. Assertions on Vietnamese text change to the English copy above.

    | Source file | Lines |
    |---|---|
    | `approval-page.test.tsx` | 33, 50, 73, 87, 98, 124, 142, 164 (the two lock tests, :108 and :131, need Task 13's AI-lock banner and `fieldset`, so Task 13 ports them) |
    | `video-setup-modes.test.tsx` | 174, 186, 196, 205, 213, 220, 235, 243 |
    | `ai-run-panel.test.tsx` | 72 and 115 (code below) |

  - New tests:
    - `shows the mode picker and an explanation in manual mode`;
    - `shows the approval state only while the AI awaits approval`;
    - `a Vietnamese approval keeps today's copy`: with `locale: "vi"`, the heading reads "Duyệt kết quả AI".
  - The two `EditorPage` tests of `ai-run-panel.test.tsx`, migrated onto the studio (`aiRun`, `connection` from `tests/ui/features/ai/fixtures.ts`; `AI_CONNECTIONS` from `@/features/ai/ai-api`):

```ts
const sourceRuns = "/sources/s1/ai-runs";
const runPath = "/ai-runs/run-1";
const paused = aiRun({ state: "waiting_review", step: "quality_gate", turn_count: 4, repair_count: 1,
  issues: [{ code: "audio_review_unavailable", message: "Listen to the preview." }], changes: [{ tool: "apply_segment_changes", applied_revision: 5 }] });
it("recovers an existing run and retains a local subtitle edit when its server revision moves", async () => {   // ai-run-panel.test.tsx:72
  const older = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const newer = { ...older, editor_revision: 5 };
  const api = studioApi({ preview: "playable" })
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [paused] });
  const { user } = renderStudio({ api, panel: "subtitles" });
  fireEvent.change(await screen.findByLabelText("Source text"), { target: { value: "Local subtitle edit" } });
  api.on("GET", "/sources/s1/editor", newer).on("GET", "/sources/s1/preview", fixturePlayablePreview(newer));
  await user.click(screen.getByRole("button", { name: "AI" }));                       // first visit mounts AIRunPanel
  expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Start AI workflow" })).toBeNull();
  expect(await screen.findByText(/Resolve the editor conflict before resuming; your draft is kept\./)).toBeVisible();   // serverAhead → studio.ai.blockedConflict
  await user.click(screen.getByRole("button", { name: "Subtitles" }));
  expect(screen.getByLabelText("Source text")).toHaveValue("Local subtitle edit");
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});
it("can save pending subtitle approvals from AI Workflow before resuming with the saved revision", async () => {   // ai-run-panel.test.tsx:115
  const before = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const saved = fixtureEditorState({ project_id: "p1", source_id: "s1", editor_revision: 15 });
  const api = studioApi({ preview: "playable" })
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [paused] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("PUT", "/sources/s1/editor", () => {
      api.on("GET", "/sources/s1/editor", saved).on("GET", "/sources/s1/preview", fixturePlayablePreview(saved));
      return { state: saved, id_map: {} };
    })
    .on("POST", `${runPath}/resume`, aiRun({ state: "queued" }));
  const { user } = renderStudio({ api, panel: "ai" });
  await user.click(await screen.findByRole("button", { name: /Approve all/ }));       // the docked timeline
  expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
  expect(screen.getByText(/have not been saved yet/)).toBeVisible();                   // studio.ai.blockedUnsaved
  await user.click(screen.getByRole("button", { name: "Save editor changes" }));       // onSaveDraft = studio.saveAll
  const resume = await screen.findByRole("button", { name: "Resume run" });
  await vi.waitFor(() => expect(resume).toBeEnabled());
  await user.click(resume);
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)?.body).toMatchObject({ expected_editor_revision: 15 });
  expect(before.editor_revision).not.toBe(15);                                       // the resume used the saved revision, not the loaded one
});
```

  `ai-panel.test.tsx` starts with the same `vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }))` that ai-run-panel.test.tsx:12 used for these two tests.
- [ ] **Step 2: Run** `pnpm --filter desktop test ai-panel ai-run-panel`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command. Expected: PASS. Then:
  - delete the two migrated tests (:72-94, :115-139), the `EditorPage` import (:3) and the `VideoCanvas` mock (:12) from `tests/ui/features/ai/ai-run-panel.test.tsx`, plus imports only they used (`fixturePreview`, `fx` if unused); re-run `pnpm --filter desktop test ai-run-panel` and expect PASS;
  - `rg -n "EditorPage" tests/ui/features/ai/ai-run-panel.test.tsx` prints nothing;
  - delete the eight ported tests and the `ApprovalPage` import (only they used it) from `tests/ui/features/ai/approval-page.test.tsx`. It keeps only :108 and :131 (and its `EditorPage` import) until Task 13 ports them and removes the file.
- [ ] **Step 5: Commit** with `git commit -m "feat(studio): AI panel with approval state"`, after `git add` of the touched source files, `tests/ui/features/studio/ai-panel.test.tsx` and `tests/ui/features/ai/ai-run-panel.test.tsx`.

---

### Task 12: Logs panel

**Files:**
- Create: `features/studio/panels/LogsPanel.tsx`, from SourceLogsPage.tsx:17-59.
- Test: `tests/ui/features/studio/logs-panel.test.tsx`. Port `tests/ui/features/sources/source-logs.test.tsx` into it, then delete the old file.

**Interfaces:**
- Consumes:
  - `getSourceLogs` (sources/api.ts:33);
  - `formatDateTime(iso, locale)`, which replaces `toLocaleString()` (SourceLogsPage.tsx:11-15);
  - `formatDurationMs(ms | null, locale)`;
  - `jobKindLabel`, `jobStateLabel`, `jobStepLabel` and `errorMessage` from `@/i18n/engine`. Unknown text is shown as received.
- Produces: `LogsPanel`, which contains:
  - an "Auto-refresh" switch, which polls every 3 s while the document is visible and `panel === "logs"`;
  - a "Refresh" button and an "Errors only" filter;
  - the step and log list, with timestamps.

- [ ] **Step 1: Write the failing tests.**
  - `shows video-specific run diagnostics with timestamps and the batch breadcrumb`, ported from source-logs.test.tsx:25.
  - `refreshes logs while the panel is open and stops polling on another panel`, ported from :45. Switching panels replaces "leaving".
  - `formats timestamps with the active locale`: render with `locale: "vi"` and expect `formatDateTime(iso, "vi")`.
- [ ] **Step 2: Run** `pnpm --filter desktop test logs-panel`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm --filter desktop test logs-panel`. Expected: PASS. Then run `git rm tests/ui/features/sources/source-logs.test.tsx`.
- [ ] **Step 5: Commit** with `git commit -m "feat(studio): logs panel"`.

---

### Task 13: Top bar actions, ⋯ menu and conflict banners

**Files:**
- Create: `features/studio/{PrimaryActionButton,MoreMenu,PresetDialog,StudioBanners}.tsx`
- Modify: `features/studio/TopBar.tsx`, `features/studio/Studio.tsx`
- Test: `tests/ui/features/studio/top-bar.test.tsx` and `tests/ui/features/studio/banners.test.tsx`. Port `tests/ui/features/editor/layout-conflict.test.tsx` into `banners.test.tsx`.
- Delete (Step 4, after porting): `tests/ui/features/editor/layout-conflict.test.tsx` and `tests/ui/features/ai/approval-page.test.tsx` (its last two tests, :108 and :131). Both import `EditorPage`.

**Interfaces:**
- Consumes:
  - `primaryAction`, `buildPrimaryActionInput` and `startBlockers` (Task 1);
  - unchanged components:
    - `PipelineStartDialog` (PipelineStartDialog.tsx:7-9);
    - `JobActions` (features/jobs/JobActions.tsx:29), used with `cancelOnly` for cancel and with `errorCode` for retry;
    - `JobProgress`, labelled with `jobKindLabel`, `jobStateLabel` and `jobStepLabel`;
  - `useNative().revealInFolder(projectId, \`outputs/${sourceId}\`)`, today's open-output call (SourceCard.tsx:237);
  - `createPreset` and `listPresets` (features/presets/api.ts);
  - `studio.applyPresetValue` and `presetFromDraft` (video-setup-model.ts:201);
  - `changeAIRun`;
  - from P1: `DropdownMenu`, `Dialog`, `AlertDialog` and `Tooltip`.
- Produces `PrimaryActionButton({ action })`, which maps each action kind as follows:

  | Kind | Renders and does |
  |---|---|
  | `save` | "Save", which calls `saveAll`. Disabled unless `selectCanSave`. |
  | `resolveConflict` | "Resolve conflict", which opens the first conflict dialog in `StudioBanners`. |
  | `progress` | The download `JobProgress`. |
  | `cancel` | `JobProgress` with `JobActions cancelOnly`. |
  | `reviewSubtitles` | "Review new subtitles", which calls `setPanel("subtitles")`. |
  | `retry` | `JobActions` for the review job, with `errorCode` (VideoSetupPage.tsx:644). |
  | `reviewAI` | "Review AI result", which calls `setPanel("ai")`. |
  | `start` | "Start processing". In manual mode it opens `PipelineStartDialog`, then calls `startPipeline(until)`. In AI modes it calls `startPipeline("preview_rendered")` directly. Disabled while `startBlockers` returns anything; the tooltip lists the blockers. |
  | `generateVoice` | "Generate voice", which calls `studio.generateVoice()`. |
  | `export` | "Export full video", which calls `studio.exportFull()`. |
  | `openOutput` | "Open output folder". |
  | `none` | Nothing. |

- Produces `MoreMenu`: an `IconButton` labelled "More actions" that opens a `DropdownMenu` with these items:
  - "Apply preset…" and "Save as preset…", which open `PresetDialog`;
  - "Start new pipeline": enabled when `canStartFrom(setup_status)` is true, the status is `review`, `done` or `failed`, nothing is dirty and no AI run is active. In manual mode it opens the dialog; in AI modes it starts directly;
  - "Open output folder";
  - "Show timeline" or "Hide timeline".
- Produces `StudioBanners()`. It shows one banner per active state, in this order:
  1. AI lock, with "Pause AI to edit" → `changeAIRun(…, "cancel")` and a reload (EditorPage.tsx:114-122, 210-217).
  2. Setup conflict, with "Reload (discard my changes)" (VideoSetupPage.tsx:634-635).
  3. Extraction conflict "Settings changed elsewhere (now revision {n})", with "Reload" (ExtractionSetupPage.tsx:152-153).
  4. Editor conflict, with two actions (EditorPage.tsx:245-272):
     - "Reload latest (discards my changes)", behind an `AlertDialog` that replaces `window.confirm`;
     - "Copy my changes".
  5. Layout conflict, with "Keep my layout" / "Use the new layout" (EditorPage.tsx:273-279).
  6. Server ahead (EditorPage.tsx:224-228).
  7. Unsupported stash (EditorPage.tsx:239-244).
  8. `saveFailure`: "Save stopped at {part}: {message}".
  9. Editor field errors (EditorPage.tsx:234-238).

  The banners sit above the stage. Every panel except AI and Logs is wrapped in `fieldset disabled={aiRunning}`, as EditorPage.tsx:282, 328 and 358 do today.
- English copy:

  | Key | English |
  |---|---|
  | `studio.primary.save` | "Save" |
  | `studio.primary.resolveConflict` | "Resolve conflict" |
  | `studio.primary.reviewSubtitles` | "Review new subtitles" |
  | `studio.primary.reviewAI` | "Review AI result" |
  | `studio.primary.start` | "Start processing" |
  | `studio.primary.generateVoice` | "Generate voice" |
  | `studio.primary.export` | "Export full video" |
  | `studio.primary.openOutput` | "Open output folder" |
  | `studio.menu.applyPreset` | "Apply preset…" |
  | `studio.menu.saveAsPreset` | "Save as preset…" |
  | `studio.menu.startNew` | "Start new pipeline" |
  | `studio.menu.showTimeline` | "Show timeline" |
  | `studio.menu.hideTimeline` | "Hide timeline" |
  | `studio.save.stopped` | "Save stopped at {part}: {message}" |
  | `studio.save.parts.setup` | "video setup" |
  | `studio.save.parts.reference` | "reference voice" |
  | `studio.save.parts.extraction` | "extraction settings" |
  | `studio.save.parts.editor` | "subtitles and layout" |
  | `studio.banners.serverAhead` | "This source changed in the background. Your edits are kept." (EditorPage.tsx:224-228) |

- [ ] **Step 1: Write the failing tests.**
  - One rendered test per primary-action kind. Each sets `fx.sourceDetail` to the matching state and asserts the button name and the call it makes.
  - Port `starts the saved setup and reports a revision conflict without losing the page` (video-setup.test.tsx:337). The flow is now `Start processing` → the "Continue automatically" radio → the dialog's `Start processing`. The request body stays `{ expected_editor_revision: 4, expected_extraction_config_revision: null, until: "preview_rendered" }`.
  - Port `blocks save/start while busy or conflicted` (video-setup.test.tsx:158).
  - A note-only edit is saveable from the top bar (Task 4's `selectUnsaved`), while Start keeps its own gate:

```ts
it("a note-only AI edit shows Unsaved, enables Save, keeps Start, and Save writes the note", async () => {
  const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };   // a box, so Start has no setup error to report
  const aiDetail = { setup_status: "ready_to_start", workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } as const;
  const api = studioApi({ setupStatus: "ready_to_start", editor: { render_spec: { ...fixtureEditorState().render_spec, subtitle_box: BOX } },
    detail: { ...aiDetail, workflow_note: null } });
  api.on("PUT", "/sources/s1/workflow", (b) => {
    api.on("GET", "/sources/s1", fx.sourceDetail({ ...aiDetail, workflow_note: "giữ tên riêng" }));
    return { mode: "ai_review", effective_mode: "ai_review", note: (b as { note: string }).note };
  });
  const { user } = renderStudio({ api, panel: "ai" });
  const save = await screen.findByRole("button", { name: "Save" });
  const note = await screen.findByRole("textbox", { name: "Note for the AI" });   // studio.ai.note (Task 11)
  expect(save).toBeDisabled();
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  await user.type(note, "giữ tên riêng");
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  expect(save).toBeEnabled();
  expect(screen.getByRole("button", { name: "Start processing" })).toBeEnabled();   // the primary action ignores the note (selectDirty)
  await user.click(save);
  await waitFor(() => expect(screen.queryByText("Unsaved changes")).toBeNull());
  const writes = api.calls.filter((c) => c.method !== "GET");
  expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow"]);
  expect(writes[0].body).toEqual({ mode: "ai_review", note: "giữ tên riêng" });
  expect(screen.getByRole("textbox", { name: "Note for the AI" })).toHaveValue("giữ tên riêng");
  expect(save).toBeDisabled();
});
```
  - New tests:
    - `applies a preset over everything but the boxes and saves this setup as a preset`;
    - `opens the output folder`;
    - `start new pipeline from ⋯ after review`;
    - `hides and shows the timeline`.
  - In `banners.test.tsx`:
    - port layout-conflict.test.tsx:36 and :51;
    - port `editor read-only while AI runs and pause cancels` (approval-page.test.tsx:108) and `the AI Workflow tab stays usable while the editor is locked` (:131, now: the AI panel stays usable while the other panels' `fieldset` is disabled);
    - add `discarding an editor conflict asks through an AlertDialog`;
    - add the banner half of the old ai-run-panel.test.tsx:72 (its AI-panel half is in Task 11):

```ts
it("a revision moved in the background shows the server-ahead banner and keeps the draft", async () => {
  const older = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const paused = aiRun({ state: "waiting_review", step: "quality_gate", changes: [{ tool: "apply_segment_changes", applied_revision: 5 }] });
  const api = studioApi({ preview: "playable" })
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", "/sources/s1/ai-runs", { runs: [paused] });
  const { user } = renderStudio({ api, panel: "subtitles" });
  fireEvent.change(await screen.findByLabelText("Source text"), { target: { value: "Local subtitle edit" } });
  api.on("GET", "/sources/s1/editor", { ...older, editor_revision: 5 }).on("GET", "/sources/s1/preview", fixturePlayablePreview({ ...older, editor_revision: 5 }));
  await user.click(screen.getByRole("button", { name: "AI" }));                      // AIRunPanel's onSourceChange → editor.refreshResources()
  expect(await screen.findByText("This source changed in the background. Your edits are kept.")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Subtitles" }));
  expect(screen.getByLabelText("Source text")).toHaveValue("Local subtitle edit");
});
```
- [ ] **Step 2: Run** `pnpm --filter desktop test top-bar banners`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command. Expected: PASS. Then run `git rm tests/ui/features/editor/layout-conflict.test.tsx tests/ui/features/ai/approval-page.test.tsx` (both are now fully ported; they were the last test importers of `EditorPage` besides `voice-progress.test.tsx` and `video-setup-modes.test.tsx`, which Task 15 removes).
- [ ] **Step 5: Commit** with `git commit -m "feat(studio): primary action, more menu and conflict banners"`.

---

### Task 14: Unsaved-changes guard

**Files:**
- Modify: `features/studio/Studio.tsx`
- Modify (P1 files, additive only; every existing caller and test keeps working): `app/useUnsavedChangesGuard.tsx` and `components/app/ConfirmLeaveDialog.tsx`. See "Spec and contract issues found" item 13.
- Modify: `i18n/vi.ts` and `i18n/en.ts` (`studio.save.referenceTranscriptRequired`).
- Test: `tests/ui/features/studio/guard.test.tsx`. Port `tests/ui/features/sources/workspace-navigation.test.tsx` into it, then delete that file. P1 has already moved it to `createMemoryRouter`.
- Test: `tests/ui/app/unsaved-changes-guard.test.tsx` (two new cases for `LeaveBlockedError`).

**Interfaces:**
- Consumes `useUnsavedChangesGuard({ dirty, save, discard }): { dialog: ReactNode }` from `@/app/useUnsavedChangesGuard` (P1 file `app/useUnsavedChangesGuard.tsx`). P1 already gives it this behaviour:
  - it blocks only when the pathname changes, so `?panel=` changes never block;
  - when `save()` rejects, it closes the dialog and stays;
  - `discard()` runs before it proceeds;
  - a dirty window close is prevented and opens `ConfirmLeaveDialog intent="close"`, and the window is then destroyed with `native.destroyWindow()`.

  For the test, `createFakeNative({ onCloseRequested, destroyWindow })` is P1's fake. The dialog buttons are "Save and leave", "Discard" and "Stay"; for a window close they are "Save and close", "Discard and close" and "Stay".
- **Why the guard needs one addition.** `saveAll()` resolves `{ ok: true, referenceWaiting: true }` when a reference clip has no transcript: everything else is saved, the clip is not (Task 4), and the studio stays dirty. The guard must not then navigate or close the window, or the clip is lost. Today any rejected `save()` closes the dialog (useUnsavedChangesGuard.tsx `onSaveAndLeave` → `stay()`), so the user would not learn why the leave stopped. P2 adds:
  ```ts
  // app/useUnsavedChangesGuard.tsx — added; the hook's signature is unchanged
  /** Thrown by `save()` when leaving must wait for the user. The dialog stays open (same intent) and shows `message`. */
  export class LeaveBlockedError extends Error { override name = "LeaveBlockedError"; }
  // components/app/ConfirmLeaveDialog.tsx — added optional prop, rendered under the description:
  //   {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
  error?: string | null;
  ```
  Behaviour in `onSaveAndLeave`'s `catch (e)`:
  - `e instanceof LeaveBlockedError`: clear `savingRef`/`saving`, keep the blocker blocked and `closeAsked` as they are, and set the dialog's `error` to `e.message`. If a close was queued during the save (`closeQueuedRef`), switch the dialog to the close wording (`setCloseAsked(true)`, `setLastIntent("close")`) instead of closing. Clear `closeQueuedRef`. Do not navigate and do not call `destroyWindow`.
  - any other error: unchanged (close the dialog and stay).
  - The `error` is cleared when a new Save starts, and by Stay, Discard and `finish()`.
- Produces:
  - `dirty = selectUnsaved(studio, editor)` (a typed AI note counts here, see Task 4).
  - `save`:
    ```ts
    const save = async () => {
      const r = await studio.getState().saveAll();
      if (!r.ok) throw new Error(r.part);                        // the banner names the part (studio.save.stopped)
      if (r.referenceWaiting) throw new LeaveBlockedError(translate("studio.save.referenceTranscriptRequired"));
    };
    ```
  - `discard = () => studio.getState().discardAll()`. This calls `editor.discardDraft()`, which clears this source's stash. It also resets the setup draft, the extraction form, the engine edit, the note and the reference.
  - `{guard.dialog}` is rendered inside `Studio`.
- English and Vietnamese copy:

  | Key | English | Vietnamese |
  |---|---|---|
  | `studio.save.referenceTranscriptRequired` | "Your other changes are saved. The reference clip is not: add what it says (its transcript), or choose Discard to drop it." | "Các thay đổi khác đã được lưu. Đoạn giọng mẫu thì chưa: hãy nhập lời thoại của nó, hoặc chọn Bỏ thay đổi để bỏ nó." |

- [ ] **Step 1: Write the failing tests.**

```ts
// helpers: makeDirty() changes the first "Translated text" field; the studio opens on panel "subtitles".
// renderWithSwitchLink({ api, initial }) returns { user, router } and is defined in this file (see the test that uses it).
async function makeDirty(value = "Bản nháp") {
  fireEvent.change(await screen.findByLabelText("Translated text"), { target: { value } });
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
}
const editorPut = (api: MockApi) => api.calls.filter((c) => c.method === "PUT" && c.path === "/sources/s1/editor");

it("asks before leaving with a dirty draft; Stay keeps the studio", async () => {
  const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
  await makeDirty();
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  await user.click(dialog.getByRole("button", { name: "Stay" }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(location()).toBe("/projects/p1/sources/s1?panel=subtitles");
  expect(screen.getByLabelText("Translated text")).toHaveValue("Bản nháp");
});
it("Save and leave runs the save sequence then navigates", async () => {
  const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  const api = studioApi({ preview: "playable" })
    .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
  const { user, location } = renderStudio({ api, panel: "subtitles" });
  await makeDirty();
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Save and leave" }));
  await waitFor(() => expect(location()).toBe("/projects/p1"));
  expect(editorPut(api)).toHaveLength(1);
});
it("Discard drops the drafts, clears the stash for this source and navigates", async () => {
  const api = studioApi();
  const { user, location } = renderStudio({ api, panel: "subtitles" });
  await makeDirty();
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard" }));
  await waitFor(() => expect(location()).toBe("/projects/p1"));
  expect(localStorage.getItem("frameflow.editor.draft.s1")).toBeNull();
  expect(api.calls.filter((c) => c.method !== "GET")).toEqual([]);
});
it("a clean studio navigates without asking", async () => {
  const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
  await screen.findByLabelText("Translated text");
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  await waitFor(() => expect(location()).toBe("/projects/p1"));
  expect(screen.queryByRole("alertdialog")).toBeNull();
});
it("switching panels never asks", async () => {
  const { user, location } = renderStudio({ api: studioApi(), panel: "subtitles" });
  await makeDirty();
  (document.activeElement as HTMLElement | null)?.blur();
  for (const key of ["2", "4", "5", "6", "1"]) await user.keyboard(key);
  await user.click(screen.getByRole("button", { name: "Audio & voice" }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
});
it("a failed Save and leave stays and names the failed part", async () => {
  const api = studioApi({ preview: "playable" }).fail("PUT", "/sources/s1/editor", { status: 409, code: "REVISION_CONFLICT" });
  const { user, location } = renderStudio({ api, panel: "subtitles" });
  await makeDirty();
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Save and leave" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(location()).toBe("/projects/p1/sources/s1?panel=subtitles");
  expect(screen.getByText(/^Save stopped at subtitles and layout/)).toBeInTheDocument();   // studio.save.stopped with part "editor"
});
it("asks before leaving for another video and starts the next video clean", async () => {   // port of workspace-navigation.test.tsx:22
  const second = fixtureEditorState({ project_id: "p1", source_id: "s2" });
  const api = studioApi()
    .on("GET", "/sources/s2", fx.sourceDetail({ source: { id: "s2", title: "Second video" }, workflow_note: "saved note" }))
    .on("GET", "/sources/s2/editor", second)
    .on("GET", "/sources/s2/preview", fixturePreview(second));
  // Same harness as workspace-navigation.test.tsx:31-33 after P1 moved it to createMemoryRouter: AppProviders + a memory router over
  // projectChildRoutes() under ProjectRoute, with <Link to="/projects/p1/sources/s2?panel=ai">Switch source</Link> beside the routes.
  const { user, router } = renderWithSwitchLink({ api, initial: "/projects/p1/sources/s1?panel=subtitles" });
  await makeDirty("chỉ ở s1");
  await user.click(screen.getByRole("link", { name: "Switch source" }));
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard" }));
  await waitFor(() => expect(router.state.location.pathname + router.state.location.search).toBe("/projects/p1/sources/s2?panel=ai"));
  expect(await screen.findByDisplayValue("saved note")).toBeInTheDocument();
  expect(screen.queryByText("Unsaved changes")).toBeNull();
  expect(localStorage.getItem("frameflow.editor.draft.s1")).toBeNull();
});
it("returns from a dirty studio to Projects even if draft storage is full", async () => {   // port of workspace-navigation.test.tsx:56
  const { user, location } = renderStudio({ api: studioApi().on("GET", "/projects", [fx.project()]), panel: "subtitles" });
  await makeDirty();
  const original = Storage.prototype.setItem;
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (key.startsWith("frameflow.editor.draft")) throw new DOMException("Full", "QuotaExceededError");
    return original.call(this, key, value);
  });
  try {
    await user.click(screen.getByRole("link", { name: "Projects" }));          // the shell's nav item
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(location()).toBe("/projects"));
  } finally { spy.mockRestore(); }
});
it("a window close while dirty is prevented and Discard closes the window", async () => {
  let close!: (e: { preventDefault(): void }) => void | Promise<void>;
  const native = createFakeNative({ onCloseRequested: (h) => { close = h; return Promise.resolve(() => undefined); }, destroyWindow: vi.fn(() => Promise.resolve()) });
  const { user } = renderStudio({ api: studioApi(), panel: "subtitles", native });
  await makeDirty();
  const preventDefault = vi.fn();
  await act(async () => { await close({ preventDefault }); });
  expect(preventDefault).toHaveBeenCalledTimes(1);
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Discard" }));
  await waitFor(() => expect(native.destroyWindow).toHaveBeenCalledTimes(1));
});
it("a typed AI note alone still asks before leaving", async () => {
  const { user } = renderStudio({ api: studioApi({ detail: { workflow_mode: "ai_review", effective_workflow_mode: "ai_review" } }), panel: "ai" });
  await user.type(await screen.findByLabelText(/note/i), "giữ tên riêng");
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
});
const TRANSCRIPT_REQUIRED = "Your other changes are saved. The reference clip is not: add what it says (its transcript), or choose Discard to drop it.";
async function pickReferenceClip(user: ReturnType<typeof renderStudio>["user"]) {
  await user.upload(await screen.findByLabelText("Reference clip (3–15 s)"), new File(["voice"], "voice.wav", { type: "audio/wav" }));   // Task 10's ReferenceVoice
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
}
it("Save and leave keeps the dialog open while a reference clip has no transcript", async () => {
  const api = studioApi({ preview: "playable" });
  const { user, location } = renderStudio({ api, panel: "audio" });
  await pickReferenceClip(user);
  await user.click(screen.getByRole("link", { name: "Back to project" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  await user.click(dialog.getByRole("button", { name: "Save and leave" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent(TRANSCRIPT_REQUIRED);
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
  expect(api.calls.some((c) => c.path === "/sources/s1/voice-reference")).toBe(false);
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument();                       // the clip is still pending
  await user.click(dialog.getByRole("button", { name: "Stay" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(screen.getByLabelText("What the clip says")).toHaveValue("");                   // still there to fill in
  expect(location()).toBe("/projects/p1/sources/s1?panel=audio");
});
it("Save and close keeps the window and the dialog while a reference clip has no transcript; Discard and close then closes", async () => {
  let close!: (e: { preventDefault(): void }) => void | Promise<void>;
  const native = createFakeNative({ onCloseRequested: (h) => { close = h; return Promise.resolve(() => undefined); }, destroyWindow: vi.fn(() => Promise.resolve()) });
  const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "audio", native });
  await pickReferenceClip(user);
  const preventDefault = vi.fn();
  await act(async () => { await close({ preventDefault }); });
  expect(preventDefault).toHaveBeenCalledTimes(1);
  const dialog = within(await screen.findByRole("alertdialog"));
  await user.click(dialog.getByRole("button", { name: "Save and close" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent(TRANSCRIPT_REQUIRED);
  expect(native.destroyWindow).not.toHaveBeenCalled();
  expect(dialog.getByRole("button", { name: "Discard and close" })).toBeEnabled();      // still the close wording
  await user.click(dialog.getByRole("button", { name: "Discard and close" }));
  await waitFor(() => expect(native.destroyWindow).toHaveBeenCalledTimes(1));
});
```

  Add to `tests/ui/app/unsaved-changes-guard.test.tsx` (its `setup()` helper is at :13-24; import `LeaveBlockedError` from `@/app/useUnsavedChangesGuard`):

```ts
it("a save that throws LeaveBlockedError keeps the dialog open with its message and stays", async () => {
  const s = setup({ save: vi.fn(() => Promise.reject(new LeaveBlockedError("Add the transcript first."))) });
  await s.user.click(screen.getByRole("link", { name: "Leave" }));
  await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Add the transcript first.");
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  expect(s.router.state.location.pathname).toBe("/studio");
  await s.user.click(screen.getByRole("button", { name: "Discard" }));
  expect(await screen.findByText("Other page")).toBeVisible();
  expect(s.discard).toHaveBeenCalledTimes(1);
});
it("a blocked Save and close keeps the window open and the close wording", async () => {
  const s = setup({ save: vi.fn(() => Promise.reject(new LeaveBlockedError("Add the transcript first."))) });
  const e = await s.close();
  expect(e.preventDefault).toHaveBeenCalled();
  await s.user.click(await screen.findByRole("button", { name: "Save and close" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Add the transcript first.");
  expect(s.native.destroyWindow).not.toHaveBeenCalled();
  await s.user.click(screen.getByRole("button", { name: "Stay" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(screen.queryByRole("alert")).toBeNull();                                          // the message is cleared with the dialog
});
```

  The existing case `a failed save keeps the user on the page with the dialog closed` (plain `Error`) must still pass unchanged.

- [ ] **Step 2: Run** `pnpm --filter desktop test studio/guard unsaved-changes-guard`. Expected: FAIL (`LeaveBlockedError` is not exported, and the studio has no guard yet).
- [ ] **Step 3: Implement** the guard addition first, then the studio wiring.
- [ ] **Step 4: Run** the same command. Expected: PASS, including every existing case in `unsaved-changes-guard.test.tsx`. Then run `git rm tests/ui/features/sources/workspace-navigation.test.tsx`.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/studio apps/desktop/src/app/useUnsavedChangesGuard.tsx apps/desktop/src/components/app/ConfirmLeaveDialog.tsx apps/desktop/src/i18n tests/ui/features/studio tests/ui/app/unsaved-changes-guard.test.tsx tests/ui/features/sources/workspace-navigation.test.tsx
git commit -m "feat(studio): unsaved-changes guard; a pending reference clip blocks the leave"
```

---

### Task 15: Redirects, removal of the old pages and CSS, test sweep

**Files:**
- Modify: `projectChildRoutes()` in `app/router.tsx`. The `sources/:sourceId` route keeps `handle={{ focus: true }}`. Its children become:
  - `index` → `StudioRoute`;
  - `setup` → `<LegacySourceRedirect panel="regions" />`;
  - `extraction` → `<LegacySourceRedirect panel="subtitles" />`;
  - `editor` → `<LegacySourceRedirect panel="subtitles" />`;
  - `logs` → `<LegacySourceRedirect panel="logs" />`.

  The pathless `SourceLayout` wrapper is removed. `LegacySourceRedirect` covers every link P3's `SourceCard` still renders (`paths.setup`, `paths.extraction`, `paths.editor`, `paths.editor` + `?view=approve`); the card itself is not changed.
- Create: `LegacySourceRedirect` in `features/studio/StudioRoute.tsx`.
- Delete:
  - `features/sources/{SourceLayout,VideoSetupPage,ExtractionSetupPage,SourceLogsPage}.tsx`;
  - `features/editor/{EditorPage,ApproximationNotice,OverlayInspector,AudioInspector}.tsx`;
  - `features/ai/ApprovalPage.tsx`;
  - the five stylesheets: `features/sources/{video-setup.css,workspace-repair.css,extraction-logs.css}`, `features/editor/editor-inspectors.css` and `features/ai/ai-run.css`. Also remove their five `@import … layer(legacy)` lines from `styles/index.css`.
- **Every importer of a deleted file**, from `rg` over `apps/desktop/src` and `tests/ui` on the P1 branch (feat/ui-redesign @ 659b65b), and where it is migrated. Imports between files deleted together (e.g. `ExtractionSetupPage` → `SourceLayout`'s `WorkspaceActions`, `EditorPage` → `ApproximationNotice`/`ApprovalPage`/`OverlayInspector`/`AudioInspector`) go away with them.

  | Deleted file | Importer | Migration, and the task that does it |
  |---|---|---|
  | `SourceLayout`, `VideoSetupPage` (`VideoSetupRoute`), `ExtractionSetupPage`, `SourceLogsPage`, `EditorPage` (`EditorRoute`) | `apps/desktop/src/app/router.tsx:21-28, 63-68` | Route children switch to `StudioRoute` + `LegacySourceRedirect` and the imports are removed (this task). |
  | `VideoSetupPage` | `tests/ui/features/sources/video-setup.test.tsx:5` | Keep the model `describe` (:29-101); drop the page `describe`s (:103-185, :186-end, ported in Tasks 7, 10, 13) and the `VideoSetupPage` import, plus imports only they used (this task). |
  | `VideoSetupPage` (`VideoSetupRoute`) | `tests/ui/features/sources/video-setup-modes.test.tsx:4` | Fully ported (Tasks 7, 10, 11); `git rm` (this task). |
  | `EditorPage` | `tests/ui/features/editor/voice-progress.test.tsx:3` | Fully ported (:13 in Task 6, :52 and :68 in Task 10); `git rm` (this task). |
  | `EditorPage` | `tests/ui/features/ai/ai-run-panel.test.tsx:3` (tests :72, :115) | Migrated to `ai-panel.test.tsx`; tests and import removed in Task 11. |
  | `EditorPage` | `tests/ui/features/editor/layout-conflict.test.tsx:3` | Ported to `banners.test.tsx`; `git rm` in Task 13. |
  | `EditorPage`, `ApprovalPage` | `tests/ui/features/ai/approval-page.test.tsx:3` | Eight tests ported in Task 11, the two lock tests in Task 13; `git rm` in Task 13. |
  | `ApproximationNotice` | `tests/ui/features/editor/preview-components.test.tsx:13` (describe :203-224) | Migrated to `stage.test.tsx`; describe and import removed in Task 6. The file stays for its other tests. |
  | `ApproximationNotice`, `AudioInspector`, `OverlayInspector` | `tests/ui/features/editor/inspector-components.test.tsx:4,5,13` | Ported tests removed in Tasks 7 (overlay, recalculate), 9 (:76, :91) and 10 (:18, :40, :187, :210); the emptied file is `git rm`'d in Task 10. |
  | `SourceLayout`, `VideoSetupPage`, `ExtractionSetupPage`, `EditorPage`, `ApproximationNotice`, `ApprovalPage`, `OverlayInspector`, `AudioInspector` | `apps/desktop/eslint.config.js` `LEGACY_UNTRANSLATED` entries | Remove every entry for a deleted file that an earlier task has not already removed (this task). |
  | the five stylesheets | `apps/desktop/src/styles/index.css` `@import … layer(legacy)` lines | Remove the five lines (this task). |
  | the five stylesheets | `tests/ui/styles/stylesheet.test.ts:9-12` (`LEGACY_ORDER`, asserted at :38) | Remove the five paths from `LEGACY_ORDER`, keeping the others in order (this task; P1's test, changed only in that constant). |

  Nothing in `apps/desktop/src/app/routes.tsx` or `components/app/*` imports these files; `workspace-navigation.test.tsx` imports none of them (it is removed in Task 14 anyway).
- Modify these tests:
  - `tests/ui/features/sources/video-setup.test.tsx`: keep the model `describe` (:29-101) and drop the page `describe`s, which are now ported.
  - Delete `tests/ui/features/sources/video-setup-modes.test.tsx` and `tests/ui/features/editor/voice-progress.test.tsx`; both are fully ported.
  - Update the location expectation at `tests/ui/features/jobs/batch-review.test.tsx:98`, which goes through `renderApp` and so follows the redirect.
  - Leave `tests/ui/features/sources/library.test.tsx:71,81,104` alone: they use `renderWithApi`, whose router is a single `*` route (render-with-api.tsx:24), so no redirect runs and the old paths stay correct there. Card links landing in the studio are covered by the `renderApp`-based `old card links still land in the studio` test below.
  - Leave `tests/ui/app/sidecar-gate.test.tsx:217` alone: `/sources/s1/editor` there is an API path, not a route.
- Test: `tests/ui/features/studio/redirects.test.tsx`, `tests/ui/features/studio/vi-locale.test.tsx`

**Interfaces:**
- Produces: `LegacySourceRedirect({ panel }: { panel: StudioPanel })`. It renders:

  ```tsx
  <Navigate replace to={paths.source(projectId, sourceId, searchParams.get("view") === "approve" ? "ai" : panel)} />
  ```

- [ ] **Step 1: Write the failing tests.**

```ts
it.each([
  ["/projects/p1/sources/s1/setup", "/projects/p1/sources/s1?panel=regions"],
  ["/projects/p1/sources/s1/extraction", "/projects/p1/sources/s1?panel=subtitles"],
  ["/projects/p1/sources/s1/editor", "/projects/p1/sources/s1?panel=subtitles"],
  ["/projects/p1/sources/s1/editor?view=approve", "/projects/p1/sources/s1?panel=ai"],
  ["/projects/p1/sources/s1/logs", "/projects/p1/sources/s1?panel=logs"],
])("redirects %s to %s", async (from, to) => {
  const { location } = renderApp({ route: from, api: studioApi() });
  await waitFor(() => expect(location()).toBe(to));
});
// The links P3's SourceCard renders today (source-card-modes.test.tsx:52,116; library.test.tsx:230-231) and where each must land.
const CARD_LANDS: Record<string, string> = {
  "/projects/p1/sources/s1/setup": "/projects/p1/sources/s1?panel=regions",
  "/projects/p1/sources/s1/editor": "/projects/p1/sources/s1?panel=subtitles",
  "/projects/p1/sources/s1/extraction": "/projects/p1/sources/s1?panel=subtitles",
  "/projects/p1/sources/s1/editor?view=approve": "/projects/p1/sources/s1?panel=ai",
};
it("old card links still land in the studio", async () => {
  const summary = fx.sourceSummary({
    effective_workflow_mode: "ai_auto", workflow_mode: "ai_auto", active_extraction_status: "complete", workflow_status: "awaiting_approval",
    ai_run: { id: "r1", mode: "ai_auto", state: "completed", step: "tool", detail: "", turn_count: 1, max_turns: 40 },
  });
  const card = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
  const hrefs = [...new Set(Array.from(card.container.querySelectorAll("a[href]"), (a) => a.getAttribute("href")!))]
    .filter((href) => href.startsWith("/projects/p1/sources/s1"));
  card.unmount();
  expect(hrefs).toEqual(expect.arrayContaining(["/projects/p1/sources/s1/setup", "/projects/p1/sources/s1/editor?view=approve"]));
  for (const href of hrefs) {
    expect(CARD_LANDS[href]).toBeDefined();                                                // a new card link needs a row above
    useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();   // as source-card-modes.test.tsx:13
    const app = renderApp({ route: href, api: studioApi() });
    await waitFor(() => expect(app.location()).toBe(CARD_LANDS[href]));
    expect(await screen.findByRole("toolbar", { name: "Studio panels" })).toBeInTheDocument();   // the studio rail, not an old page
    app.unmount();
  }
});
```

```ts
// vi-locale.test.tsx
it("renders the studio in Vietnamese with no English UI copy", async () => {
  renderStudio({ api: studioApi(), locale: "vi" });
  for (const name of ["Vùng & che", "Kiểu chữ", "Phụ đề", "Âm thanh & giọng", "AI", "Nhật ký"])
    expect(await screen.findByRole("button", { name })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Lưu" })).toBeInTheDocument();             // studio.topbar.save
  for (const name of ["Save", "Undo", "Redo", "More actions", "Regions & masks", "Subtitles", "Audio & voice", "Logs"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(document.body).not.toHaveTextContent(/\b(Save|Saved|Subtitles|Unsaved changes|Start processing|Regions & masks|Text style)\b/);
});
```

  Update this one existing expectation (library.test.tsx is not changed, see Files above):

  | Test | New expected location |
  |---|---|
  | batch-review.test.tsx:98 | `/projects/p1/sources/s2?panel=regions` |

- [ ] **Step 2: Run** `pnpm --filter desktop test redirects vi-locale library batch-review stylesheet`. `library` is run to confirm its unchanged expectations still pass.

  Expected: FAIL, because the old routes still render the old pages.
- [ ] **Step 3: Implement.** First, before deleting anything, list the importers again and compare them with the table in Files:

```bash
rg -ln "SourceLayout|VideoSetupPage|VideoSetupRoute|ExtractionSetupPage|SourceLogsPage|EditorPage|EditorRoute|ApproximationNotice|ApprovalPage|OverlayInspector|AudioInspector|WorkspaceActions|video-setup\.css|workspace-repair\.css|extraction-logs\.css|editor-inspectors\.css|ai-run\.css" apps/desktop/src tests/ui
```

  Expected at this point (Tasks 6-14 already removed the rest): the files being deleted in this task, `app/router.tsx`, `styles/index.css`, `eslint.config.js`, `tests/ui/styles/stylesheet.test.ts`, `tests/ui/features/sources/video-setup.test.tsx`, `video-setup-modes.test.tsx` and `tests/ui/features/editor/voice-progress.test.tsx`. Any other path is an importer the table missed: migrate it first, and add a row.

  Then migrate those importers as the table says, switch the route children, delete the files and remove the `@import` lines. Then check for leftovers:

```bash
cd apps/desktop/src
rg -n "SourceLayout|VideoSetupRoute|VideoSetupPage|ExtractionSetupPage|SourceLogsPage|EditorRoute|EditorPage|ApprovalPage|ApproximationNotice|WorkspaceActions" . && exit 1
rg -n "video-setup\.css|workspace-repair\.css|extraction-logs\.css|editor-inspectors\.css|ai-run\.css" . && exit 1
BASE=$(git merge-base HEAD main)
git show "$BASE":apps/desktop/src/features/editor/editor-inspectors.css "$BASE":apps/desktop/src/features/sources/video-setup.css \
  "$BASE":apps/desktop/src/features/ai/ai-run.css "$BASE":apps/desktop/src/features/sources/extraction-logs.css \
  "$BASE":apps/desktop/src/features/sources/workspace-repair.css \
  | grep -oE '\.[a-z][a-z0-9-]+' | sort -u | tr -d . > /tmp/legacy-classes.txt
rg -n -w -f /tmp/legacy-classes.txt -g '*.tsx' features/studio features/editor features/ai lib/ui/FramePicker.tsx lib/ui/RegionEditor.tsx lib/ui/JobProgress.tsx \
  features/sources/WorkflowModePicker.tsx features/sources/AIChosenSettings.tsx features/sources/VoiceEngineField.tsx | rg className && exit 1
```

  Expected: no output. One exception: the `breadcrumb-parent` marker class in `StudioCrumbs.tsx` is a P1 shell hook (see "Needed from P1"), not a legacy style. If it is in the class list, filter it out of `/tmp/legacy-classes.txt` first.
- [ ] **Step 4: Run the full gate.**
  - `pnpm --filter desktop test`: all tests pass.
  - `pnpm --filter desktop lint`: 0 errors (no JSX literals, no arbitrary values).
  - `pnpm --filter desktop build`: exit 0.
  - `make check`: green.

  Then do a real-app smoke pass on macOS ("FrameFlow app auto-drive"), in light and dark mode and in `vi` and `en`. Check that:
  - for each video state, the primary action matches the rule table;
  - the stage switches from picker to canvas once the download finishes;
  - closing a dirty studio works for each choice: Save, Discard and Stay.
- [ ] **Step 5: Commit**

```bash
git add -A apps/desktop/src apps/desktop/eslint.config.js tests/ui
git commit -m "feat(studio): redirect old source routes, remove old pages and their CSS"
```

---

## Needed from P1 beyond the contract and the P1 plan

1. **Keep the shell's `group-has-[.breadcrumb-parent]` variant.** P1 Task 12 says "P2 drops it with `SourceLayout`". The studio keeps using the same mechanism: its back link is portalled into `NavigationSlot` and carries the `breadcrumb-parent` marker. That way the shell topbar, which P1 still renders in focus mode, shows a single breadcrumb, "Workspace / Project / Batch / Video". If P1 would rather hide the shell topbar in focus mode, `StudioCrumbs` renders inline instead, and the marker goes away.
2. **The shell's `area` label must render nothing on the studio index route.** Today it is derived from the old sub-route names, so it would otherwise add a stray "Setup"/"Editor" crumb.

## Spec and contract issues found

1. **The rebase path the spec cites does not exist.** Spec:314 says to rebase via "the editor store's existing server-ahead / reload-keeping-draft path". There is no such path:
   - store.ts:130-131 only sets `serverAhead: true`;
   - a later save then fails its CAS check (store.ts:256-276).

   Task 2 adds `rebaseOnto`.
2. **The trigger "until a preview manifest exists" never fires.** Spec:288-292 uses it, but `GET /sources/{id}/preview` returns a manifest for every existing source (engine `services/editor/preview.py:100-115`, `api/routes/editor.py:56-59`). EditorPage.tsx:200 only fails on a load error.

   The plan defines "preview exists" as `playback !== null && geometry !== null` (Task 3).
3. **`localization_settings` has two owners.** Spec:300-305 gives a single owner only to `render_spec`. But `localization_settings` is also sent by both setup (video-setup-model.ts:138) and the editor (model.ts:576-577). The plan applies the same owner rule to it.
4. **The rebase list misses the extraction config.** Spec:306-313 rebases only the editor and reference state. But the setup PUT also writes the extraction `mode` and `region = subtitle_box`, and bumps the config revision (engine `services/setup.py:105-123, 189-205`).

   The plan also rebases the extraction form, and makes the Subtitles panel the only place to change the mode. The OCR region itself is derived from the subtitle box (item 14).
5. **"Font" and "position" have no control today.** Spec:249 lists them, but neither Setup nor Editor has a font-family or position control (VideoSetupPage.tsx:241-255, SubtitleInspector.tsx:305-328). Font family is edited only in presets (preset-form.ts:9).

   The plan keeps the existing controls and adds none, per the non-goal "no new features".
6. **Rule 7 does not match AI modes today.** The spec says rule 7 opens `PipelineStartDialog`. In AI modes, today's "Bắt đầu" starts directly with `until: "preview_rendered"` (VideoSetupPage.tsx:624-627). The plan keeps that.
7. **The spec does not cover `ai_auto` in the studio.** Today, Setup hides its whole form in `ai_auto` (VideoSetupPage.tsx:178-191). Until processing starts, the plan shows `AIChosenSettings` in place of the Regions/Text forms.
8. **Every new video would count as dirty.** Extraction "dirty" includes `savedRevision === null` (ExtractionSetupPage.tsx:95). Under the guard, that would prompt before leaving every new video.

   The plan excludes that case from `dirty`. Save can still create the config.
9. **`PipelineStartDialog.tsx` has no owner.** It is shared by P2 and P3 (SourceCard.tsx:33, BatchReviewPage.tsx:18), but neither the contract's ownership table nor its amendment lists it. P2 uses it unchanged.
10. **P2 has to edit one test that P3 owns.** `tests/ui/features/jobs/batch-review.test.tsx:98` asserts an old location through `renderApp`, so the redirect changes it. P2 updates only that expectation.

    `tests/ui/features/sources/library.test.tsx:71,104` are not affected: they use `renderWithApi`, whose router is one catch-all route, so no redirect runs. P2 does not change them. The contract's cross-owned-tests note is corrected to match.
11. **Discard cannot clear the stash today.** Spec:331 says "Discard … clears the editor stash", but `dispose()` re-stashes a dirty draft (store.ts:83-88, 357-363). Task 2 adds `discardDraft()`.
12. **P1 removes a variant the studio still relies on.** The P1 plan (Task 12 rule, line 1081) removes the shell's `.breadcrumb-parent` variant along with `SourceLayout`, but the studio needs it. See "Needed from P1" item 1.
13. **The guard cannot keep its dialog open after a save.** The contract fixes `save(): Promise<void>`, and P1's hook closes the dialog on any rejection. "Save and leave" with a reference clip that has no transcript would then either drop the clip (resolve and leave) or close the dialog with no reason given. Task 14 adds `LeaveBlockedError` and an optional `ConfirmLeaveDialog` `error` line. The hook's signature, its other behaviour and P1's tests are unchanged, so the contract's "stay as specified" still holds for every existing caller.
14. **The OCR region and the subtitle box are one value in the engine, two in today's UI.** The engine rewrites `config.region` to the subtitle box on every setup save and rejects a different `extraction_region` (services/setup.py:105-123, 156, 189-205), while ExtractionSetupPage lets the user draw a separate region that the next setup save silently overwrites. The studio derives the region from the subtitle box (`extractionValue`, Task 4), so the setup and editor owners can never send two different values. Consequence: the separately drawn "OCR search area" goes away; "Draw OCR search area" draws the subtitle box, and RapidOCR still scans the full frame for captions that move (ExtractionSetupPage.tsx:194). **Owner-approved on 2026-12-23** ("Dùng chung ô phụ đề"): the OCR region is derived from the subtitle box, and losing the separate OCR area is accepted.
