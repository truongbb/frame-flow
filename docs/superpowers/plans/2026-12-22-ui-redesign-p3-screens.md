# UI Redesign Phase 3 — Other Screens Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild projects, the project library, batch intake and review (with `SourceCard`), presets, settings, diagnostics, the jobs UI and the model onboarding dialog on the Phase 1 design system and i18n layer, with their information architecture unchanged.

**Architecture:** Each screen keeps its data flow, its stores and its API calls. Only the view layer changes:
- legacy class names give way to `components/ui` (shadcn), `components/app` primitives and Tailwind token utilities;
- every string goes through `useT()` in components, or `translate()` in plain modules whose exported signatures P2 also consumes.

Task 1 restyles the shared P3-owned `lib/ui` pieces (`ErrorBanner`, `Pagination`) and adds three primitives that the contract does not list. The screen tasks then run in parallel, each inside its own message sub-namespace. Task 11 deletes the stylesheet P3 fully replaces and adds a guard test against legacy styling.

**Tech Stack:** React 19.2, react-router 7 (data router from P1), zustand 5, Tailwind v4, shadcn/ui new-york-v4 (Radix), `lucide-react` 1.88 through `components/app/icons.ts`, sonner (through `notify`), vitest + Testing Library (jsdom), pnpm via corepack.

**Spec:** `docs/superpowers/specs/2026-12-22-ui-redesign-design.md` (sections 1, 2, 5 and 6).
**Contract:** `docs/superpowers/plans/2026-12-22-ui-redesign-contract.md`, including "Amendments after plan review". Contract names are used verbatim.
**P1 plan (exact names):** `docs/superpowers/plans/2026-12-22-ui-redesign-p1-foundation.md`, Tasks 5, 7, 8, 9, 10 and 14.

Paths are relative to `apps/desktop/src`, unless they start with `tests/`, `docs/`, `engine/` or `apps/`.

**Prerequisite:** Phase 1 is merged. It provides:
- `components/ui/*` and `components/app/{IconButton,Field,FieldPair,Section,Toolbar,PageHeader,EmptyState,StatusBadge,ThemeSwitch,LanguageSwitch}`, with `Icons`, `IconName` and `LucideIcon` from `components/app/icons.ts`;
- the i18n layer: `useT`, `useLocale`, `translate`, `translateIn`, `hasMessage`, `setActiveLocale` and `T` from `@/i18n`; `formatBytes`, `formatDurationMs`, `formatUtc` and `formatDateTime` from `@/i18n/format`; `errorMessage`, `jobStepLabel`, `jobKindLabel(t, kind)`, `jobStateLabel(t, state)` and `diagnosticText` from `@/i18n/engine`;
- `features/settings/GeneralSection.tsx`, registered first in `SettingsPage`;
- the data router;
- `styles/index.css`, holding every legacy stylesheet `@import` (P1 removed the `import "…css"` lines from 15 P2/P3 files);
- the `LEGACY_UNTRANSLATED` allow-list in `apps/desktop/eslint.config.js`;
- the test helpers `renderApp({ …, locale })` and `renderWithApi(…)` with a locale option (both default `"en"`), and `renderWithLocale(ui, { locale }) → { …, user }`.

## Global Constraints

- **Type scale only:** `text-xs` 11px, `text-sm` 12px, `text-base` 13px, `text-md` 14px, `text-lg` 16px, `text-xl` 20px, `text-2xl` 24px (empty-state headings only). Page titles use `text-xl`. Section and panel titles use `text-lg`.
- **Banned in `className`:** arbitrary values (`text-[13.5px]`, `p-[7px]`), which lint enforces. Spacing is the 4px grid (`--spacing: 4px`).
- **Radii:** `rounded-sm` for chips, `rounded-md` for controls, `rounded-lg` for cards and panels, `rounded-xl` for dialogs.
- **Control heights:** `h-7` for dense controls (`Button size="sm"`, `IconButton size="sm"`), `h-8` by default, `h-9` for primary page actions (`Button size="lg"`).
- **Colours:** token utilities only (`bg-surface`, `bg-surface-2`, `border-border`, `text-muted`, `text-text-strong`, `bg-accent-tint`, `text-danger`, `bg-warn-bg`, …). No stock shadcn colour names (`bg-primary`, `bg-accent`, `text-muted-foreground`), and no hex values in JSX.
- **No hard-coded user-visible strings.** Every string goes through `t()`, or `translate()` in non-React modules. `vi` is the source of truth, and `en` is typed `satisfies Messages`. The parity test stays green. When a task translates a file, the same commit removes it from `LEGACY_UNTRANSLATED`.
- **Where P3 adds keys:**
  - only under `projects`, `library`, `batch`, `presets`, `settings` and `diagnostics`;
  - plus `common.screens.*` (the contract's rule for `common`: appended at the end with a unique prefix).
  - P1's existing keys are reused, never redefined: `common.{save,cancel,close,discard,retry,back,more,loading,details}`, `nav.settingsSections.*`, `jobs.kinds.*`, `jobs.states.*`, `errors.*` and `diagnostics.codes.*`.
  - Job UI copy that P1 does not cover lives in `batch.jobs.*`.
- **Copy values:** `en` values are today's English literals verbatim, so English assertions keep working. Today's Vietnamese literals become the `vi` values verbatim, and the owning task lists their `en` values.
- **Icon-first actions:** every icon-only control is an `IconButton` (tooltip and `aria-label` from `label`). Text stays on primary actions, destructive confirmations and form labels.
- **Forms:**
  - the label sits above the control in one column (`Field`; linking `help` through `aria-describedby` is the caller's job);
  - short related fields go in a `FieldPair`;
  - groups are titled `Section`s with an icon;
  - the left edges of the controls in a panel line up.
- **Icons:** features import them from `@/components/app/icons` (`Icons.*`). New entries are added only in Task 1, and existing entries are never changed.
- **Migrated files** use no legacy class names (`button`, `form-input`, `page-heading`, `settings-section`, `tone-pill`, `chip`, `empty-state`, …).
- **Dialogs:**
  - destructive confirmations use `components/app/ConfirmDialog` (Radix `AlertDialog`, role `alertdialog`);
  - forms and acknowledgements use `components/ui/dialog` (role `dialog`);
  - every overlay uses P1's shared `z-100` layer; no task sets its own overlay z-index.
- **Pickers:** there is no Combobox. Dropdowns use `components/app/NativeSelect` (Task 1).
- **Locale-aware formatting:** dates, sizes, durations and amounts use `@/i18n/format` and `Intl.NumberFormat(locale, …)`. Nothing passes a hard-coded `"en"` locale.
- **Engine text:** errors map through `errorMessage` (`errors.<CODE>`), job steps through `jobStepLabel`, and diagnostics through `diagnosticText` (`diagnostics.codes.<CODE>`). Unknown engine text is shown as received, never dropped.
- **Routes and query values:**
  - keep every route path, every `?view=` value (`recent|downloading|rendering`) and every `?section=` id (`general|providers|workflow|ai-connections|cookies|tools|models|pending|about`);
  - `/settings` without `?section` still opens `providers`;
  - do not use `paths.source` (P2 adds it in parallel); keep `paths.setup/extraction/editor/logs`, which P2 redirects.
- **Exported signatures P2 files consume stay unchanged:**
  - `ErrorBanner` props;
  - `JobActions` props;
  - `PipelineStartDialog` props;
  - `GlossaryEditor`, `glossaryFromRows`, `glossaryRowErrors(rows)` and `rowsFromGlossary`;
  - `DEFAULT_RENDER_SPEC`;
  - `WORKFLOW_MODES` (shape `{ value; label; help }[]`) and `workflowModeLabel(mode)`;
  - `features/jobs/states.ts` `jobStateLabel(state)`, `jobKindLabel(kind)`, `attentionLabel(reason)`, `JOB_TERMINAL_OR_REVIEW`, `ACTIVE_JOB_STATES` and `BATCH_TERMINAL`;
  - `SidecarGate`, `EngineGate`, `RestartEngineButton({ className? })`, `refreshSidecarConnection`, `MAX_ENGINE_RESTARTS` and `ENGINE_RETRY_DELAY_MS`.
- **Files P3 must not edit:** P1-owned files (`components/ui/*`, P1's `components/app/*`, `i18n/{index,types,store,format,engine}.*`, `app/{AppShell,router,routes}.tsx`), P2-owned files (`lib/ui/{JobProgress,FramePicker,RegionEditor}.tsx`, the studio, the editor, AI, `features/sources/{SourceLayout,VideoSetupPage,ExtractionSetupPage,SourceLogsPage,video-setup-model,…}`), and `features/settings/GeneralSection.tsx`. The only exceptions are the edits a task names:
  - new files in `components/app/`;
  - new entries in `icons.ts`;
  - keys in `vi.ts`/`en.ts`;
  - path removals in `LEGACY_UNTRANSLATED`;
  - one `@import` line in `styles/index.css` (Task 11).
- **Unsaved-changes guard:** it is in scope for the studio (P2). P3 screens keep their drafts as today and do not wire it.
- **Out of scope:** engine or API changes, new product features, new themes, a version bump.
- **Codex gate:** each task's diff gets `/codex:review --wait` before its commit counts as done (contract amendment; `~/.claude/CODEX-REVIEW.md`).
- **Commits** end with the trailer `Co-Authored-By: Claude <noreply@anthropic.com>`.

## Review Focus

1. **Switching language while a form holds unsaved edits** (the provider draft in Settings, a preset draft). Labels re-render in the new language and typed values survive. Test: Task 5, "keeps the provider draft when the language changes".
2. **Engine errors with codes the UI does not know, or with engine-specific detail text.** A known code shows its translated headline *and* the engine's own message. An unknown code shows the raw message. Nothing is dropped. Test: Task 1, `ErrorBanner` tests.
3. **Pressing Escape on a confirmation while its request is in flight.** The dialog stays open and `onCancel` is not called, as with today's `Modal busy`. Test: Task 1, "ignores Escape while pending".
4. **Counts of 0, 1 and many in sentences.** "Started 1 video" / "Started 2 videos", "{n} models already installed": English uses the plural forms, and nothing shows "1 videos". Test: Task 10, "reports started counts with plural forms".
5. **Vietnamese number and date formats.** Amounts and dates follow the `vi` locale: a decimal comma, and no hard-coded `"en"` (today `ProvidersSection.tsx:26` `formatAmount` and `lib/format.ts:22` `formatUtc` both use `"en"`). Test: Task 5, "formats provider amounts in the active locale".

---

## Execution order and parallelism

```
Task 1 (ErrorBanner, Pagination, P3 primitives, catalogue scaffold, icons) ── sequential, blocks everything
 ├─ Task 2  Jobs UI pieces ─────────────┬─ Task 6  Settings: cookies, tools, models, pending, about, onboarding   (after 2)
 │                                      ├─ Task 9  SourceCard and pipeline stages                                (after 2)
 │                                      ├─ Task 8  Project library page                                          (after 2 AND 3)
 │                                      └─ Task 10 Batch intake, batch review, BatchSources                      (after 2 AND 3)
 ├─ Task 3  Projects ───────────────────── also blocks Tasks 8 and 10 (DeleteWorkspaceButton)
 ├─ Task 4  Presets                                     (independent)
 ├─ Task 5  Settings shell, providers, AI connections, workflow (independent)
 └─ Task 7  Diagnostics, models folder, SidecarGate     (independent)
Task 11 Legacy CSS deletion, guard test, full check, visual pass ── after all of the above
```

- **Independent after Task 1:** Tasks 2, 3, 4, 5 and 7 touch disjoint source files.
- **Independent after Task 2:** Tasks 6 and 9.
- **After Tasks 2 and 3:** Tasks 8 and 10. Both render Task 3's restyled `DeleteWorkspaceButton` (header and row actions) and assert its `IconButton` tooltip and `alertdialog` confirmation, so they start only once Task 3 has merged. Tasks 8 and 10 are then independent of each other and of Tasks 6 and 9.
- `SourceCard` props do not change, so Task 10 does not wait for Task 9.
  - One soft link: Task 9's Vietnamese mode-help assertion needs Task 5's `WORKFLOW_MODES` getters. Run that single test after Task 5 merges.
- **Shared files** between parallel tasks:
  - `i18n/vi.ts` and `i18n/en.ts`. Task 1 creates every P3 sub-object, so each later task edits only inside its own sub-object.
  - `apps/desktop/eslint.config.js`. Each task removes only its own lines from `LEGACY_UNTRANSLATED`.
  - On a merge conflict in either file, keep both sides (the union of added keys and of removed lines).
- **Shared with P2 (implemented in parallel):**
  - P2 edits exactly one line of P3's tests: the location expectation at `tests/ui/features/jobs/batch-review.test.tsx:98`, which renders through `renderApp`, so P2's redirects change it (contract, "Cross-owned tests"). Task 10 edits other lines of that file. Before Task 10 starts, rebase onto P2's latest commit. P3 never edits line :98, and on a conflict there keeps P2's version.
  - `tests/ui/features/sources/library.test.tsx:71,104` are **not** touched by P2. They render through `renderWithApi`, whose router is a single catch-all route (`tests/ui/support/render-with-api.tsx:24`), so no redirect runs and those expectations stay valid. Tasks 8 and 9 own `library.test.tsx` outright and need no P2 rebase.
  - `features/sources/PipelineStartDialog.tsx` is **P3-owned** (Task 2), although it sits next to P2's source files. P2 consumes it with unchanged props and does not edit it.

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `lib/ui/ErrorBanner.tsx` (P3-owned) | Translated API error alert, restyled; props unchanged | 1 |
| `lib/ui/Pagination.tsx` (P3-owned) | The list pager, translated and restyled; exports unchanged | 1 |
| `components/app/ConfirmDialog.tsx` (new, P3-added) | `AlertDialog` confirmation that ignores dismiss while pending | 1 |
| `components/app/LoadingState.tsx` (new, P3-added) | `role="status"` spinner with a label | 1 |
| `components/app/NativeSelect.tsx` (new, P3-added) | Native `<select>` styled like `Input` (keeps `""` values and `selectOptions` tests) | 1 |
| `components/app/icons.ts` | P3 entries appended | 1 |
| `i18n/vi.ts`, `i18n/en.ts` | P3 sub-objects | 1, then every task |
| `features/jobs/{states,status-tones}.ts` | Label functions read the catalogue | 2 |
| `features/jobs/{JobActions,RetryDialog}.tsx`, `features/sources/PipelineStartDialog.tsx` | Restyled, translated | 2 |
| `features/projects/*`, `lib/ui/WorkspaceIllustration.tsx` (P3-owned) | Projects screens | 3 |
| `features/presets/*` | Presets list and editor, asset fields, validators | 4 |
| `features/settings/{SettingsPage,ProvidersSection,AIConnectionsSection,WorkflowSection,workflow-modes}.*` | Settings shell and first sections | 5 |
| `features/settings/{SourceCredentialsSection,ToolsSection,ModelsSection,PendingChargesSection,AboutSection,ModelOnboarding}.tsx` | Remaining sections and the onboarding dialog | 6 |
| `features/diagnostics/*`, `app/SidecarGate.tsx` (P3-owned) | Diagnostics, models folder, engine restart button, engine gate | 7 |
| `features/sources/LibraryPage.tsx` | Project batch library | 8 |
| `features/sources/{SourceCard.tsx,pipeline-stages.ts,labels.ts}` | Video card | 9 |
| `features/sources/{BatchIntakePage,BatchSources}.tsx`, `features/sources/intake-rows.ts`, `features/jobs/BatchReviewPage.tsx` | Batch intake and review | 10 |
| `app/workspace-settings.css` (deleted), `tests/ui/app/p3-no-legacy.test.ts` (new) | Clean-up and guard | 11 |

## i18n conventions for this phase

**Sub-objects created by Task 1** (each with a real `title` key, so no object is empty):

| Namespace | Sub-objects |
|---|---|
| `common.screens` | `dismiss, diagnosticId, errorUnknown, engineDetail, saving, saved, delete, deleting, remove, unsavedChanges, checkAgain, openFolder, chooseFolder, none, default`; `pagination.{nav, range, empty, rowsPerPage, first, previous, next, last, page, records}` |
| `projects` | `list, create, delete, route, welcome` |
| `library` | `header, filters, table, batchStatus, pager` |
| `batch` | `intake, review, sources, card, stages, pipelineStart`; `jobs.{attention, actions, retry}` |
| `presets` | `list, editor, sections, fields, options, autoRun, validation, assets, reference, glossary` |
| `settings` | `page, providers, aiConnections, workflow, cookies, tools, models, pending, about, onboarding` (next to P1's `general` and `languages`) |
| `diagnostics` | `page, engine, engineState, sections, issueAction, modelsDir` (next to P1's `codes`) |

- **Plurals** use `{ one, other }` values with `t.plural(key, count, params)`. In `vi`, `one` and `other` hold the same sentence.
- **Parameters** use `{name}` interpolation. Never concatenate translated fragments into a sentence; each sentence is one key with parameters.
- **Dynamic keys:** typed `Record<…, MessageKey>` maps, or `hasMessage(\`prefix.${value}\`)` before `t(key)`. Never cast a template string to `MessageKey`.
- **Pure-function tests** set the locale with `setActiveLocale("en" | "vi")` in `beforeEach`. Expected `vi` text comes from `translateIn("vi", key, params)`.
- **Vietnamese terms** (follow P1's catalogue where it already uses a term): Project = Dự án, Batch = Lô, Preset = Preset, Settings = Cài đặt, Provider = Nhà cung cấp, Subtitles = Phụ đề, Translation = Dịch, Voice = Giọng đọc, Render = Xuất video, Download = Tải xuống, Model = Mô hình, Job = Tác vụ, Retry = Thử lại.
- **Unchanged names:** Vietsub, yt-dlp, OCR, ASR, TTS, FFmpeg, Gemini, Ollama, F5, ViZipVoice, VieNeu-TTS, Bilibili, Douyin, RedNote.

## Icons

P1's map already has `add, search, delete, video, warning, success, error, info, close, retry, refresh, regenerate, download, upload, translate, render, file, image, crop, folder, settings, diagnostics, engine, models, provider, credentials, cookies, tools, firstPage, lastPage, back, forward, external, duration, start, projects, library, preset, region, textStyle, voice, audio, volume, subtitles, ai, cancel, confirm, expand`. P3 appends the following entries in Task 1. Before adding each one, verify the export exists in `lucide-react@1.88.0` (`node -e "console.log(typeof require('lucide-react').Stamp)"` from `apps/desktop`). If it was renamed in 1.x, use the 1.x name.

| Name | lucide | Name | lucide | Name | lucide |
|---|---|---|---|---|---|
| `open` | `ArrowRight` | `copy` | `Copy` | `workflow` | `Workflow` |
| `pendingCharge` | `CircleQuestionMark` | `watermark` | `Stamp` | `glossary` | `BookA` |
| `fitting` | `Gauge` | `separation` | `AudioWaveform` | `name` | `Tag` |
| `autoRun` | `FastForward` | `localMachine` | `HardDrive` | `extract` | `ScanText` |
| `review` | `Eye` | `hardware` | `MemoryStick` | `runtime` | `Terminal` |

**Icon assignments:**

| Area | Item → icon |
|---|---|
| Settings sections | providers `provider`, workflow `workflow`, ai-connections `ai`, cookies `cookies`, tools `tools`, models `models`, pending `pendingCharge`, about `info` |
| Preset sections | Name `name`, Extraction `extract`, Sample frame `image`, Masks `region`, Watermarks `watermark`, Subtitle font `textStyle`, Crop `crop`, Audio `volume`, Voice `voice`, Translation `translate`, Fitting `fitting`, Separation `separation`, Run until `autoRun` |
| Pipeline stages | download `download`, extract `subtitles`, translate `translate`, tts `voice`, render `render` |
| Diagnostics | engine `engine`, issues `warning`, runtime `runtime`, tools `tools`, backends `models`, hardware `hardware`, logs `file` (or P1's `logs`), models folder `folder` |

---

### Task 1: ErrorBanner, Pagination, P3 primitives, catalogue scaffold, icons

**Files:**
- Modify: `lib/ui/ErrorBanner.tsx`, `lib/ui/Pagination.tsx`, `components/app/icons.ts` (append), `i18n/vi.ts`, `i18n/en.ts` (scaffold), `apps/desktop/eslint.config.js` (remove `src/lib/ui/ErrorBanner.tsx` and `src/lib/ui/Pagination.tsx` from `LEGACY_UNTRANSLATED`)
- Create: `components/app/ConfirmDialog.tsx`, `components/app/LoadingState.tsx`, `components/app/NativeSelect.tsx`
- Test: `tests/ui/components/screen-primitives.test.tsx` (new)

**Interfaces:**
- Consumes (P1): `useT`, `useLocale`, `hasMessage`, `translateIn`, `MessageKey`; `errorMessage`; `notify`; `Button`, `AlertDialog*`, `Input`; `IconButton`, `Icons`; `renderWithLocale`.
- Produces:
  - **`ErrorBanner`** (props unchanged: `{ error: ApiError | null | undefined; onRetry?(): void; onDismiss?(): void; children?: ReactNode }`).
    - A code is known when `hasMessage(\`errors.${error.code}\`)`.
    - Headline: `errorMessage(t, error.code, error.message)` for a known code. For an unknown code, the headline is `error.message`, or `attentionLabel(error.code)` when the message equals the code (today's rule at `ErrorBanner.tsx:8`).
    - When a known code's headline differs from `error.message`, the engine text shows as a visible muted line (`data-slot="engine-detail"`) labelled `common.screens.engineDetail`.
    - Shows the diagnostic id line, plus "Try again" (`common.retry`) and Dismiss (`common.screens.dismiss`) as `Button variant="outline" size="sm"`.
    - Calls `notify(headline, "error")` once per headline. The root is `role="alert"` with danger tokens (`border-danger-border bg-danger-bg`).
  - **`Pagination`** (exports unchanged: `PAGE_SIZE_MIN`, `PAGE_SIZE_MAX`, `clampPageSize`, `pageCount`, and props `{ page; pageSize; total; onPage; onPageSize; noun?: string; disabled? }`).
    - `noun` is now an already-translated lowercase list name, defaulting to `t("common.screens.pagination.records")`.
    - Range: one string `"{first}–{last} of {total} {list}"`. Empty: `"No {list}"`. Page: `"Page {page} of {pages}"`. Nav `aria-label`: `"{list} pages"`.
    - The textbox is named "Rows per page", and the four `IconButton`s "First page", "Previous page", "Next page" and "Last page" (`Icons.firstPage`, `back`, `forward`, `lastPage`).
  - **`ConfirmDialog(props: { open: boolean; title: string; message: string; confirmLabel: string; cancelLabel?: string; pending?: boolean; destructive?: boolean /* default true */; onConfirm(): void; onCancel(): void; children?: ReactNode })`**.
    - A controlled `AlertDialog`. The confirm control is a plain `Button` (`destructive` or `default` variant), so the parent decides when to close.
    - While `pending`, `onOpenChange(false)` is ignored and both buttons are disabled.
    - `cancelLabel` defaults to `t("common.cancel")`. `children` render under the message.
  - **`LoadingState(props: { label: string })`** renders `role="status"` with a spinner and `text-muted` label.
  - **`NativeSelect = forwardRef<HTMLSelectElement, ComponentProps<"select">>`**, styled like `Input` (`h-8 rounded-md border-border bg-surface`, focus ring tokens, `appearance-none` with an `Icons.expand` chevron overlay).

- [ ] **Step 1: Write the failing tests** (`tests/ui/components/screen-primitives.test.tsx`)

```tsx
describe("ErrorBanner", () => {
  it("shows the translated headline for a known code and keeps the engine text visible", () => {
    const err = new ApiError("Folder /x is not writable", { status: 422, code: "PROJECT_ROOT_INVALID", diagnosticId: "d-1" });
    renderWithLocale(<ErrorBanner error={err} />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText(translateIn("en", "errors.PROJECT_ROOT_INVALID"))).toBeVisible();
    expect(within(alert).getByText("Folder /x is not writable")).toBeVisible();
    expect(within(alert).getByText("d-1")).toBeVisible();
  });
  it("shows the raw text for an unknown code", () => {
    renderWithLocale(<ErrorBanner error={new ApiError("Quantum flux", { status: 500, code: "BRAND_NEW_CODE" as never })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Quantum flux");
  });
  it("offers Try again and Dismiss, in Vietnamese too", async () => {
    const onRetry = vi.fn(), onDismiss = vi.fn();
    const { user } = renderWithLocale(<ErrorBanner error={new ApiError("x", { status: 500, code: "INTERNAL_ERROR" })} onRetry={onRetry} onDismiss={onDismiss} />, { locale: "vi" });
    await user.click(screen.getByRole("button", { name: translateIn("vi", "common.retry") }));
    await user.click(screen.getByRole("button", { name: translateIn("vi", "common.screens.dismiss") }));
    expect(onRetry).toHaveBeenCalledOnce(); expect(onDismiss).toHaveBeenCalledOnce();
  });
});
describe("ConfirmDialog", () => {
  it("ignores Escape while pending", async () => {
    const onCancel = vi.fn();
    const { user } = renderWithLocale(<ConfirmDialog open pending title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={vi.fn()} onCancel={onCancel} />);
    expect(screen.getByRole("alertdialog", { name: "Delete preset" })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(onCancel).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Delete preset" })).toBeDisabled();
  });
  it("confirms on its button and cancels on Escape when idle", async () => {
    const onCancel = vi.fn(), onConfirm = vi.fn();
    const { user } = renderWithLocale(<ConfirmDialog open title="Delete preset" message="Delete this preset?" confirmLabel="Delete preset" onConfirm={onConfirm} onCancel={onCancel} />);
    await user.click(screen.getByRole("button", { name: "Delete preset" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalledOnce();
  });
});
describe("Pagination", () => {
  it("summarises the range and pages, and clamps the page size", async () => {
    const onPage = vi.fn(), onPageSize = vi.fn();
    const { user } = renderWithLocale(<Pagination noun="batches" page={1} pageSize={20} total={41} onPage={onPage} onPageSize={onPageSize} />);
    expect(screen.getByRole("navigation", { name: "batches pages" })).toBeVisible();
    expect(screen.getByText("1–20 of 41 batches")).toBeVisible();
    expect(screen.getByText("Page 1 of 3")).toBeVisible();
    expect(screen.getByRole("button", { name: "First page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(onPage).toHaveBeenCalledWith(2);
    const size = screen.getByRole("textbox", { name: "Rows per page" });
    await user.clear(size); await user.type(size, "500{Enter}");
    expect(onPageSize).toHaveBeenCalledWith(200);
  });
  it("speaks Vietnamese in vi", () => {
    renderWithLocale(<Pagination noun="lô" page={1} pageSize={20} total={41} onPage={vi.fn()} onPageSize={vi.fn()} />, { locale: "vi" });
    expect(screen.getByText(translateIn("vi", "common.screens.pagination.page", { page: 1, pages: 3 }))).toBeVisible();
  });
});
it("LoadingState announces its label", () => {
  renderWithLocale(<LoadingState label="Opening project…" />);
  expect(screen.getByRole("status")).toHaveTextContent("Opening project…");
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/components/screen-primitives`
Expected: FAIL.
- `ConfirmDialog` and `LoadingState` modules are not found.
- `ErrorBanner` shows no engine-detail line and has no "Dismiss" key.
- `Pagination` renders the old split strong text.

- [ ] **Step 3: Scaffold the catalogues.** In `i18n/vi.ts` and `i18n/en.ts`, add every sub-object from "i18n conventions" and all the `common.screens.*` keys. `en` values come from today's literals:
  - `dismiss` "Dismiss", `diagnosticId` "Diagnostic ID" (`ErrorBanner.tsx:14,19`);
  - `pagination.*` from `Pagination.tsx:35-48`, as whole sentences; `records` "records";
  - `saving` "Saving…", `saved` "Saved", `deleting` "Deleting…", `unsavedChanges` "Unsaved changes", `checkAgain` "Check again", `openFolder` "Open folder", `chooseFolder` "Choose folder…", `none` "None", `default` "Default";
  - new copy: `errorUnknown` "The engine reported a problem" and `engineDetail` "Details from the engine".

- [ ] **Step 4: Append the icon entries** from the Icons table.

- [ ] **Step 5: Implement** `ErrorBanner`, `Pagination`, `ConfirmDialog`, `LoadingState` and `NativeSelect` per Interfaces. Remove the two `lib/ui` files from `LEGACY_UNTRANSLATED`.

- [ ] **Step 6: Run the tests to verify they pass, and check that the P2 consumers of `ErrorBanner` still pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/components tests/ui/i18n tests/ui/features/ai tests/ui/features/editor`
Expected: PASS.

- [ ] **Step 7: Typecheck and lint**

Run: `pnpm --filter desktop typecheck && pnpm --filter desktop lint`
Expected: exit 0.

- [ ] **Step 8: Commit** (after the Codex gate)

```bash
git add apps/desktop/src/lib/ui/ErrorBanner.tsx apps/desktop/src/lib/ui/Pagination.tsx apps/desktop/src/components/app apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/components/screen-primitives.test.tsx
git commit -m "feat(ui): translate ErrorBanner and Pagination; add P3 dialog, loading and select primitives"
```

---

### Task 2: Jobs UI pieces (labels, JobActions, RetryDialog, PipelineStartDialog)

**Files:**
- Modify: `features/jobs/states.ts:7-48`, `features/jobs/status-tones.ts:5-15`, `features/jobs/JobActions.tsx:82-89`, `features/jobs/RetryDialog.tsx`, `features/sources/PipelineStartDialog.tsx`, `apps/desktop/eslint.config.js` (remove `JobActions`, `RetryDialog` and `PipelineStartDialog` from `LEGACY_UNTRANSLATED`)
- Test: `tests/ui/features/jobs/job-labels.test.ts` (new), `tests/ui/features/jobs/job-actions.test.tsx`

**Interfaces:**
- Consumes: Task 1 (`ConfirmDialog`, `ErrorBanner`); P1 `translate`, `hasMessage`, `IconButton`, `Dialog*`, `Checkbox`, `RadioGroup`, `Icons`.
- Produces (signatures unchanged, so P2 callers become translated with no edit):
  - `jobStateLabel(state)`: `hasMessage(\`jobs.states.${state}\`) ? translate(…) : state`. Null or undefined returns "—".
  - `jobKindLabel(kind)`: the same over P1's `jobs.kinds.*`.
  - `attentionLabel(reason)`: reads `batch.jobs.attention.<reason>` for every key of today's `ATTENTION_COPY` (`states.ts:8-37`; `en` values verbatim). Unknown reasons keep today's humanised fallback. `ATTENTION_COPY` is removed (no importer outside `states.ts`).
  - `batchStatusLabel(status)`: reads `library.batchStatus.<status>` with the existing fallback. `BATCH_STATUSES` stays the literal list `["created","running","needs_review","completed","failed","cancelled"]`, and `BATCH_STATUS_LABEL` is removed (no other importer).
  - `JobActions`, `RetryDialog` and `PipelineStartDialog` props are unchanged.

- [ ] **Step 1: Write the failing test** `tests/ui/features/jobs/job-labels.test.ts`

```ts
beforeEach(() => setActiveLocale("en"));
it("keeps the English job copy", () => {
  expect(jobStateLabel("running")).toBe(translateIn("en", "jobs.states.running"));
  expect(jobKindLabel(null)).toBe("—");
  expect(attentionLabel("SPEND_CAP_REACHED")).toBe("Daily spend cap reached");
  expect(attentionLabel("SOME_NEW_REASON")).toBe("Some new reason");
  expect(batchStatusLabel("needs_review")).toBe("Needs review");
});
it("follows the active locale", () => {
  setActiveLocale("vi");
  expect(attentionLabel("PROVIDER_OUTCOME_UNKNOWN")).toBe(translateIn("vi", "batch.jobs.attention.PROVIDER_OUTCOME_UNKNOWN"));
  expect(attentionLabel("PROVIDER_OUTCOME_UNKNOWN")).not.toBe("Provider request outcome unknown — retry may charge again");
  expect(batchStatusLabel("failed")).toBe(translateIn("vi", "library.batchStatus.failed"));
});
```

- [ ] **Step 2: Update `job-actions.test.tsx`.**
  - The cancel confirmation is `getByRole("alertdialog", { name: "Cancel processing?" })`.
  - The retry acknowledgement is `getByRole("dialog", { name: "Retry may charge again" })`.
  - Add:

```tsx
it("explains the icon actions with tooltips", async () => {
  const { user } = renderWithApi(<JobActions projectId="p1" jobId="j1" state="failed" />, createMockApi());
  await user.hover(screen.getByRole("button", { name: "Retry failed step" }));
  expect(await screen.findByRole("tooltip")).toHaveTextContent("Retry failed step");
});
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/jobs/job-labels tests/ui/features/jobs/job-actions`
Expected: FAIL. The `vi` assertions get English text, and the `alertdialog` and `tooltip` queries find nothing.

- [ ] **Step 4: Add the keys:**
  - `batch.jobs.attention.*` and `library.batchStatus.*` (`en` from `states.ts:8-37` and `status-tones.ts:5-7`);
  - `batch.jobs.actions`: `cancel` "Cancel processing", `retry` "Retry failed step", `queueing` "Queueing…", `retryQueued` "Retry queued. Completed steps will be reused.", `updated` "Job updated.", `confirmCancelTitle` "Cancel processing?", `confirmCancelMessage` (`JobActions.tsx:87`), `keepRunning` "Keep running";
  - `batch.jobs.retry`: title, intro, acknowledge, confirm (`RetryDialog.tsx:9-14`);
  - `batch.pipelineStart`: every string in `PipelineStartDialog.tsx:12-21`, plus `starting` "Starting…".

- [ ] **Step 5: Implement.**
  - `states.ts` and `status-tones.ts`: key maps plus `translate()`.
  - `JobActions`:
    - cancel is an `IconButton` (`Icons.cancel`, danger text tokens) and retry an `IconButton` (`Icons.retry`);
    - "Open folder" is `Button variant="outline" size="sm"` with `Icons.folder`;
    - the cancel confirmation uses `ConfirmDialog`, errors use `ErrorBanner`, the `notify` texts are translated, and the wrapper is `flex items-center gap-1`.
  - `RetryDialog`: `Dialog` with a labelled `Checkbox` and the footer Cancel/Retry. While `pending`, `onOpenChange` ignores closes.
  - `PipelineStartDialog`: `Dialog` with a two-option `RadioGroup` (title and muted help per option) and the footer Cancel/"Start processing".

- [ ] **Step 6: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/jobs tests/ui/features/settings/pending-charges tests/ui/features/sources`
Expected: PASS. The sources tests include P2's video-setup tests, which use `PipelineStartDialog` and `JobActions`.

- [ ] **Step 7: Commit**

```bash
git add apps/desktop/src/features/jobs apps/desktop/src/features/sources/PipelineStartDialog.tsx apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/jobs
git commit -m "feat(ui): translate and restyle job labels, actions, retry and pipeline start dialogs"
```

---

### Task 3: Projects (list, create dialog, delete workspace, project route) — after Task 1; blocks Tasks 8 and 10

**Files:**
- Modify: `features/projects/ProjectsPage.tsx:18-93`, `features/projects/CreateProjectDialog.tsx:50-71`, `features/projects/DeleteWorkspaceButton.tsx:36-49`, `features/projects/ProjectRoute.tsx:27-30`, `lib/ui/WorkspaceIllustration.tsx` (translate the sketch label; `fill="#FFF"` → `fill="var(--color-surface)"`), `apps/desktop/eslint.config.js` (remove the four project files and `WorkspaceIllustration` from `LEGACY_UNTRANSLATED`)
- Test: `tests/ui/features/projects/projects.test.tsx`, `tests/ui/features/projects/workspace-deletion.test.tsx`

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `LoadingState`, `ConfirmDialog`); P1 `PageHeader`, `EmptyState`, `IconButton`, `Field`, `Dialog*`, `Input`, `Button`, `Icons`.
- Produces: `DeleteWorkspaceButton` with unchanged props `{ kind; id; projectId; name; onDeleted(); iconOnly? }`, used by Tasks 8 and 10.

- [ ] **Step 1: Write the failing tests and update the existing ones.** Add to `projects.test.tsx`:

```tsx
it("renders the projects screen in Vietnamese", async () => {
  renderApp({ route: "/", api: createMockApi().on("GET", "/projects", [fx.project()]), locale: "vi" });
  expect(await screen.findByRole("heading", { level: 1, name: translateIn("vi", "projects.list.title") })).toBeVisible();
  expect(screen.getByRole("button", { name: translateIn("vi", "projects.list.new") })).toBeVisible();
});
it("keeps a long project path on one line with the full path in its title", async () => {
  const long = "/Users/x/" + "very-long-folder/".repeat(12) + "Alpha";
  renderApp({ route: "/", api: createMockApi().on("GET", "/projects", [fx.project({ root_path: long })]) });
  expect(await screen.findByTitle(long)).toHaveClass("truncate");
});
```

Update `workspace-deletion.test.tsx:20-25`:
- replace `toHaveClass("project-delete-button")` and the `title` assertion with a hover, then `findByRole("tooltip")` containing "Delete project Alpha";
- the confirmation is `getByRole("alertdialog", { name: "Delete project?" })`, and every later `getByRole("dialog")` in this file becomes `"alertdialog"`.

The create dialog in `projects.test.tsx` stays `role="dialog"`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/projects`
Expected: FAIL.

- [ ] **Step 3: Add the `projects.*` keys** (`en` verbatim):

| Group | Keys |
|---|---|
| `list` | `title` "Projects"; `description` (`ProjectsPage.tsx:76`); `activityDownloading` "Downloading videos — active projects"; `activityRendering`; `new` "New project"; `search` "Search projects"; `library` "Project library"; `recent` "Recent"; `all` "All projects"; `open` "Open {name}"; `openAction` "Open project"; `loading` "Opening your library"; the empty-activity titles and texts (:80) |
| `welcome` | the copy at :82-84 and `sketch` "a space for every frame" |
| `create` | `CreateProjectDialog.tsx:50-68`, including `namePlaceholder` "e.g. Weekend in Hội An", `duplicate` "This folder is already a project", `openExisting` "Open it", `creating` "Creating…" |
| `delete` | `DeleteWorkspaceButton.tsx:27-46`, one set per kind: `delete.project.*` and `delete.batch.*` (`label` "Delete project {name}", `button`, `title`, `message`, `note`, `confirm`, `done`, `cleanupPending`) |
| `route` | `notFound`, `notFoundHelp`, `back` "Back to Projects", `opening` "Opening project…" |

- [ ] **Step 4: Implement.**
  - **`ProjectsPage`:**
    - `PageHeader` with the title, the description (switching by activity) and the action `Button size="lg"` with `Icons.add`;
    - a toolbar row with the "Project library" title, a count `StatusBadge`, and a search `Input` with `Icons.search`;
    - states: `LoadingState`, `ErrorBanner` with retry, and `EmptyState` for the empty activity views (`Icons.download` / `Icons.render`);
    - the welcome panel is a two-column `rounded-lg` panel: copy, a link-style `Button variant="link"` "Start a project" with `Icons.open`, and `WorkspaceIllustration`;
    - cards are a `grid` of `rounded-lg` bordered links with `Icons.folder`, the name, the path (`truncate` with `title`) and "Open project" with `Icons.open`, plus a `DeleteWorkspaceButton iconOnly` overlay;
    - the lists keep `aria-label` "Recent" / "All projects".
  - **`CreateProjectDialog`:** `Dialog` titled "New project", with the intro as its description. Then:
    - a `Field` for Name (`Input`);
    - a `Field` for Folder (a read-only `Input` and a "Choose folder…" outline `Button`, with root errors as `error`);
    - the duplicate notice with its "Open it" `Button variant="link"`, then `ErrorBanner`, then the footer Cancel/Create.
  - **`DeleteWorkspaceButton`:** `iconOnly` renders an `IconButton` (`Icons.delete`, the translated label as a string). Otherwise it renders `Button variant="destructive"`. `ConfirmDialog` carries the message, with the muted "Cancel running or queued jobs before deleting." note and `ErrorBanner` as children.
  - **`ProjectRoute`:** `EmptyState` (`Icons.folder`) with a back `Button asChild` link, `ErrorBanner`, `LoadingState`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/projects`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/projects apps/desktop/src/lib/ui/WorkspaceIllustration.tsx apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/projects
git commit -m "feat(ui): rebuild projects screens on the design system"
```

---

### Task 4: Presets (list, editor, asset fields, validators) — independent

**Files:**
- Modify: `features/presets/PresetsPage.tsx`, `features/presets/labels.ts`, `features/presets/PresetEditor.tsx` (local `Section`/`Field` at :26-38 replaced by P1's; view :233-384), `features/presets/PresetAssetField.tsx:26-131`, `features/presets/GlossaryEditor.tsx:10-33`, `features/presets/preset-form.ts:63-151` (messages only), `apps/desktop/eslint.config.js` (remove the four preset `.tsx` files)
- Modify: `tests/ui/app/layout-css.test.ts` (delete the case "keeps the preset editor actions sticky and the form responsive", lines 31-37; its assertion moves into the preset editor test)
- Test: `tests/ui/features/presets/{preset-editor,preset-form,presets-page}.test.*`

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `LoadingState`, `ConfirmDialog`, `NativeSelect`); P1 `PageHeader`, `Section`, `Field`, `FieldPair`, `EmptyState`, `StatusBadge`, `IconButton`, `Slider`, `Checkbox`, `Input`, `Textarea`, `translate`, `Icons`; `FramePicker` and `RegionEditor` (P2-owned, used unchanged); `fieldMessages` from `lib/ui/FieldErrors`.
- Produces (signatures unchanged; P2 imports `GlossaryEditor`/`glossaryRowErrors` at `features/editor/AudioInspector.tsx:8-13` and `DEFAULT_RENDER_SPEC` at `features/editor/model.ts:18`):
  - `validatePresetValue(v)`, `validateAssetFile(kind, f)`, `referenceDraftProblem(d)`, `readTranscriptFile(f)` and `glossaryRowErrors(rows)` return the same shapes, with text from `translate("presets.validation.*")` (`en` verbatim from `preset-form.ts:67-150` and `GlossaryEditor.tsx:15-17`).
  - `labels.ts` exports `AUTO_RUN_VALUES: AutoRunUntil[]` and `autoRunLabel(v: AutoRunUntil): string`. `AUTO_RUN_LABEL` is removed; its only importers are `PresetsPage` and `PresetEditor`.
  - `PresetEditor` keeps `data-testid="preset-editor-bar"` (now `sticky top-0 z-10 bg-bg`) and `data-testid="preset-editor-grid"`.

- [ ] **Step 1: Update and write the failing tests.**
  - `preset-form.test.ts`: add `beforeEach(() => setActiveLocale("en"))`. The existing English assertions stay.
  - `presets-page.test.tsx:16` and `preset-editor.test.tsx:151`: replace `toHaveClass("preset-card")` with `toHaveAttribute("href", "/presets/pr1")`.
  - `preset-editor.test.tsx`:
    - the delete confirmation becomes `"alertdialog"`;
    - the glossary removal at :96 becomes `getAllByRole("button", { name: /Remove term/ })[1]`;
    - the volume test at :137-146 drives the sliders by keyboard. The `getByRole("slider", { name })` queries work because Radix puts `role="slider"` on each thumb, not on the root, and P1's `Slider` forwards `aria-label`/`aria-labelledby` from the root to every thumb (`components/ui/slider.tsx:11-12,55-57`). So `PresetEditor` passes `aria-label={t("presets.fields.originalVolume")}` (and `voiceVolume`) on `Slider`, and the thumb carries that name:

```tsx
const original = await screen.findByRole("slider", { name: "Original audio volume" });
original.focus(); await user.keyboard("{Home}" + "{ArrowRight}".repeat(6));
const voice = screen.getByRole("slider", { name: "Vietnamese voice volume" });
voice.focus(); await user.keyboard("{End}" + "{ArrowLeft}".repeat(10));
expect(original).toHaveAttribute("aria-valuenow", "0.3");
expect(voice).toHaveAttribute("aria-valuenow", "1.5");
expect(screen.getByText("30%")).toBeVisible();
expect(screen.getByText("150%")).toBeVisible();
```

  (`min 0`, `max 2`, `step 0.05`: Home + 6 steps = 0.3, End − 10 steps = 1.5.) The two `fireEvent.change(...)` lines (:140-141) are replaced by the block above. The rest of the test stays: click "Save", then `expect(lastPut(api).value.render_spec_defaults!.audio).toMatchObject({ original_volume: 0.3, voice_volume: 1.5 })`.

    - the test at :183 asserts the `en` tag "… — needs replacement" and the `en` alert sentence from Step 3;
    - the layout test at :285 adds `expect(screen.getByTestId("preset-editor-bar")).toHaveClass("sticky")`;
    - move the mock API of the :183 test into a helper next to `presetApi` (:16-19), use it in that test, and add the Vietnamese test. Add `translateIn` (`@/i18n`) to the imports:

```tsx
const f5Provider = () => fx.providerView({ provider_id: "f5", role: "tts", adapter: "f5_local", capabilities: { local: true, requires_key: false, requires_reference: true } });
/** A preset whose library reference voice is outside 3–15 s (`needs_replacement: true`), as in the :183 test. */
function needsReplacementApi(): MockApi {
  const preset = fx.preset({ voice: { provider: "f5", reference_asset_id: "old1" } });
  return presetApi(preset)
    .on("GET", "/settings/providers", { providers: [f5Provider()] })
    .on("GET", "/presets/pr1/assets", [{ id: "old1", kind: "voice_reference", owner_preset_id: "pr1", rel_path: "preset-assets/old1.wav", sha256: "a".repeat(64), size_bytes: 10, transcript: "xin chào", created_at: "2026-01-01T00:00:00Z", needs_replacement: true }])
    .on("GET", "/presets/pr1/assets/old1/content", new Blob(["wav"], { type: "audio/wav" }));
}

it("marks a reference voice outside 3–15 s in Vietnamese", async () => {
  renderApp({ route: "/presets/pr1", api: needsReplacementApi(), locale: "vi" });
  expect(await screen.findByRole("option", { name: new RegExp(translateIn("vi", "presets.reference.needsReplacementTag")) })).toHaveValue("old1");
  expect(screen.getByRole("alert")).toHaveTextContent(translateIn("vi", "presets.reference.needsReplacement"));
  // Still fails after Step 3 adds the keys: the section titles are English literals until Step 4 (PresetEditor.tsx:332 "Voice").
  expect(screen.getByRole("region", { name: translateIn("vi", "presets.sections.voice") })).toBeVisible();
});
```

  The :183 test becomes `renderApp({ route: "/presets/pr1", api: needsReplacementApi() })` with the `en` assertions above. In Step 2 the new test fails first because the `presets.*` keys do not exist yet (`translateIn` returns no catalogue text for them). Once Step 3 adds them, the alert and tag assertions pass on today's code, because their `vi` values are today's literals verbatim. The section-title assertion keeps the test failing until Step 4 translates the titles. Step 3 adds `sections.voice` "Voice" (and one `sections.*` key per `Section` title at `PresetEditor.tsx:256-372`).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/presets`
Expected: FAIL.

- [ ] **Step 3: Add the `presets.*` keys** for every literal in the files above, with `en` verbatim.
  - The Vietnamese literals become `vi`, with these `en` values:
    - "cần thay" (`PresetAssetField.tsx:75`) → `reference.needsReplacementTag` "needs replacement";
    - `:108` → `reference.needsReplacement` "Needs replacement: this reference voice is outside the 3–15 second limit, so voice generation will reject it. Upload a new clip.";
    - `:124` → `reference.longTxt` "A long TXT file keeps its first {max} characters. You can edit the text before saving."
  - Option labels get `options.*` keys: extraction modes, mask modes, watermark kinds, crop "Original"/"Custom", separation, and `autoRun`.
  - `withMissing` uses `fields.notConfigured` "{value} (not configured)".

- [ ] **Step 4: Implement.**
  - **`PresetsPage`:** `PageHeader` (title, description, and a `Button asChild` link "New preset" with `Icons.add`), followed by `LoadingState`, `ErrorBanner`, or `EmptyState` (`Icons.preset`, with the New preset action). The presets are a `ul aria-label="Presets"` grid of link cards (`Icons.preset`, name, "Revision {n}", "Runs until: {label}", "Open preset" with `Icons.open`).
  - **`PresetEditor`:**
    - the sticky bar holds `PageHeader` with `back={{ to: paths.presets, label: t("presets.editor.back") }}`, the title, "Revision {n}", and the actions Delete (`Button variant="outline"` with danger text) and Save (primary);
    - below it: the conflict box (`role="alert"`, warn tokens, the outline buttons Reload / Keep editing), `ErrorBanner`, the client-error note, and the saved `StatusBadge tone="ok"` inside `role="status"`;
    - the grid of `Section`s uses the icons from the Icons table;
    - `FieldPair`s: Sample FPS + OCR merge gap; ASR model + OCR model; Mask mode + Blur radius / Fill color; Watermark type + Opacity; TTS model + Voice; Translation provider + model; the two volume sliders;
    - controls: every dropdown is a `NativeSelect`, every checkbox a labelled `Checkbox`, and each volume a `Slider` (`min 0`, `max 2`, `step 0.05`, `aria-label` = the field label) followed by an `<output>` percentage;
    - section-level errors render as a `ul role="alert"` of `fieldMessages(errors, path)` in `text-sm text-danger`;
    - `clientErrors`' `useMemo` adds `locale` (from `useLocale()`) to its dependencies, so validation text follows a language switch;
    - the watermark preview keeps its data-driven inline `style={{ opacity }}`.
  - **`PresetAssetField` / `ReferenceVoiceField`:** `Field` wrappers. File inputs keep the native `<input type="file">`, styled with `file:` utilities. The transcript is a `Textarea` with a counter. "Load from .txt" is a `Button variant="outline" size="sm"` around the hidden input. "Remove reference voice" is `Button variant="outline"` with danger text.
  - **`GlossaryEditor`** (props unchanged): each row is two `Input`s plus an `IconButton` (`Icons.delete`, label "Remove term {n}"). "Add term" is a `Button variant="outline" size="sm"` with `Icons.add`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/presets tests/ui/app/layout-css tests/ui/features/editor`
Expected: PASS. The editor tests prove that P2's `AudioInspector` still works with `GlossaryEditor`.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/presets apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/presets tests/ui/app/layout-css.test.ts
git commit -m "feat(ui): rebuild presets list and editor on the design system"
```

---

### Task 5: Settings shell, providers, AI connections, workflow — independent

**Files:**
- Modify:
  - `features/settings/SettingsPage.tsx`: view only. P1's `general` entry and `GeneralSection` stay first and untouched. The default section stays `providers`.
  - `features/settings/ProvidersSection.tsx`: lines :18-79 and :154-231; `formatAmount` at :26.
  - `features/settings/AIConnectionsSection.tsx`: lines :20-26 and :82-217.
  - `features/settings/WorkflowSection.tsx`: lines :14-16 and :56-121.
  - `features/settings/workflow-modes.ts`.
  - `apps/desktop/eslint.config.js`: remove `SettingsPage`, `ProvidersSection`, `AIConnectionsSection` and `WorkflowSection` from `LEGACY_UNTRANSLATED`.
- Test: `tests/ui/features/settings/{providers,ai-connections,workflow-settings}.test.tsx`

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `LoadingState`, `ConfirmDialog`, `NativeSelect`); P1 `PageHeader`, `Section`, `Field`, `FieldPair`, `StatusBadge`, `IconButton`, `RadioGroup`, `Input`, `LanguageSwitch`, `useLocale`, `translate`, `Icons`, `nav.settingsSections.*`.
- Produces:
  - `WORKFLOW_MODES` keeps the type `{ value: WorkflowMode; label: string; help: string }[]`. `label` and `help` become getters that call `translate("settings.workflow.modes.<value>.label|help")`, so P2's `WorkflowModePicker` and Task 9's `SourceCard` read translated text with no edit.
  - `workflowModeLabel(mode)` is unchanged.
  - `SettingsPage` keeps the section ids, the `?section=` handling and the "visited sections stay mounted" behaviour (`SettingsPage.tsx:22-32`). The nav entries stay `button`s with `aria-pressed`, labelled with P1's `nav.settingsSections.<id>`.

- [ ] **Step 1: Write the failing tests and update the existing ones.**

These go in `providers.test.tsx`, which already runs `beforeEach(resetStores)` and imports `card`/`settingsApi` from `./settings-support`. Add the imports `renderWithApi` (`../../support/render-with-api`), `LanguageSwitch` (`@/components/app/LanguageSwitch`), `SettingsPage` (`@/features/settings/SettingsPage`), `WORKFLOW_MODES` (`@/features/settings/workflow-modes`) and `setActiveLocale`/`translateIn` (`@/i18n`). `renderWithApi` provides the memory router `SettingsPage`'s `useSearchParams` needs, and its fourth argument is `{ locale }` (`tests/ui/support/render-with-api.tsx:15`). `llm-test` is the first provider in `fx.providers()` (`tests/ui/support/fixtures.ts:98-105`: translation role, `fake_llm`, model `m1`, `usage_today: 0`, not local).

```tsx
it("keeps the provider draft when the language changes", async () => {
  const { user } = renderWithApi(<><LanguageSwitch /><SettingsPage /></>, settingsApi());
  const model = within(await card("llm-test")).getByLabelText("Model");
  expect(model).toHaveValue("m1");
  await user.clear(model); await user.type(model, "gpt-x");
  await user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  expect(await screen.findByRole("heading", { name: translateIn("vi", "settings.providers.title") })).toBeVisible();
  // The same input element survives the switch, now labelled in Vietnamese (getAll: other provider cards may have a Model field too).
  expect(screen.getAllByLabelText(translateIn("vi", "settings.providers.fields.model"))).toContain(model);
  expect(model).toHaveValue("gpt-x");
  expect(screen.getByText(translateIn("vi", "common.screens.unsavedChanges"))).toBeVisible(); // `dirty`, ProvidersSection.tsx:108,154
});
it("formats provider amounts in the active locale", async () => {
  const api = settingsApi().on("GET", "/settings/providers", { providers: [fx.providerView({ usage_today: 1.5 })] });
  renderWithApi(<SettingsPage />, api, undefined, { locale: "vi" });
  const unit = translateIn("vi", "settings.providers.money");
  expect(await screen.findByText(translateIn("vi", "settings.providers.usageToday", { amount: "1,5", unit }))).toBeVisible();
  expect(screen.queryByText(/1\.5/)).toBeNull();
});
it("reads the workflow mode copy in the active language", () => {
  setActiveLocale("en");
  expect(WORKFLOW_MODES[0].help).toBe("Code runs OCR → translation → voice. You review it yourself.");
  setActiveLocale("vi");
  expect(WORKFLOW_MODES[0].help).toBe("Code chạy OCR → dịch → voice. Bạn tự duyệt.");
  setActiveLocale("en");
});
```

In `workflow-settings.test.tsx`:
- the Vietnamese queries become their `en` values (Step 3 table);
- the layout test at :104-124 drops `.closest(".workflow-limits")`, `.field` and `.form-label` and asserts relations instead:
  - the AI connection select, "Max turns" and "Max repairs" share one parent element;
  - that parent does not contain the radiogroup;
  - each label precedes its control (`compareDocumentPosition`);
  - the help "Required for AI modes." has an `id` equal to the select's `aria-describedby`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/settings/providers tests/ui/features/settings/ai-connections tests/ui/features/settings/workflow-settings`
Expected: FAIL.

- [ ] **Step 3: Add the `settings.{page,providers,aiConnections,workflow}` keys.**
  - English literals give `en` verbatim, including `optionHelp` (`ProvidersSection.tsx:18-24`), `MONEY`, `ROLE_LABEL`, `PROBE_LABEL`/`CAPABILITY_LABEL` (`AIConnectionsSection.tsx:20-26`), `VOICE_ENGINE_OPTIONS` labels (brand names; keep them as data) and the page heading/description (`SettingsPage.tsx:26-27`).
  - Key names the Step 1 tests use: `providers.title` "Providers"; `providers.fields.model` "Model" (`ProvidersSection.tsx:190`); `providers.money` "configured monetary unit" (`MONEY`, :14); `providers.usageToday` "Reserved/used today: {amount} ({unit})" (:211, one sentence with `{amount}` = `formatAmount(usage_today, locale)`). The unsaved badge reuses `common.screens.unsavedChanges` (:154).
  - Vietnamese literals give `vi` verbatim, with these `en` values:

| vi (today) | key | en |
|---|---|---|
| Chế độ mặc định | `workflow.defaultMode` | Default mode |
| Engine giọng | `workflow.voiceEngine` | Voice engine |
| Sẵn sàng / Chưa cài | `workflow.engineReady` / `workflow.engineMissing` | Ready / Not installed |
| Mở Models | `workflow.openModels` | Open Models |
| Không tải được trạng thái engine giọng. Bạn vẫn có thể chọn và lưu. | `workflow.enginesFailed` | Could not load the voice engine status. You can still choose and save. |
| Bắt buộc với chế độ AI. | `workflow.connectionRequired` | Required for AI modes. |
| Lượt tối đa / Repair tối đa | `workflow.maxTurns` / `workflow.maxRepairs` | Max turns / Max repairs |
| Chế độ mặc định cho video mới và giới hạn mỗi lần chạy AI. | `workflow.description` | Default mode for new videos and the limits for each AI run. |
| Code chạy OCR → dịch → voice. Bạn tự duyệt. | `workflow.modes.manual.help` | Code runs OCR → translation → voice. You review it yourself. |
| Code làm nháp, AI sửa và kiểm tra, dừng ở preview. | `workflow.modes.ai_review.help` | Code drafts, AI edits and checks, and it stops at the preview. |
| AI làm từ đầu, dừng ở preview chờ bạn duyệt. | `workflow.modes.ai_auto.help` | AI does everything and stops at the preview for your approval. |

  The mode labels "Manual", "AI review" and "AI auto" stay the same in both languages.

- [ ] **Step 4: Implement.**
  - **`SettingsPage`:** `PageHeader` with the title and description, then two columns.
    - The left column is a vertical nav of full-width `Button variant="ghost"`s: icon and label, `aria-pressed`, `bg-accent-tint` when active, icons per the Icons table, and P1's icon for General.
    - The right column is the section body.
  - **`ProvidersSection`:**
    - a `Section` (icon, title, description) with the "Unsaved changes" `StatusBadge tone="warn"` in `actions`;
    - each provider is a bordered `rounded-lg` group with its `aria-label` unchanged;
    - its head shows the id, role, adapter and key `StatusBadge`s, plus an `IconButton` (`Icons.delete`, label "Remove provider");
    - the local `LabeledField` becomes P1's `Field` with `htmlFor`;
    - the fields are Provider ID + Role (`FieldPair`), Adapter, Model, adapter options (one `Field` each), and Price + Daily cap (`FieldPair`);
    - the key form holds `Field` "API key for {id}" with a password `Input`, "Save key" and "Delete key", and the keychain help;
    - `formatAmount(n, locale)` uses `Intl.NumberFormat(locale, { maximumFractionDigits: 6 })`.
  - **`AIConnectionsSection`:** the same card pattern.
    - Fields: Connection name + Protocol (`FieldPair`, protocol as `NativeSelect`), Base URL, Model ID + Timeout (`FieldPair`), and Discovered models.
    - Then the key form, the outline buttons "Check connection" / "List models", and the capability rows as a `dl` of `StatusBadge`s.
  - **`WorkflowSection`:**
    - the mode choice is a `RadioGroup` of option cards (label and help, `aria-describedby` kept);
    - "Voice engine" is a `Field` with `NativeSelect`, the status `StatusBadge` and the "Open Models" link;
    - one three-column row holds AI connection, Max turns and Max repairs, each a `Field` with its help under its own control;
    - Save is primary `size="sm"`.
  - **`workflow-modes.ts`:** getters per Interfaces.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/settings tests/ui/app/sidebar-navigation tests/ui/features/sources/video-setup-modes`
Expected: PASS. `video-setup-modes` is P2's `WorkflowModePicker`; the en text is unchanged except the three help lines, which that test may assert. If it does, it now gets the `en` help, so report it to the P2 owner rather than editing their test.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/settings apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/settings
git commit -m "feat(ui): rebuild settings shell, providers, AI connections and workflow"
```

---

### Task 6: Settings — cookies, tools, models, pending, about, model onboarding (after Task 2)

**Files:**
- Modify: `features/settings/SourceCredentialsSection.tsx:11-82`, `features/settings/ToolsSection.tsx:11-86`, `features/settings/ModelsSection.tsx:15-46,108-126`, `features/settings/PendingChargesSection.tsx:37-54`, `features/settings/AboutSection.tsx:7-36`, `features/settings/ModelOnboarding.tsx:77-90`, `apps/desktop/eslint.config.js` (remove these six from `LEGACY_UNTRANSLATED`)
- Test: `tests/ui/features/settings/{credentials-tools-models,pending-charges,onboarding-navigation}.test.tsx`

**Interfaces:**
- Consumes:
  - Task 1 (`ErrorBanner`, `ConfirmDialog`);
  - Task 2 (`jobStateLabel`, `jobKindLabel` from `features/jobs/states`, and `JobActions`);
  - P2's `lib/ui/JobProgress`, used unchanged: P2 owns it and translates it;
  - P1 `Section`, `StatusBadge`, `Dialog*`, `Checkbox`, `Button`, `jobStepLabel`, `formatUtc`/`formatBytes`, `useLocale`, `Icons`.
- Produces: `ModelOnboarding` stays a zero-prop export, mounted by P1's `AppShell`.

- [ ] **Step 1: Write the failing tests and update the existing ones.**
  - The onboarding dialog becomes `getByRole("dialog", { name: "Prepare local processing" })`.
  - The cookie removal confirmation becomes `alertdialog`.
  - Add:

The first test goes in `credentials-tools-models.test.tsx` (its `ROUTE` is `/settings?section=models`, :9), the second in `onboarding-navigation.test.tsx`. Both files already run `beforeEach(resetStores)` and import `renderApp`, `fx`, `settingsApi`, `screen` and `within`. Add `translateIn` (`@/i18n`) and `formatBytes`/`formatUtc` (`@/i18n/format`) to the first.

```tsx
it("shows model status, size and install date in Vietnamese", async () => {
  const model = fx.model({ model_id: "asr-large", area: "asr", status: "installed", installed_at: "2026-12-01T08:00:00Z", size_bytes: 1_610_612_736 });
  renderApp({ route: ROUTE, api: settingsApi().on("GET", "/models", { models: [model] }), locale: "vi" });
  expect(await screen.findByRole("heading", { name: translateIn("vi", "settings.models.title") })).toBeVisible();
  // Still fails after Step 3 adds the keys: the status chip is the English literal "Installed" until Step 4 (ModelsSection.tsx:39).
  expect(screen.getByText(translateIn("vi", "settings.models.status.installed"))).toBeVisible();
  expect(screen.queryByText("Installed")).toBeNull();
  // Sizes and dates already follow the active locale through P1's lib/format delegates; these lock that in.
  expect(screen.getByText(formatBytes(1_610_612_736, "vi"), { exact: false })).toBeVisible(); // "1,5 GB"
  expect(screen.getByText(formatUtc("2026-12-01T08:00:00Z", "vi"), { exact: false })).toBeVisible();
});
```

```tsx
it.each([
  { installed: 1, text: "1 model already installed — ready to use." },
  { installed: 2, text: "2 models already installed — ready to use." },
])("says how many models are already installed, with plural forms ($installed)", async ({ installed, text }) => {
  localStorage.removeItem("frameflow.model-onboarding.v1");
  const done = Array.from({ length: installed }, (_, i) => fx.model({ model_id: `asr-${i}`, area: "asr", default: true, status: "installed" }));
  const missing = fx.model({ model_id: "ocr-default", license: "MIT", default: true, status: "not_installed", installed_at: null });
  const api = settingsApi().on("GET", "/projects", []).on("GET", "/models", { models: [...done, missing] });
  renderApp({ route: "/", api, onboarding: true });
  const dialog = await screen.findByRole("dialog", { name: "Prepare local processing" });
  // getByText matches the element's whole text. Today's code renders "1 models already installed — ready to use."
  expect(within(dialog).getByText(text)).toBeVisible();
});
```

The dialog opens because `settingsApi()`'s health has `probes_complete: true` and `ocr-default` is a missing default model (`ModelOnboarding.tsx:24,78`). The one-model case fails before Step 4 (`ModelOnboarding.tsx:80` always writes "models"). It uses no catalogue key, so it fails for that reason alone. The two-model case guards the `other` form.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/settings/credentials-tools-models tests/ui/features/settings/pending-charges tests/ui/features/settings/onboarding-navigation`
Expected: FAIL.

- [ ] **Step 3: Add the keys** `settings.{cookies,tools,models,pending,about,onboarding}`.
  - `en` is verbatim: `STATUS_LABEL`, `ROLLBACK_COPY`, `AREAS`, `AVAILABILITY`, `NA` and every literal in these files. Platform names stay as data.
  - Key names the Step 1 tests use: `models.title` "Models" (`ModelsSection.tsx:109`); `models.status.{installed "Installed", corrupt "Damaged", not_installed "Not installed"}` (:39-41); `onboarding.title` "Prepare local processing" (`ModelOnboarding.tsx:79`). The `vi` value of `models.status.installed` must not be "Installed" (for example "Đã cài").
  - Plurals:
    - `onboarding.installing` `{ one: "Installing models ({count})", other: "Installing models ({count})" }`;
    - `onboarding.alreadyInstalled` `{ one: "{count} model already installed — ready to use.", other: "{count} models already installed — ready to use." }`.
  - Sentence keys: `models.installing` "Installing · {state}{step}", `tools.updating` "Updating · {state}{step}", `about.computer` "{platform} · {arch} · {cores} cores · {ram}". `{step}` is `" · " + jobStepLabel(t, step)` or "", and `{ram}` is `formatBytes(ram_bytes, locale)`.

- [ ] **Step 4: Implement.**
  - **Sections:** each is a `Section` with its icon. Status chips are `StatusBadge`s: working `ok`, failing `danger`, unverified `neutral`; installed `ok`, damaged `danger`, not installed `neutral`.
  - **Metadata:** the `meta-grid`s become `dl` grids with `text-sm text-muted` terms. All dates go through `formatUtc(v, locale)`.
  - **Cookies:** the import keeps the hidden file input behind a `Button variant="outline" size="sm"` label, keeping its `aria-label` "Import cookies.txt for {platform}".
  - **Tools:** yt-dlp update progress uses `JobProgress` (`label` "yt-dlp update progress").
  - **Models:** each row shows the name, `StatusBadge`s and a meta line (`formatBytes(size, locale)`), plus `JobProgress`, the license `Checkbox`, and Install (primary sm) or Reinstall (outline sm).
  - **Pending:** each row shows the ref, a muted kind line and `JobActions`. "Check again" is outline sm.
  - **About:** a `dl`.
  - **`ModelOnboarding`:**
    - a controlled `Dialog` (`open` = today's condition at `ModelOnboarding.tsx:78`; closing calls `close()`), with the recommended list, the license `Checkbox` and the footer Later/"Install default models";
    - the background progress is a fixed `aside` (`fixed bottom-4 right-4 z-90 rounded-lg border-border bg-surface shadow-md`, below the shared overlay layer) holding the link and `JobProgress`;
    - the `notify` texts are translated.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/settings`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/settings apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/settings
git commit -m "feat(ui): rebuild remaining settings sections and model onboarding"
```

---

### Task 7: Diagnostics, models folder and SidecarGate — independent

**Files:**
- Modify: `features/diagnostics/DiagnosticsPage.tsx:27-150`, `features/diagnostics/ModelsDirSetting.tsx:22-89`, `features/diagnostics/issues.ts` (add `ISSUE_ACTION_KEYS`, `isDiagnosticCode`, `issueAction` and `issueDetail`), `app/SidecarGate.tsx:80,103-115`, `apps/desktop/eslint.config.js` (remove `DiagnosticsPage`, `ModelsDirSetting` and `app/SidecarGate.tsx`)
- Create: `tests/ui/features/diagnostics/diagnostics-page.test.tsx`, `tests/ui/features/diagnostics/issue-action.test.ts`, `tests/ui/features/diagnostics/fixtures.ts` (the `health`/`capabilities` objects moved from `diagnostics.test.tsx:11-63` and exported, imported by `diagnostics.test.tsx` and `diagnostics-page.test.tsx`)
- Test: `tests/ui/app/sidecar-gate.test.tsx` (must stay green)

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `ConfirmDialog`); P1 `PageHeader`, `Section`, `StatusBadge`, `Button`, `diagnosticText`, `formatBytes`, `translate`, `Icons`; `notify` from `lib/ui/notifications`.
- Produces:
  - **`ISSUE_ACTION_KEYS: Record<DiagnosticCode, MessageKey>`** (exported from `features/diagnostics/issues.ts`, with `type DiagnosticCode = components["schemas"]["DiagnosticCode"]`). It has one entry per member of the generated union (`lib/api/schema.d.ts:1882-1885`), `DIAGNOSTIC_CODE: "diagnostics.issueAction.DIAGNOSTIC_CODE"`. Because the type is a `Record` over the union, `pnpm typecheck` fails when a code is missing, and the object-literal excess-property check fails on a code that is not in the union. The runtime test in Step 1 also fails then, by reading the union from `schema.d.ts`. Today's 14 codes: `FFMPEG_MISSING`, `FFPROBE_MISSING`, `FFMPEG_INTEGRITY_FAILED`, `YTDLP_MISSING`, `BACKEND_UNAVAILABLE`, `NO_MODELS_INSTALLED`, `MODELS_DIR_UNWRITABLE`, `DISK_SPACE_LOW`, `ENCODER_UNAVAILABLE`, `CPU_ENCODER_FALLBACK`, `CUDA_UNAVAILABLE`, `CREDENTIALS_DIR_NOT_PRIVATE`, `RUNTIME_NOT_UTF8`, `LOCAL_PROVIDER_UNAVAILABLE`.
    - `LOCAL_MODEL_MISSING` is **not** a `DiagnosticCode`. It is an `ErrorCode` and a provider availability reason (`engine/frameflow/errors.py:85`), which the engine folds into a `LOCAL_PROVIDER_UNAVAILABLE` issue: summary "… for provider {id}: its model is missing.", and action = the adapter's setup hint (`engine/frameflow/diagnostics.py:254-266`). Local-model wording is therefore provider issue detail (see `issueDetail`), not an `issueAction` key.
  - **`isDiagnosticCode(code: string): code is DiagnosticCode`** is `Object.hasOwn(ISSUE_ACTION_KEYS, code)`. `Object.hasOwn` alone does not narrow `string`, and indexing the `Record<DiagnosticCode, …>` with a `string` is TS7053 under `strict`, so the guard is required.
  - **`issueAction(t: T, code: string, fallback: string): string`** is `isDiagnosticCode(code) ? t(ISSUE_ACTION_KEYS[code]) : fallback` (the engine's `action`, as received). The summary uses P1's `diagnosticText`.
  - **`issueDetail(issue: DiagnosticIssue): string | null`** returns `` `${issue.summary} ${issue.action}` `` for `LOCAL_PROVIDER_UNAVAILABLE` (which provider, whether its model is missing, and the adapter's hint, all engine text shown verbatim). For an unknown code it returns `null`, because the summary and action fallbacks already show the raw text. For every other known code it also returns `null`: their engine `action` is a fixed string, and the `en` `issueAction` value is copied from it (Step 3).
  - **Unchanged:** `loadDiagnostics`, `diagnosticsReportText` and `sortIssues`.
  - **`app/SidecarGate.tsx`:**
    - `RestartEngineButton({ className? })` keeps its signature. It renders `Button` (default primary) with `cn(className)` merged and the text `diagnostics.engine.restart` "Restart engine". P1's `AppShell` keeps passing whatever it passes.
    - The restart-failure reason at :80 becomes `translate("diagnostics.engine.restartFailed")` ("The local engine could not be restarted.").
    - `EngineGate` keeps its `fieldset disabled aria-busy`, with `engine-root` replaced by `m-0 min-w-0 border-0 p-0`.
    - The gate logic is untouched.

- [ ] **Step 1: Write the failing test**

```tsx
import { beforeEach, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { translateIn } from "@/i18n";
import { useConnectionStore } from "@/lib/connection-store";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { capabilities, health } from "./fixtures";

// Tauri commands and the native folder picker are mocked; `vi.hoisted` lets the factories and the tests share the spies.
const desktop = vi.hoisted(() => ({
  getModelsDir: vi.fn(async () => ({ path: "/models", is_default: true })),
  setModelsDir: vi.fn(async () => ({ state: "ready" as const, port: 5000 })),
}));
vi.mock("@/lib/desktop", () => desktop);
const dialog = vi.hoisted(() => ({ open: vi.fn(async () => "/Volumes/Big/models") }));
vi.mock("@tauri-apps/plugin-dialog", async (importOriginal) => ({ ...(await importOriginal<object>()), open: dialog.open }));

beforeEach(() => {
  vi.clearAllMocks(); // clears calls, keeps the implementations above
  // refreshSidecarConnection reuses the stored API for the same URL/token (app/SidecarGate.tsx:16), so without this
  // a later test would keep the first test's mock API and its issues.
  useConnectionStore.getState().reset();
});
const diagnosticsApi = () => createMockApi().on("GET", "/health", health).on("GET", "/capabilities", capabilities);

it("shows engine state, sorted translated issues and the models folder", async () => {
  renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  expect(await screen.findByRole("heading", { level: 1, name: "Diagnostics" })).toBeVisible();
  const issues = await screen.findByRole("list", { name: "Issues" });
  expect(within(issues).getAllByRole("listitem").map((li) => li.dataset.code)).toEqual(["FFMPEG_MISSING", "DISK_SPACE_LOW", "CPU_ENCODER_FALLBACK"]);
  expect(within(issues).getByText(translateIn("en", "diagnostics.codes.FFMPEG_MISSING"))).toBeVisible();
  expect(within(issues).getByText(translateIn("en", "diagnostics.issueAction.FFMPEG_MISSING"))).toBeVisible();
  expect(await screen.findByText("/models (default)")).toBeVisible(); // exact: capabilities.models_dir "/tmp/models" may also show
});
it("shows a local provider's model problem as provider detail", async () => {
  const issue = { code: "LOCAL_PROVIDER_UNAVAILABLE", severity: "warning", area: "tts", summary: "Local voice (F5-TTS) for provider f5: its model is missing.", action: "Download the F5-TTS model, then restart the engine." };
  renderApp({ route: "/diagnostics", api: createMockApi().on("GET", "/health", health).on("GET", "/capabilities", { ...capabilities, issues: [issue] }) });
  const row = within(await screen.findByRole("list", { name: "Issues" })).getByRole("listitem");
  expect(within(row).getByText(translateIn("en", "diagnostics.codes.LOCAL_PROVIDER_UNAVAILABLE"))).toBeVisible();
  expect(within(row).getByText(translateIn("en", "diagnostics.issueAction.LOCAL_PROVIDER_UNAVAILABLE"))).toBeVisible();
  expect(row.querySelector('[data-slot="issue-detail"]')).toHaveTextContent(`${issue.summary} ${issue.action}`);
});
it("asks before changing the models folder because the engine restarts", async () => {
  const { user } = renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  expect(await screen.findByText("/models (default)")).toBeVisible();

  // "Use default": confirm first; Cancel changes nothing.
  await user.click(screen.getByRole("button", { name: "Use default" }));
  let confirm = await screen.findByRole("alertdialog", { name: "Change models folder" });
  expect(confirm).toHaveTextContent("Changing the models folder restarts the engine.");
  await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(desktop.setModelsDir).not.toHaveBeenCalled();

  // "Choose folder…": the native picker, then the same confirmation, then the change.
  await user.click(screen.getByRole("button", { name: "Choose folder…" }));
  expect(dialog.open).toHaveBeenCalledWith(expect.objectContaining({ directory: true, multiple: false, title: "Choose models folder" }));
  confirm = await screen.findByRole("alertdialog", { name: "Change models folder" });
  await user.click(within(confirm).getByRole("button", { name: "Change folder" }));
  await waitFor(() => expect(desktop.setModelsDir).toHaveBeenCalledWith("/Volumes/Big/models"));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  // The folder is read again after the change (call order, not a count, so StrictMode double effects do not matter).
  expect(desktop.getModelsDir.mock.invocationCallOrder.at(-1)).toBeGreaterThan(desktop.setModelsDir.mock.invocationCallOrder[0]);

  await user.click(screen.getByRole("button", { name: "Use default" }));
  await user.click(within(await screen.findByRole("alertdialog", { name: "Change models folder" })).getByRole("button", { name: "Change folder" }));
  await waitFor(() => expect(desktop.setModelsDir).toHaveBeenLastCalledWith(null));
});
it("copies a report without the token", async () => {
  const { user } = renderApp({ route: "/diagnostics", api: diagnosticsApi() });
  await screen.findByRole("list", { name: "Issues" }); // the button is disabled until the snapshot loads
  // userEvent.setup() (inside renderApp) installs its clipboard stub on navigator, so spy after rendering.
  const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
  await user.click(screen.getByRole("button", { name: "Copy report" }));
  expect(writeText).toHaveBeenCalledOnce();
  const report = writeText.mock.calls[0][0];
  expect(JSON.parse(report)).toMatchObject({ sidecar: { state: "ready", port: 5000 }, health: { ok: true }, capabilities: { ok: true } });
  expect(report).not.toContain('"token"');
  expect(report).not.toContain("ws://"); // no connection details either
  expect(await screen.findByText("Report copied")).toBeVisible(); // the success toast (AppShell's ToastViewport)
});
it("shows diagnostics in Vietnamese", async () => {
  renderApp({ route: "/diagnostics", api: diagnosticsApi(), locale: "vi" });
  expect(await screen.findByRole("heading", { level: 1, name: translateIn("vi", "diagnostics.page.title") })).toBeVisible();
  const issues = await screen.findByRole("list", { name: translateIn("vi", "diagnostics.sections.issues") });
  expect(within(issues).getByText(translateIn("vi", "diagnostics.issueAction.FFMPEG_MISSING"))).toBeVisible();
});
```

And `tests/ui/features/diagnostics/issue-action.test.ts`, which fails when a generated `DiagnosticCode` has no entry (it reads the union the same way as `tests/ui/i18n/engine-codes.test.ts:7-8`):

```ts
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { hasMessage, translateIn, type T } from "@/i18n";
import { ISSUE_ACTION_KEYS, issueAction, issueDetail } from "@/features/diagnostics/issues";

const schema = readFileSync(resolve(process.cwd(), "src/lib/api/schema.d.ts"), "utf8");
const codes = [...(/\bDiagnosticCode: ((?:"[^"]+"\s*\|?\s*)+);/.exec(schema)![1].matchAll(/"([^"]+)"/g))].map((m) => m[1]);
const tIn = (locale: "en" | "vi") => Object.assign((k: string, p?: Record<string, string | number>) => translateIn(locale, k as never, p), { plural: () => "" }) as unknown as T;

describe("issueAction", () => {
  it("has exactly one action key per generated DiagnosticCode", () => {
    expect(codes.length).toBeGreaterThan(0);
    expect(codes.filter((c) => !Object.hasOwn(ISSUE_ACTION_KEYS, c))).toEqual([]); // a new engine code with no entry
    expect(Object.keys(ISSUE_ACTION_KEYS).filter((c) => !codes.includes(c))).toEqual([]); // e.g. LOCAL_MODEL_MISSING
    for (const c of codes) expect(hasMessage(ISSUE_ACTION_KEYS[c as keyof typeof ISSUE_ACTION_KEYS])).toBe(true);
  });
  it("translates known codes and keeps unknown engine text", () => {
    expect(issueAction(tIn("en"), "RUNTIME_NOT_UTF8", "raw")).toBe("Reinstall FrameFlow.");
    expect(issueAction(tIn("vi"), "RUNTIME_NOT_UTF8", "raw")).toBe(translateIn("vi", "diagnostics.issueAction.RUNTIME_NOT_UTF8"));
    expect(issueAction(tIn("en"), "LOCAL_MODEL_MISSING", "As received")).toBe("As received");
    expect(issueAction(tIn("en"), "toString", "As received")).toBe("As received");
  });
  it("keeps local provider wording as provider detail", () => {
    const base = { severity: "warning", area: "translation", summary: "Local translation (Ollama) for provider ol: its model is missing.", action: "Run: ollama pull qwen2.5" } as const;
    expect(issueDetail({ ...base, code: "LOCAL_PROVIDER_UNAVAILABLE" })).toBe(`${base.summary} ${base.action}`);
    expect(issueDetail({ ...base, code: "DISK_SPACE_LOW" })).toBeNull();
  });
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/diagnostics`
Expected: FAIL.

- [ ] **Step 3: Add the keys:**
  - `diagnostics.page.{title "Diagnostics", eyebrow "Troubleshooting", copyReport "Copy report", copied "Report copied"}`;
  - `diagnostics.engine.{restart, restartFailed, exitCode "Exit code {code}", stderr}`;
  - `diagnostics.engineState.{ready,starting,unavailable,incompatible,shutting_down}`;
  - `diagnostics.sections.{engine,issues,runtime,tools,backends,hardware,logs}` (titles from `DiagnosticsPage.tsx`), plus `fields.*` for the runtime, backend and hardware rows;
  - the two log paths;
  - `issueAction.*`: one key per generated `DiagnosticCode` (no `LOCAL_MODEL_MISSING`), `en` copied from the engine's action text in `engine/frameflow/diagnostics.py`:
    - `FFMPEG_MISSING`, `FFPROBE_MISSING`: "Reinstall FrameFlow. In development, set FRAMEFLOW_FFMPEG_DIR or put FFmpeg on PATH." (`_FFMPEG_ACTION`, :101-103);
    - `FFMPEG_INTEGRITY_FAILED`: "Reinstall FrameFlow; do not replace files inside the app.";
    - `YTDLP_MISSING`: "Restart FrameFlow to restore the bundled yt-dlp, or roll back in Settings → Tools.";
    - `BACKEND_UNAVAILABLE`: "Install a model in Settings → Models, then restart the engine from Diagnostics." (`_BACKEND_ACTION`, :104);
    - `NO_MODELS_INSTALLED`: "Open Settings → Models and install the model selected for your preset.";
    - `MODELS_DIR_UNWRITABLE`: "Choose another models folder in Diagnostics.";
    - `DISK_SPACE_LOW`: "Free disk space or move the models folder to a larger drive.";
    - `ENCODER_UNAVAILABLE`: "Reinstall FrameFlow; then open Diagnostics and copy the report.";
    - `CPU_ENCODER_FALLBACK`: "Renders will be slower; this is expected without a supported GPU.";
    - `CUDA_UNAVAILABLE`: "Install or update the NVIDIA driver to use GPU acceleration.";
    - `CREDENTIALS_DIR_NOT_PRIVATE`: "Quit FrameFlow; it recreates the folder with owner-only access on next start.";
    - `RUNTIME_NOT_UTF8`: "Reinstall FrameFlow.";
    - `LOCAL_PROVIDER_UNAVAILABLE`: "Open Settings → Providers for setup steps." (the engine's default; a provider-specific hint shows through `issueDetail`);
  - `diagnostics.issueDetail` "Provider detail" (the visually hidden label of the `issue-detail` line);
  - `modelsDir.*` (`ModelsDirSetting.tsx:26-84`): `title` "Models folder", `current` "{path}", `currentDefault` "{path} (default)", `loading`, `choose` "Choose folder…", `useDefault` "Use default", `pickerTitle` "Choose models folder", `confirmTitle` "Change models folder", `confirmMessage` (:70-74 verbatim), `confirm` "Change folder".

- [ ] **Step 4: Implement.**
  - **Header:** `PageHeader` with the title and a "Copy report" outline button (`Icons.copy`) in `actions`, disabled until the snapshot loads (as today, :143). It awaits `navigator.clipboard.writeText(diagnosticsReportText(snapshot))`, then calls `notify(t("diagnostics.page.copied"), "success")`; a rejected write calls `notify(String(error), "error")` instead (the browser's text, shown as received).
  - **Local engine `Section`:** a state `StatusBadge`, the reason, the exit code, the stderr tail in a scrollable `pre` (`font-mono text-xs`), and `RestartEngineButton` (it replaces the inline button at :45-51).
  - **Issues `Section`:** `ul aria-label={t("diagnostics.sections.issues")}` ("Issues" in `en`). Each `li` keeps `data-code` and holds a severity `StatusBadge` (error `danger`, warning `warn`, info `info`), the `diagnosticText(t, code, summary)` line, the muted `issueAction(t, code, action)` line and, when `issueDetail(issue)` is not `null`, a muted `text-sm` line `data-slot="issue-detail"` with that engine text (preceded by a visually hidden `diagnostics.issueDetail` label).
  - **Runtime, Tools, Backends, Hardware:** `dl` key/value lists of the same fields instead of raw JSON (RAM via `formatBytes`).
  - **Failures:** health and capability failures use `ErrorBanner`.
  - **`ModelsDirSetting`:** a `Section` (`Icons.folder`) showing the path with "(default)", plus the outline buttons "Choose folder…" and "Use default". The confirmation is `ConfirmDialog destructive={false}` with the restart message. Errors show as `role="alert"` text.
  - **`SidecarGate`:** per Interfaces.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/diagnostics tests/ui/app/sidecar-gate`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/diagnostics apps/desktop/src/app/SidecarGate.tsx apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/diagnostics
git commit -m "feat(ui): rebuild diagnostics, models folder and engine restart controls"
```

---

### Task 8: Project library page (after Tasks 2 and 3)

**Files:**
- Modify: `features/sources/LibraryPage.tsx:53-95`, `apps/desktop/eslint.config.js` (remove `LibraryPage`)
- Test: `tests/ui/features/sources/library.test.tsx` (the "project batch library" describe, :19-63). P2 does not edit this file (see "Shared with P2").

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `Pagination`, `NativeSelect`, `LoadingState`); Task 2 (`batchStatusLabel`, `batchStatusTone`, `BATCH_STATUSES`); Task 3 (`DeleteWorkspaceButton`); P1 `PageHeader`, `StatusBadge`, `EmptyState`, `Input`, `Button`, `formatUtc`, `Icons`.
- Produces: nothing new.

- [ ] **Step 1: Update and write the failing tests.**
  - `:27`: `getByText("1–1")` becomes `getByText("1–1 of 1 batches")`.
  - `:56`: `{ selector: ".tone-danger" }` becomes `within(screen.getByRole("table")).getByText("Failed")` (the status cell).
  - Add:

```tsx
it("shows the library in Vietnamese with localized dates", async () => {
  const batch = fx.batchView().batch;
  renderApp({ route: "/projects/p1", api: createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", BATCHES, { items: [batch], total: 1, next_cursor: null }), locale: "vi" });
  expect(await screen.findByRole("columnheader", { name: translateIn("vi", "library.table.done") })).toBeVisible();
  expect(screen.getByText(formatUtc(batch.created_at, "vi"))).toBeVisible();
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/sources/library -t "project batch library|Vietnamese"`
Expected: FAIL.

- [ ] **Step 3: Add the `library.*` keys** (`en` verbatim from `LibraryPage.tsx:54-92`):
  - `header.{back "Projects", folder "Project folder", newBatch "New batch"}`;
  - `filters.*`: name, search, placeholder, status, all, clear, find;
  - `table.*`: batch, status, videos, done, failed, created, actions, untitled "Untitled batch", preset "Preset: {name}", loading, emptyFiltered + help, empty + help;
  - `pager.noun` "batches".

- [ ] **Step 4: Implement.**
  - **Header:** `PageHeader` with `back={{ to: "/", label }}`, the project name as the title and `root_path` as the description (`truncate`, `title`). Actions: Project folder (outline, `Icons.folder`), `DeleteWorkspaceButton`, and New batch (primary `lg`, `Icons.add`).
  - **Filters:** a `form role="search"` row with the search `Input` and `Icons.search`, the status `NativeSelect` and the "Clear filters" outline button. The accessible names stay "Search batches" and "Filter by status".
  - **Table:** token borders, `text-sm`, right-aligned numeric columns, a status `StatusBadge` and the muted created date `formatUtc(created_at, locale)`. The row action is `DeleteWorkspaceButton iconOnly`. Inside the table, loading shows `LoadingState` and empty shows `EmptyState` (`Icons.video`).
  - **Pager:** `Pagination noun={t("library.pager.noun")}`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/sources/library tests/ui/features/projects/workspace-deletion`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/sources/LibraryPage.tsx apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/sources/library.test.tsx
git commit -m "feat(ui): rebuild the project batch library"
```

---

### Task 9: SourceCard and pipeline stages (after Task 2)

**Files:**
- Modify: `features/sources/SourceCard.tsx` (constants :35-46; copy :81-102, :119, :140, :176; view :188-240), `features/sources/pipeline-stages.ts` (`STAGES` :9-15, `AI_LABEL` :23, `STATE_TEXT` :36-38; `IconName` from `@/components/app/icons`), `features/sources/labels.ts`, `apps/desktop/eslint.config.js` (remove `SourceCard`)
- Test: `tests/ui/features/sources/source-card-modes.test.tsx`, `tests/ui/features/sources/library.test.tsx` (the "source card" describe, :65-268). P2 does not edit this file; its location expectations at :71 and :104 stay as they are (`renderWithApi` has a catch-all route, see "Shared with P2").

**Interfaces:**
- Consumes:
  - Task 1 (`ErrorBanner`, `ConfirmDialog`);
  - Task 2 (`JobActions`, `RetryDialog`, `PipelineStartDialog`, `attentionLabel`, `jobKindLabel`);
  - Task 5 (`WORKFLOW_MODES` getters; soft link, see Execution order);
  - P2's `lib/ui/JobProgress`, unchanged;
  - P1 `StatusBadge`, `Tooltip*`, `IconButton`, `Button`, `Icons`, `formatDurationMs`.
  - P2's `video-setup-model.ts` `SETUP_STATUS_LABEL` is **not** used anymore and not edited. P3 uses its own `batch.card.setupStatus.<status>` keys.
- Produces:
  - `pipelineStages(summary, liveState?, renderState?)` keeps its signature and its `Stage` shape. `icon` is now an `IconName` (`download`, `subtitles`, `translate`, `voice`, `render`). `label` and `detail` come from `translate("batch.stages.*")`.
  - `labels.ts`: `PLATFORM_LABEL` becomes `platformLabel(p: Platform): string` (brand names as data; `local` → `batch.card.localFile` "Local file"). `REVIEW_LABEL` and `outputLabel` have no importers and are deleted.
  - DOM hooks for tests (P3-owned attributes, not styling):
    - `data-slot="card-status"` on the status row;
    - `data-slot="mode"` and `data-tone` on a `span` wrapping the mode badge;
    - `data-slot="workflow-status"` and `data-tone` on the workflow-status wrapper;
    - `data-slot="stage"` and `data-state` on each stage `li`.

- [ ] **Step 1: Update and write the failing tests.**
  - `source-card-modes.test.tsx`:
    - the mode pill is found via `document.querySelector('[data-slot="mode"]')`, with `toHaveTextContent(label)` and `toHaveAttribute("data-tone", "neutral"|"info"|"accent")`;
    - its help is checked by hovering it, then `findByRole("tooltip")` with the `en` help from the Task 5 table;
    - `.workflow-status-pill` becomes `[data-slot="workflow-status"]`;
    - the Vietnamese labels become `en`: "AI running", "Awaiting approval", "AI needs you", "AI setup needed", "Ask AI to revise".
  - `library.test.tsx`:
    - `.source-meta` becomes `[data-slot="card-status"]`;
    - `.stage-control` becomes `[data-slot="stage"]`;
    - the `.warn-banner` checks become `within(article).queryByRole("alert")`;
    - the two `toHaveClass("job-progress-detail")` checks (:250, :256) become `toBeVisible()`; the class belongs to P2's `JobProgress`;
    - the regenerate flow uses `alertdialog`.
  - Add:

These go in `source-card-modes.test.tsx`, reusing its `aiSummary` and `run` helpers (:15-18). Add the imports `translateIn` (`@/i18n`) and `attentionLabel` (`@/features/jobs/states`). `renderWithApi`'s fourth argument is `{ locale }` (`tests/ui/support/render-with-api.tsx:15`).

```tsx
it("labels the card in Vietnamese", () => {
  const summary = aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) });
  renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi(), undefined, { locale: "vi" });
  expect(screen.getByRole("link", { name: translateIn("vi", "batch.card.workflowStatus.awaiting_approval") }))
    .toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  expect(screen.getByRole("list", { name: translateIn("vi", "batch.stages.label") })).toBeVisible();
  expect(document.querySelector('[data-slot="card-status"]')).toHaveTextContent(translateIn("vi", "batch.card.setupStatus.needs_setup"));
});
it("puts the review hint in the review action's tooltip and keeps its name", async () => {
  // The same summary as library.test.tsx "opens pending subtitle approval…" (:98), where the button is enabled and clicked.
  const summary = fx.sourceSummary({ active_extraction_status: "complete", pending_extraction_id: "e2", review: { state: "needs_attention", reasons: ["EXTRACTION_REPLACEMENT_PENDING"], job_kind: "extract", job_state: "waiting_review" } });
  const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
  const action = screen.getByRole("button", { name: "Review new subtitles" }); // accessible name = IconButton `label`
  expect(action).toBeEnabled();
  await user.hover(action);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("Review new subtitles");
  expect(tip).toHaveTextContent("New subtitles are ready. Click to review and approve them.");
});
it("lists every issue in the issue button's tooltip", async () => {
  const summary = fx.sourceSummary({ review: { state: "needs_attention", reasons: ["TTS_OVERFLOW", "PROVIDER_OUTCOME_UNKNOWN"], job_kind: "tts", job_state: "waiting_review" } });
  const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
  const labels = [attentionLabel("TTS_OVERFLOW"), attentionLabel("PROVIDER_OUTCOME_UNKNOWN")];
  const trigger = screen.getByRole("button", { name: `2 problems: ${labels.join(" ")}` }); // today's name, unchanged
  await user.hover(trigger);
  const tip = await screen.findByRole("tooltip");
  expect(within(tip).getAllByRole("listitem").map((li) => li.textContent)).toEqual(labels);
});
```

`fx.sourceSummary()` defaults to `effective_workflow_mode: "manual"` and `setup_status: "needs_setup"` (`tests/ui/support/fixtures.ts:62-71`). So the review-hint fixture shows the review action (`pending_extraction_id` set, `SourceCard.tsx:97`). The issue fixture has no pending extraction, no `DEPENDENCIES_STALE` and no `VIETSUB_REVIEW_REQUIRED`, so `reviewAction` is `null` and the issue trigger shows (`SourceCard.tsx:198`, `issues.length > 0 && !reviewAction`).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/sources/source-card-modes tests/ui/features/sources/library`
Expected: FAIL.

- [ ] **Step 3: Add the keys.**

  **`batch.card.*`:**
  - `waitingTitle` "Video — waiting for download", `open` "Open {title}", `failedKind` "{kind} failed";
  - `setupStatus.*`, with `en` equal to today's `SETUP_STATUS_LABEL` values (`video-setup-model.ts:148-155`);
  - `workflowStatus.{ai_running,awaiting_approval,ai_needs_you,ai_config_missing}`, with `vi` verbatim from `SourceCard.tsx:42-45` and `en` per Step 1;
  - `askAiRevise` (`vi` "Yêu cầu AI sửa", `en` "Ask AI to revise");
  - the review actions and hints (:98-102), and `problems` `{ one: "Problem: {list}", other: "{count} problems: {list}" }`;
  - `retryDownload`, `regenerate`, and the regenerate confirmation (:235);
  - `vietsubReady` "Vietsub is ready. Review it in the Editor before starting Voice." plus the link label `reviewInEditor` "Review Vietsub in Editor";
  - `queued` "Queued — waiting for a worker", `processing` "Processing video", `output` "Output";
  - the thrown messages `needsSaveFirst` (:119) and `anotherStepNeedsAttention` (:140, :176).

  **`batch.stages.*`:**
  - `label` "Pipeline steps", the five stage labels and `preview` "Preview";
  - `state.*` (from `STATE_TEXT`) and `detail` "{label}: {state}";
  - `openDetails` " · Open details" and `clickToContinue` " · Click to continue", as full suffix sentences;
  - the button names as full sentences: `startStage` "Start {label}", `retryStage` "Retry {label}", `reviewStage` "Review {label}", `openStage` "Open {label}";
  - `downloadFailed` "Download failed".

- [ ] **Step 4: Implement.**
  - **Card frame:** an `article` with `rounded-lg border-border bg-surface`.
  - **Thumbnail:** the link behaviour is unchanged, with the `Icons.video` placeholder (`data-testid="thumb-placeholder"`) and a duration chip from `formatDurationMs(ms, locale)`.
  - **Platform badge:** a `Tooltip` around a focusable span (`role="img"`, `aria-label` = `platformLabel`).
  - **Issues trigger:** an `IconButton` with `icon={Icons.warning}`, `label={t.plural("batch.card.problems", issues.length, { count: issues.length, list: issues.join(" ") })}` (the accessible name stays today's "Problem: …" / "2 problems: …", which `library.test.tsx:203-222` and `batch-sources-live.test.tsx:30` query) and `tooltip={<ul>{issues.map((i) => <li key={i}>{i}</li>)}</ul>}`. P1's `IconButton` renders `tooltip` under the label in its tooltip and does not change `aria-label` (`components/app/IconButton.tsx:16-17,32,45`). Danger text tokens when `failed`.
  - **Status row** (`data-slot="card-status"`):
    - the setup-status `StatusBadge`;
    - the mode badge (wrapper per Interfaces) inside a `Tooltip` showing `modeInfo.help`;
    - the workflow-status badge, a link when `statusTo` is set;
    - the review-action `IconButton` with `icon={Icons.review}`, `label={reviewAction}` (accessible name unchanged: "Review new subtitles", "Restart Translation and Voice", "Review Vietsub") and `tooltip={reviewHint}`; `disabled` and `onClick` as today (`SourceCard.tsx:211-212`).
  - **Title link:** `truncate` with `title`.
  - **Stage strip:** an `ol aria-label`. Each `li` holds:
    - a round stage button with its `Icons` icon, the tone from `STAGE_TONE` via token classes, the `aria-label`/`aria-current` logic unchanged and a `Tooltip` showing the detail;
    - the small retry and regenerate `IconButton size="sm"`s.
  - **Below the strip:** the AI run detail, the "Ask AI to revise" outline sm link, the Vietsub sentence and its link, `JobProgress` with the `JobActions cancelOnly` action, `ErrorBanner`, the dialogs and the "Output" outline sm button (`Icons.folder`).
  - Every `navigate(paths.setup|extraction|editor…)` stays as it is.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/sources/source-card-modes tests/ui/features/sources/library tests/ui/features/sources/batch-sources-live`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/sources/SourceCard.tsx apps/desktop/src/features/sources/pipeline-stages.ts apps/desktop/src/features/sources/labels.ts apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features/sources
git commit -m "feat(ui): rebuild the video card and pipeline stage strip"
```

---

### Task 10: Batch intake, batch review and BatchSources (after Tasks 2 and 3)

**Files:**
- Modify: `features/sources/BatchIntakePage.tsx:65-96`, `features/sources/BatchSources.tsx:42-50`, `features/sources/intake-rows.ts:9,33,42,44,48-51` (messages through `translate`; signatures unchanged), `features/jobs/BatchReviewPage.tsx:22-33,100-138`, `apps/desktop/eslint.config.js` (remove `BatchIntakePage`, `BatchSources`, `BatchReviewPage`)
- Test: `tests/ui/features/sources/{intake,intake-rows}.test.*`, `tests/ui/features/jobs/batch-review.test.tsx`, `tests/ui/features/sources/batch-sources-live.test.tsx`. In `batch-review.test.tsx`, line :98 is P2's only edit to P3's tests (its location expectation). Rebase onto P2 first, leave that line as P2 wrote it, and keep P2's version on a conflict.

**Interfaces:**
- Consumes: Task 1 (`ErrorBanner`, `LoadingState`, `Pagination`, `NativeSelect`); Task 2 (`batchStatusLabel`, `batchStatusTone`, `attentionLabel`, `PipelineStartDialog`); Task 3 (`DeleteWorkspaceButton`); P1 `PageHeader`, `Section`, `Field`, `StatusBadge`, `EmptyState`, `IconButton`, `Textarea`, `Input`, `Icons`, `t.plural`.
- Produces: `validateRows`, `parseUrlLines`, `intakeOutcomeLabel`, `MAX_INPUTS` and `IntakeRow` keep their signatures. `BatchSources` props are unchanged.

- [ ] **Step 1: Update and write the failing tests.**
  - `intake-rows.test.ts`: add `beforeEach(() => setActiveLocale("en"))`.
  - `batch-review.test.tsx:48`: `querySelectorAll(".stat-tile")` becomes `within(region).getAllByRole("group")` with length 4.
  - Add:

These go in `batch-review.test.tsx`, on its existing `ROUTE`, `baseApi(view)` and `fx` helpers (:14-26). The start flow is `BatchReviewPage.tsx:57-71`: "Start all ready (n)" counts the sources with `setup_status === "ready_to_start"`, opens `PipelineStartDialog` (default choice `translated`), and "Start processing" posts `startReady` to `/batches/b1/start-ready` (`features/sources/api.ts:77-78`). `StartReadyResponse` is `{ batch_id, results: StartReadyItem[] }` with `StartReadyItem = { source_id, started, job_ids, error_code?, ai_run_id? }`.

```tsx
const readyToStart = (): BatchView => fx.batchView({ batch: { revision: 1, status: "needs_review" }, sources: [
  fx.batchItem({ source: { id: "s1", title: "s1" }, review: fx.review({ state: "pending", job_id: null, job_kind: null, job_state: null, job_revision: null }), setup_status: "ready_to_start" }),
  fx.batchItem({ source: { id: "s2", title: "s2" }, review: fx.review({ state: "pending", job_id: null, job_kind: null, job_state: null, job_revision: null }), setup_status: "ready_to_start" }),
] });
const started = (...ids: string[]) => ({ batch_id: "b1", results: ids.map((id) => ({ source_id: id, started: true, job_ids: [`j-${id}`], error_code: null, ai_run_id: null })) });

it.each([
  { name: "one result", response: started("s1"), notice: "Started 1 video." },
  { name: "two results", response: started("s1", "s2"), notice: "Started 2 videos." },
  {
    name: "one started, one failed",
    response: { batch_id: "b1", results: [...started("s1").results, { source_id: "s2", started: false, job_ids: [], error_code: "SETUP_INCOMPLETE", ai_run_id: null }] },
    notice: "Started 1 video; 1 could not start (open Set up).",
  },
])("reports started counts with plural forms ($name)", async ({ response, notice }) => {
  const api = baseApi(readyToStart()).on("POST", "/batches/b1/start-ready", response);
  const { user } = renderApp({ route: ROUTE, api });
  await user.click(await screen.findByRole("button", { name: "Start all ready (2)" }));
  const dialog = await screen.findByRole("dialog", { name: "Choose how to run" });
  await user.click(within(dialog).getByRole("button", { name: "Start processing" }));
  await waitFor(() => expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", path: "/batches/b1/start-ready", body: { until: "translated" } })));
  // findByText matches the element's whole text, so this is exact: no "1 videos", and the failure clause only in the third case.
  expect(await screen.findByText(notice)).toHaveAttribute("role", "status");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
it("shows batch review in Vietnamese", async () => {
  renderApp({ route: ROUTE, api: baseApi(), locale: "vi" });
  expect(await screen.findByRole("region", { name: translateIn("vi", "batch.review.summary") })).toBeVisible();
  expect(screen.getByRole("button", { name: translateIn("vi", "batch.review.renderAll", { count: 1 }) })).toBeVisible();
});
```

Add `translateIn` (`@/i18n`) to the imports. The `en` notices above are `t.plural("batch.review.started", n, { count: n })`, or the whole sentence `t.plural("batch.review.startedWithFailures", n, { count: n, failed })` when any result has an `error_code` (today's rule, `BatchReviewPage.tsx:66-68`; Step 3). Today's hand-built string already produces these notices, so the plural test passes before and after the change: it guards the move to `t.plural`. In Step 2 the Vietnamese test is the one that fails (first on the missing `batch.review.*` keys, then, after Step 3, on today's English literals until Step 4).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/jobs/batch-review tests/ui/features/sources/intake`
Expected: FAIL.

- [ ] **Step 3: Add the keys.**
  - **`batch.intake.*`** (`en` verbatim from `BatchIntakePage.tsx:66-94` and `intake-rows.ts`), with `duplicateOf` "Duplicate of row {row}", `tooMany` "At most {max} inputs per batch", `rowLabel` "Row {n}", `removeRow` "Remove row {n}".
  - **`batch.review.*`** (`en` verbatim from `BatchReviewPage.tsx`), with these plurals:
    - `started` `{ one: "Started {count} video.", other: "Started {count} videos." }`;
    - `startedWithFailures` `{ one: "Started {count} video; {failed} could not start (open Set up).", other: "Started {count} videos; {failed} could not start (open Set up)." }`. This is one whole sentence chosen instead of `started` when any result has an `error_code`; nothing is appended to `started`. The plural form follows `{count}` (started); "{failed} could not start" reads correctly for every `failed` count in English, and `vi` has no plural forms. `BatchReviewPage` computes `const notice = failed ? t.plural("batch.review.startedWithFailures", started, { count: started, failed }) : t.plural("batch.review.started", started, { count: started })`;
    - `staleItems` `{ one: "Not rendered: dependencies changed — open in editor ({count} item)", other: "Not rendered: dependencies changed — open in editor ({count} items)" }`.
  - **Review sentence keys:** `startAll` "Start all ready ({count})", `renderAll` "Render all ready ({count})", `notRendered` "Not rendered: {reason}", `outcomes` "{completed} completed · {failed} failed · {total} total", the skipped-reason labels, `summary` "Batch summary".
  - **`batch.sources.*`** (title "Videos", search, loading, empty states, `noun` "videos").

- [ ] **Step 4: Implement.**
  - **`BatchIntakePage`:**
    - `PageHeader` with `back={{ to: paths.project(id), label: project.name }}`, the title "Add videos" and the description;
    - one `Section` (`Icons.upload`) containing, in order:
      - `Field` Batch name;
      - `Field` Paste links (`Textarea`);
      - the outline buttons "Add links" and "Add video files…" (`Icons.file`);
      - the inputs table (`aria-label="Inputs"`; each row keeps its `aria-label` "Row n" and shows a kind `StatusBadge`, the value `truncate` with `title`, an ok/danger status, and a remove `IconButton`);
      - `Field` "Pre-fill setup (optional)" (`NativeSelect`);
      - primary `lg` "Download all", followed by the muted help.
  - **`BatchReviewPage`:**
    - `PageHeader`: the batch name as title; a status `StatusBadge` and the preset in the description; actions `DeleteWorkspaceButton`, outline "Start all ready (n)" and primary "Render all ready (n)";
    - the start notice (`role="status"`) and the `ErrorBanner`s (the start error carries a "Retry start" child button), then the import-results `Section` and `LoadingState`;
    - the stat tiles: `section aria-label="Batch summary"` with four `StatTile`s (`role="group"`, `aria-label` = label, an `Icons` icon and a tone tint);
    - the progress `section` keeps its data-driven inline widths and uses token colours;
    - per-source results show as `role="status"` lines, followed by `BatchSources`.
  - **`BatchSources`:**
    - a header row with the title and the search `Input`;
    - then `ErrorBanner` and `LoadingState`;
    - then a `grid` of cards, with `EmptyState` (`Icons.video`) when it is empty, and `Pagination noun`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pnpm --filter desktop exec vitest run tests/ui/features/jobs tests/ui/features/sources/intake tests/ui/features/sources/batch-sources-live`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/sources/BatchIntakePage.tsx apps/desktop/src/features/sources/BatchSources.tsx apps/desktop/src/features/sources/intake-rows.ts apps/desktop/src/features/jobs/BatchReviewPage.tsx apps/desktop/src/i18n apps/desktop/eslint.config.js tests/ui/features
git commit -m "feat(ui): rebuild batch intake and batch review"
```

---

### Task 11: Legacy CSS deletion, guard test, full check, visual pass (after Tasks 1–10)

**Files:**
- Delete: `app/workspace-settings.css`
- Modify: `styles/index.css` (remove only the `@import "../app/workspace-settings.css" layer(legacy);` line; this one-line edit to a P1 file is allowed by the contract amendment), `tests/ui/app/layout-css.test.ts` (delete the remaining "top-aligns the Settings → Workflow fields" case at :26-30, and the whole `describe("layout CSS")` if it is now empty; keep the CSP test)
- Create: `tests/ui/app/p3-no-legacy.test.ts`
- Not deleted here: `features/sources/library-repair.css` (still imported through `lib/ui/notifications.tsx:3`), `app.css`, `ui.css`, `styles.css`, `theme.css` and `compact-shell.css`, which hold rules shared with P1/P2 screens. All of these belong to P4.

**Interfaces:**
- Consumes: every earlier task.
- Produces: the guard test.

- [ ] **Step 1: Write the guard test** `tests/ui/app/p3-no-legacy.test.ts`.
  - It reads, with `node:fs`, every `.ts`/`.tsx` file under:
    - `src/features/{projects,settings,presets,diagnostics,jobs}`, minus `features/settings/GeneralSection.tsx`;
    - `src/features/sources/{LibraryPage,SourceCard,BatchIntakePage,BatchSources,PipelineStartDialog}.tsx`;
    - `src/lib/ui/{ErrorBanner,Pagination,WorkspaceIllustration}.tsx`;
    - `src/app/SidecarGate.tsx`.
  - It asserts that:
    - no file imports `@/lib/ui/{Icon,ConfirmDialog,Modal,Tooltip}`;
    - no `className` string literal contains any of these legacy class tokens, compared as exact whole classes after splitting the string on whitespace (so `text-muted`, `bg-primary-tint` or `rounded-button` never match; only a bare `muted`, `primary`, … does): `button`, `primary`, `secondary`, `small`, `form-input`, `form-label`, `field`, `field-help`, `field-error`, `page-heading`, `eyebrow`, `settings-section`, `empty-state`, `chip`, `tone-pill`, `muted`, `text-link`, `icon-button`, `dialog-actions`, `section-actions`, `check-row`, `meta-grid`, `inline-controls`, `provider-card`, `source-card`, `stage-dot`, `data-table`, `editor-section`, `loading-indicator`, `engine-root`;
    - none of these files appears in `LEGACY_UNTRANSLATED`, importing it from `apps/desktop/eslint.config.js`;
    - `src/app/workspace-settings.css` does not exist.

- [ ] **Step 2: Run the guard to see what remains**

Run: `pnpm --filter desktop exec vitest run tests/ui/app/p3-no-legacy`
Expected: FAIL only on the `workspace-settings.css` existence check. Any other failure names a file that an earlier task missed: fix it in that file before going on.

- [ ] **Step 3: Prove the stylesheet is unused**

Run: `grep -rn "workspace-settings.css" apps/desktop/src`
Expected: one hit, the `@import` in `styles/index.css`.

Run: `grep -rnE "project-card|project-section|provider-card|provider-meta|ai-probe-detail|workflow-form|workflow-limits|mode-option|voice-engine|nav-group|nav-submenu" apps/desktop/src --include=*.tsx`
Expected: no matches. Every selector in the sheet is dead, including the `.sidebar .nav-group*` rules that P1's new shell replaced.

- [ ] **Step 4: Visual check before deleting.** Launch the real app (`pnpm --filter desktop tauri dev`) and drive every P3 screen:
  - Projects: empty, list, the create dialog, the delete confirmation;
  - the project library;
  - batch intake;
  - batch review, with cards in each stage state;
  - the presets list and editor;
  - every Settings section, including P1's General;
  - Diagnostics;
  - the onboarding dialog (clear `frameflow.model-onboarding.v1`);
  - the engine-unavailable state (stop the engine).

  Check each screen in light and dark, and in `vi` and `en`. Verify that:
  - no legacy-styled control remains;
  - no language mixing remains;
  - every icon-only control shows a tooltip;
  - labels sit above their controls with left edges aligned;
  - dialogs, menus and tooltips stack correctly, with toasts on top.

  List the screens checked in the commit body.

- [ ] **Step 5: Delete** `app/workspace-settings.css`, its `@import` line, and the obsolete case(s) in `tests/ui/app/layout-css.test.ts`.

- [ ] **Step 6: Run the guard and the whole gate**

Run: `pnpm --filter desktop exec vitest run tests/ui/app/p3-no-legacy && make check && pnpm --filter desktop build`
Expected: all green, and `vite build` writes `dist` with no missing-import errors.

- [ ] **Step 7: Commit**

```bash
git add -A apps/desktop/src tests/ui
git commit -m "chore(ui): delete workspace-settings.css and guard P3 screens against legacy styling"
```

---

## Assumptions about P1 beyond the contract

1. **`StatusBadge` and data attributes.** `StatusBadge` does not promise `data-tone`. P3 therefore puts `data-tone` on its own wrapper `span`s where tests need a tone (Task 9) and asserts tone nowhere else. If P1 forwards extra props, the wrappers can go in P4.
2. **`renderWithApi`'s locale option.** Verified on `feat/ui-redesign`: `renderWithApi(ui, api, native = createFakeNative(), opts: { locale?: Locale } = {})` (`tests/ui/support/render-with-api.tsx:15`). Every Vietnamese `renderWithApi` call in this plan is `renderWithApi(ui, api, undefined, { locale: "vi" })`.
3. **Tooltip provider.** The new-york-v4 `Tooltip` wraps itself in a `TooltipProvider`, so `IconButton` and `Tooltip` need no test wrapper. If P1 changed that, its test helpers must provide one.
4. **Engine helper name clash.** P1's `jobKindLabel(t, kind)` and `jobStateLabel(t, state)` in `@/i18n/engine` share names with `features/jobs/states.ts`'s one-argument versions. P3 keeps the one-argument exports, because P2 imports them, and implements them over P1's keys. Import whichever fits, but never both under the same name in one file.

## Self-review

- **Spec coverage:**
  - §5 `PageHeader`: Tasks 3–5, 7, 8 and 10.
  - §5 form rules: Tasks 4, 5, 6 and 10.
  - §5 icon actions with tooltips: Tasks 2, 3, 4, 8, 9 and 10.
  - §5 empty, loading and error states: Task 1's primitives, used in every screen task.
  - §2 every string translated: every task (each removes its files from `LEGACY_UNTRANSLATED`). Vietnamese literals converted: Tasks 4, 5 and 9. Locale formatters: Tasks 5, 6, 8 and 9. Engine text mapping: Tasks 1, 2, 6 and 7. Dedicated `vi` tests: one per screen task.
  - §1 tokens, scales, heights and radii: Global Constraints.
  - §6 legacy CSS deleted after the visual check: Task 11.
  - Model onboarding: Task 6. Jobs UI outside the studio: Task 2. P3-owned `lib/ui` and `SidecarGate`: Tasks 1, 3 and 7. General and `/settings` defaulting to providers are kept (Task 5).
- **Type consistency:**
  - `ConfirmDialog` props are used identically in Tasks 2, 3, 4, 6, 7 and 9.
  - `Pagination` `noun` is a translated lowercase list name in Tasks 1, 8 and 10.
  - The label functions keep their pre-P3 names and arities (Task 2), and Tasks 6, 9 and 10 call them that way.
  - `IconName` comes from P1's `icons.ts`.
- **Review Focus:** each of the five lines has a test in its owning task (Tasks 5, 1, 1, 10 and 5).
