# FrameFlow UI redesign — design

Date: 2026-12-22 · Status: draft for approval · Base: `main` at `5916562`

## Intent

The owner finds the desktop UI inconsistent and inefficient. Specifically:

- Sizes, colours, font sizes and spacing differ between screens. The CSS uses 16 different
  `font-size` values (8–29 px), has 25 inline `style={{…}}` blocks and about 20 hard-coded
  colours outside `theme.css`.
- Vietnamese and English are mixed. About 100 Vietnamese lines sit in 16 files of an otherwise
  English UI, and there is no i18n layer.
- Inputs are indented and aligned unevenly, and forms are laid out ineffectively.
- Too much text and too few meaningful icons. The current icon set is hand-drawn, about 35 icons
  (`lib/ui/Icon.tsx`).
- A video's work areas are badly organised. They are five text tabs: Setup · Subtitle extraction ·
  Editor · Duyệt (AI review) · Logs. Setup and Editor both show the video and both edit the
  subtitle box, text style and audio, so they duplicate each other.

The goal is one coherent design system, one bilingual i18n layer, and a single-screen "studio"
for working on a video.

## Decisions made with the owner

| Topic | Decision |
|---|---|
| Language | Vietnamese and English, switchable in Settings. Vietnamese is the default (Claude's call; the owner accepted it). |
| Visual direction | **A**: keep the current identity (light lavender surfaces, purple accent `#6e5da3`, dark mode kept) and systematise it. |
| Video workspace | **Studio**: one screen where the video and timeline are always visible. A left icon rail picks the tool; the right panel changes to match it. |
| Navigation in studio | **Focus mode**: opening a video hides the app sidebar. Back chevron and breadcrumb return to the project. Only one rail is ever visible. |
| Technology | **Tailwind CSS + shadcn/ui (Radix primitives)** + `lucide-react`. Chosen for consistency enforced by construction and accessible interaction primitives. Measured impact on bundle and runtime is negligible: the UI is about 2% of the 386 MB app. |
| JASSUB | Remove the unused duplicate WebAssembly copy (about 4 MB). |

## Goals

- One design system used everywhere. It defines:
  - type scale;
  - spacing scale (4 px grid);
  - radii and elevation;
  - semantic colours from the existing tokens (light and dark);
  - control heights tuned for a desktop tool.
- No hard-coded user-visible strings. Every string goes through `t()`, with complete `vi` and `en`
  catalogues checked by TypeScript and by a test.
- Icon-first actions. An icon-only control always has a translated tooltip and `aria-label`.
  Text stays where an icon alone would be ambiguous: primary actions, destructive confirmations
  and form labels.
- Forms follow one layout rule:
  - the label sits above the control, in a single column;
  - related short fields are paired in a 2-column grid;
  - groups are titled sections with an icon;
  - the left edges of every control in a panel line up.
- The studio replaces Setup, Subtitle extraction, Editor, Duyệt and Logs without losing any
  capability.
- Every other screen (projects, library, batch, presets, settings, diagnostics) is restyled onto
  the system. Their information architecture stays the same.
- Remove `public/jassub/`.

## Non-goals

- No engine/API changes. Exception: an existing endpoint whose shape blocks the studio, which
  must be called out in the plan.
- No new product features.
- No change to the AI workflow logic.
- No new themes beyond light and dark.
- No mobile layouts. Minimum window size stays as today.
- No version bump.

## Anti-goals

- shadcn's stock look shipping unthemed. Every component takes direction-A tokens.
- Any capability of today's five tabs lost or hidden behind more clicks than now. That covers
  every field, action, warning, conflict dialog and job-progress indicator.
- Mixed languages surviving in any screen.
- Icon-only controls without tooltips.
- A long-lived half-migrated state where old CSS and Tailwind fight. Old CSS files are deleted as
  each screen moves.

## Constraints from the code

- React 19.2, react-router 7, zustand 5, Vite, Tauri 2. Tests use vitest with Testing Library
  (`tests/ui`, about 45 files).
- Theme tokens are in `apps/desktop/src/theme.css`, with light and dark plus
  `prefers-color-scheme`. Theme choice is stored by `@/lib/theme`.
- The app shell (`app/AppShell.tsx`) has a collapsible 220 px sidebar. Its state is in
  `localStorage` (`frameflow.sidebar`).
- The video workspace routes are `projects/:projectId/sources/:sourceId/{setup,extraction,editor,logs}`,
  with `?view=approve` for the AI review (`features/sources/SourceLayout.tsx`).
- The editor relies on `VideoCanvas`, `SubtitleTimeline`, `SubtitleInspector`,
  `OverlayInspector`, `AudioInspector`, `AIRunPanel` and the editor store. Video setup lives in
  `VideoSetupPage.tsx` (652 lines). These are reused, not rewritten, wherever their logic is sound.
- Release CI builds the frontend with `pnpm --filter desktop build` (`tsc --noEmit && vite build`).

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| 1 | Own CSS design system on top of `theme.css` + own components + `lucide-react` + typed i18n | Least churn, keeps existing CSS and tests. Consistency relies on discipline and lint; accessible menus, tooltips and popovers have to be hand-built. |
| **2 (chosen)** | **Tailwind CSS + shadcn/ui (Radix) themed with direction-A tokens + `lucide-react` + typed i18n** | Consistency enforced by the utility scale. Radix gives keyboard, focus and collision handling. Costs a style rewrite, but most screens are being reworked anyway, and many UI tests change. |
| 3 | Own CSS + Radix primitives only | Middle ground: better interaction quality than 1, weaker consistency enforcement than 2. |

The owner picked **2** after seeing measured size and performance numbers: CSS 91 KB / 17 KB gzip,
JS 522 KB / 163 KB gzip, app 386 MB. With those numbers the choice rests only on UI/UX quality.

## Design

### 1. Design system

- **Tailwind v4** via `@tailwindcss/vite`, configured CSS-first (`@theme`). Theme variables map
  1:1 onto the existing semantic tokens:
  - `--color-surface`, `--color-surface-2`, `--color-border`, `--color-text`, `--color-muted`;
  - `--color-accent` and its tint, border and solid variants;
  - `ok`, `danger`, `warn` and `info`, each with background and border variants;
  - `--color-media`.

  Dark mode keeps today's values under the existing selector and `prefers-color-scheme`.
- **Type scale (6 steps).** One line-height per step.

  | Token | Size | Use |
  |---|---|---|
  | `xs` | 11 px | meta, captions |
  | `sm` | 12 px | dense UI, tables |
  | `base` | 13 px | default UI text and controls |
  | `md` | 14 px | body copy, dialog text |
  | `lg` | 16 px | section and panel titles |
  | `xl` | 20 px | page titles |
  | `2xl` | 24 px | empty-state headings only |

  - Arbitrary values (`text-[13.5px]`, `p-[7px]`) are banned by lint.
- **Coexistence with legacy CSS until phase 4:**
  - No Tailwind preflight. Import only the theme and utilities layers.
  - Legacy stylesheets are imported inside a cascade layer
    (`@import "./app.css" layer(legacy)`), declared first:
    `@layer legacy, theme, base, components, utilities`. Utilities therefore win over legacy rules,
    which are otherwise unlayered and would beat any layered style.
  - Migrated screens use only components and utilities, never legacy class names.
  - Each stylesheet is deleted only after a visual check of every screen that used it.
  - Preflight is enabled in phase 4, once legacy CSS is gone.
- **Dark mode:** `lib/theme.ts` always writes the resolved theme to `html[data-theme]`. "System"
  resolves from `prefers-color-scheme` and listens for changes; today it removes the attribute.
  Tailwind uses `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));`.
  Light, dark and system are tested in the built app.
- **Radix in the webview and tests:**
  - Portals go to `document.body`, with one z-index scale: toast > dialog > popover/menu > tooltip
    > app.
  - Today's hand-rolled `Modal` focus trap is replaced by Radix `Dialog`.
  - `tests/ui/setup.ts` adds polyfills for `ResizeObserver`, `hasPointerCapture`,
    `setPointerCapture`, `releasePointerCapture` and `scrollIntoView`.
  - Each phase ends with a smoke pass in the real app: WKWebView on macOS, and WebView2 via the CI
    Windows build.
- **Spacing:** 4 px grid; Tailwind's default spacing scale.
- **Radii:**
  - `sm` 4 px: chips, swatches;
  - `md` 6 px: controls;
  - `lg` 8 px: cards, panels;
  - `xl` 12 px: dialogs.
- **Control heights:** `sm` 28 px for dense panel controls, `md` 32 px default, `lg` 36 px for
  primary page actions.
- **Font:** the system UI stack, as today, with tabular numerals for timecodes.
- **Components:** shadcn/ui generated into `src/components/ui/` and restyled to direction A:
  - Button and IconButton (icon-only, always with a Tooltip);
  - Input, Textarea, Select, Combobox;
  - Checkbox, Switch, RadioGroup, Slider;
  - Tabs, Tooltip, DropdownMenu, Popover, Dialog, AlertDialog;
  - Badge (status chips), Progress, Separator, ScrollArea, Toast.

  Project primitives sit on top: `Field` (label, control, help/error, one-column rule),
  `FieldPair`, `Section` (icon and title), `Toolbar`, `PageHeader`, `EmptyState`.
- **Icons:** `lucide-react`, imported per icon. `lib/ui/Icon.tsx` is removed once every use has
  moved; the custom FrameFlow brand mark stays. One icon per concept, fixed in a mapping table in
  the plan (for example subtitles = `captions`, voice = `mic`, render/export = `clapperboard` or
  `download`, logs = `scroll-text`, AI = `sparkles`, mask/region = `square-dashed`).

### 2. Internationalisation

- `src/i18n/` holds three files:
  - `vi.ts`, the source of truth, nested by feature;
  - `en.ts`, typed so that it must have exactly the same keys
    (`satisfies Messages`, where `Messages` derives from `vi`);
  - `index.ts`, which exposes `t(key, params?)` and `useT()`.
- Interpolation uses `{name}`. Plurals go through `Intl.PluralRules`. Dates, numbers, file sizes
  and durations use `Intl` with the active locale. `formatBytes` and similar helpers take the
  locale.
- **Language switch** in Settings → General. The choice is stored in `localStorage`
  (`frameflow.locale`), like the theme. The default is `vi`. Switching re-renders without a
  restart.
- **Engine messages** (API errors, job steps, diagnostics) arrive in English from the engine.
  The UI maps known error `code`s and job `step` values to translated strings. Unknown text is
  shown as received inside a neutral "details" affordance; it is never silently dropped.
- **Formatters:** `formatBytes`, `formatDurationMs` and `formatUtc` take the active locale
  (`formatUtc` hard-codes `"en"` today, format.ts:1-22). Logs stop using ambient
  `toLocaleString()` (SourceLogsPage.tsx:11-15). Plural messages are
  `{ one: "...", other: "..." }` objects resolved with `Intl.PluralRules`.
- **Engine strings:** the plan lists every known error `code` (`errors.py` `ErrorCode`), job `step`
  value and diagnostic code with a message key. A test fails if a code in the generated API types
  has no key.
- **Tests:** a `renderWithLocale` helper sets the locale. The default test locale is `en`, so most
  existing English assertions keep working. Vietnamese is covered by dedicated tests and by the
  key-parity test.
- **Guards:**
  - an ESLint rule bans JSX literal strings in `src/` except allow-listed symbols;
  - a unit test asserts `vi` and `en` have identical key sets and no empty values;
  - CI fails on either.

### 3. App shell

- Restyled on the system, with sidebar items rendered through `t()`.
- **Focus mode:** on studio routes the shell renders no sidebar at all and the studio's top bar
  owns the left edge. The sidebar's collapsed/expanded preference is untouched and returns on
  leaving.
- The language switch and theme switch both live in Settings. The theme switch can stay in the
  sidebar footer too.

### 4. Video studio

One route, `projects/:projectId/sources/:sourceId` (index). The old sub-routes `setup`,
`extraction`, `editor`, `logs` and `editor?view=approve` redirect to the studio with the matching
panel selected (`?panel=…`), so existing links and history keep working.

```
┌────────────────────────────────────────────────────────────────────────────┐
│ ‹  Project / Batch / video_0123   ● Unsaved   ↶ ↷ 💾   ⋯   [ Primary action ] │
├────┬──────────────────────────────────────────────────┬────────────────────┤
│ ▭  │                                                  │  Panel title       │
│ T  │                VIDEO STAGE                       │  ───────────────   │
│ ☰  │      (draw regions here; source ↔ edited)        │  fields…           │
│ 🎙  │                                                  │                    │
│ ✦  ├──────────────────────────────────────────────────┤                    │
│    │  timeline: subtitle segments, playhead            │                    │
│ ≡  │                                                  │                    │
└────┴──────────────────────────────────────────────────┴────────────────────┘
```

**Rail panels** (icon, translated tooltip, keyboard shortcut 1–6):

| Panel | Content (moved from) |
|---|---|
| Regions & masks | Subtitle box, logo mask, watermark, frame picker, crop/flip/aspect (Setup + Editor overlays) |
| Text style | Font, size, colours, outline, background, position (Setup + SubtitleInspector style parts) |
| Subtitles | Extraction mode and run (Subtitle extraction), segment list and segment inspector, follow-playhead (Editor) |
| Audio & voice | Mix, separation, voice engine, reference voice, generate voice (Setup + AudioInspector + Editor) |
| AI | Workflow mode, AI run panel, approval / Duyệt (AI review) |
| Logs | Job logs (Logs), pinned to the bottom of the rail |

**Capabilities that must survive** (each becomes an acceptance test in the plan):

- *Regions & masks:* subtitle box, logo masks, text and image watermark, frame picker, crop, flip,
  output aspect ratio, show source ↔ edited frame.
- *Text style:* font, size, colours, outline, background, position, preview sample line.
- *Subtitles:*
  - extraction config with CAS (`saveExtractionConfig`, `expected_revision`);
  - the four extraction modes;
  - model-install gating;
  - the OCR region;
  - starting extraction;
  - the pending-extraction accept/keep choice;
  - the segment list and timeline;
  - per-segment source and translation editing;
  - timing edits, set-to-playhead, split, merge, delete, approve, retranslate, regenerate voice;
  - follow-playhead (SubtitleInspector.tsx:91-301).
- *Audio & voice:*
  - mix modes, independent volumes, separation;
  - voice engine per video;
  - reference voice upload and transcript import, remove reference;
  - voice settings, glossary, max speed, gap borrowing, auto-shortening (AudioInspector.tsx:44-205);
  - generate voice, rebuild voice track.
- *AI:*
  - workflow mode picker and note (WorkflowModePicker);
  - AI-chosen settings;
  - the AI run panel (resume, draft-blocked reasons, save-draft shortcut).
- *AI approval state* (today's `?view=approve`, ApprovalPage.tsx:100-141), a first-class state of
  the AI panel:
  - rendered preview, AI summary and issues, with polling while jobs run;
  - preview availability;
  - **Render final**, with its job state;
  - **Ask AI to keep fixing**, with a note.
- *Logs:* the job/step log with timestamps.
- *Top bar / ⋯:*
  - apply and save preset;
  - start new pipeline;
  - retry;
  - open output folder;
  - render preview;
  - export full video.

**Stage before a preview exists:** today Setup and Extraction draw regions with
`FramePicker`/`RegionEditor` on the source or proxy video, and the editor needs
`derivedResources.preview` (EditorPage.tsx:200). The studio stage keeps that rule:

- until a preview manifest exists, it uses `FramePicker` + `RegionEditor` on the source/proxy;
- once a preview exists, it uses `VideoCanvas`;
- the source ↔ edited toggle appears only with a preview.

No engine change.

**Save model:** setup, extraction config and the editor draft stay three persistence paths. Setup
and editor share `expected_editor_revision` (engine `routes/setup.py:64`), and **both send the whole
`render_spec`** (video-setup-model.ts:136, editor/model.ts:574). So:

- **One owner per `render_spec`.** The studio keeps a single working `render_spec`:
  - before a preview exists, the setup draft owns it;
  - once a preview exists, the editor draft owns it.

  Panels edit layout, style and audio fields only through the owner. The setup payload is always
  built with the owner's current `render_spec`, never a stale copy.
- **Save order and rebase.** Save writes only the dirty parts, in this order:
  1. setup, carrying the owner's spec;
  2. the reference voice upload;
  3. the extraction config;
  4. the editor draft.

  After each committed write, the other drafts are rebased onto the response: new
  `editor_revision`, committed `render_spec`, reference settings. Pending unsaved edits are
  re-applied on top. This uses the editor store's existing server-ahead / reload-keeping-draft path,
  not a blind revision bump. The first failure stops the sequence and names the failed part.
- **Undo/redo** covers the editor draft, as today (history.ts). After a rebase the history is
  re-based too, never replayed against an older revision. Setup-only fields (workflow mode, voice
  engine, reference voice) are not in undo (Claude's call).
- **Conflicts:** the existing conflict, layout-conflict, server-ahead and unsupported-stash states
  keep their logic and share one banner component.
- **Test:** change a subtitle box and a subtitle line, then Save. Both are persisted, there is no
  conflict, and the box is not overwritten. The same test covers a reference voice change with a
  segment edit.

**Unsaved changes guard (new, requested by the owner):**

- **In-app navigation** away from the studio asks before leaving while any studio draft is dirty.
  Triggers include the back chevron, the breadcrumb, a sidebar link or a route change. The dialog
  is an `AlertDialog` with three buttons:
  - **Save and leave**: runs the save sequence, then navigates;
  - **Discard**: drops the drafts, clears the editor stash for this source, then navigates;
  - **Stay**.
- Switching panels inside the studio never asks, because drafts are kept.
- **How:** react-router 7 `useBlocker` needs a data router. The app moves from
  `<HashRouter>`/`<MemoryRouter>` to `createHashRouter` + `<RouterProvider>`. Tests move to
  `createMemoryRouter`, through the shared `renderApp` helper and any direct `MemoryRouter`
  users. The route tree itself stays the same.
- **Closing the window** with a dirty draft: Tauri `onCloseRequested` prevents the close and shows
  the same dialog. Save-and-close or discard-and-close then close the window.
  This needs `core:window:allow-destroy` added to `src-tauri/capabilities/default.json`: the
  listener calls `destroy()` when the close is allowed. Add `core:window:allow-close` too if the
  dialog calls `close()`. Today the capability grants neither, so even a clean close would fail
  once the listener is installed. Verification covers completed closes (clean, save, discard) in
  the real app, not only the prevented case.
- The existing editor stash stays as the crash safety net.
- **Tests:**
  - navigating away while dirty shows the dialog, and all three choices behave as described;
  - a clean draft navigates without asking;
  - switching panels never asks;
  - close-requested prevents the close while dirty (Tauri API mocked).

**AI panel availability:** the AI panel is always on the rail, so shortcuts 1–6 stay stable. In
manual mode it shows the workflow-mode picker and an explanation. The approval state appears
only when the AI is awaiting approval.

**Stage:** the existing `VideoCanvas` and region editors, with a source ↔ edited toggle and frame
scrubbing. The video stays mounted across panel changes.

**Timeline:** the existing `SubtitleTimeline`, restyled, docked under the stage. It appears once
subtitles exist; before extraction it shows an empty-state hint.

**Top bar:**
- back chevron and breadcrumb (project, then batch if any, then video name);
- save state badge, undo, redo, save;
- `⋯` menu: apply or save preset, open output folder, show/hide timeline;
- one **primary action** chosen by a pure function `primaryAction(input) -> Action`. Its input is
  `setup_status`, `workflow_status`, `effective_workflow_mode`, `review.reasons`, the current job
  (kind and state), `pending_extraction`, and the dirty/conflict flags of the studio drafts.

  Rules are evaluated in order; the first match wins:

  | # | Condition | Primary action | Notes |
  |---|---|---|---|
  | 1 | draft dirty or in conflict | **Save** (or resolve the conflict) | Start, voice and render stay disabled until saved, as today (VideoSetupPage.tsx:290, ExtractionSetupPage.tsx:97). |
  | 2 | `downloading` | none; download progress shown | |
  | 3 | a pipeline, voice or render job is queued or running | **Cancel** (where cancellable today), with job progress | |
  | 4 | `pending_extraction` present | **Review new subtitles**: opens the Subtitles panel, with "Use new subtitles" / "Keep current subtitles" (ExtractionSetupPage.tsx:157-200) | |
  | 5 | `failed` | **Retry** (today's JobActions retry; "Start new pipeline" stays in ⋯) | |
  | 6 | AI mode and awaiting approval | **Review AI result**: opens the AI panel in its approval state | |
  | 7 | `ready_to_start`, or `needs_setup` when `canStartFrom(status, withoutSetup)` allows it (ai_auto) | **Start processing**: opens today's `PipelineStartDialog` (choose how far to run) | Restarting from `review`/`done` (which `canStartFrom` also allows, video-setup-model.ts:142) is **Start new pipeline** in ⋯, not the primary action. |
  | 8 | `review`, translations present, voice missing | **Generate voice** (today's editor action) | |
  | 9 | `review`, voice ready | **Export full video** (today's `exportFullVideo`, ApproximationNotice.tsx:99); **Render preview** stays next to the stage | |
  | 10 | `done` | **Open output folder** | |

  Each action reuses an existing call; no new engine endpoint. The function gets a unit test per
  row, plus precedence tests that use the real `canStartFrom`: `review` + voice missing gives
  Generate voice, `review` + voice ready gives Export, `done` gives Open output. Every action also stays reachable in its panel.

**Conflicts and warnings:** the editor's existing source-changed, layout-changed, unsupported
stash and job-lock states keep their behaviour. They are re-skinned as a banner above the stage
plus `AlertDialog`s with translated copy.

**State:** one studio store composes the existing editor store, the setup model and the
extraction config (see the save model above). The URL keeps `?panel=`.

### 5. Other screens

Projects, library, batch intake and review, presets (list and editor), settings and diagnostics
are rebuilt on the components and i18n. Their layout stays the same, but they adopt:

- `PageHeader`;
- the form rules;
- icon actions with tooltips;
- consistent empty, loading and error states.

### 6. Build hygiene

- Remove the JASSUB copy step:
  - `scripts/copy-jassub.mjs`;
  - the `predev`/`prebuild` hooks that run it (package.json:7-8);
  - the `public/jassub` `.gitignore` entry.

  The directory is untracked and was regenerated on every build. `SubtitleLayer.tsx` already
  bundles the worker and wasm via `?url`, and no code references `/jassub/`. A test asserts the
  built `dist` contains each JASSUB wasm exactly once, and the editor preview is checked in the
  real app.
- Delete each legacy CSS file once nothing imports it: `ui.css`, `app.css`, `compact-shell.css`,
  `workspace-settings.css`, `video-setup.css`, `editor-inspectors.css`, `ai-run.css`,
  `workspace-repair.css`, `extraction-logs.css`, `library-repair.css`, `styles.css`. `theme.css`
  folds into the Tailwind theme file.

## Phasing (each phase shippable, app always works)

1. **Foundation:**
   - Tailwind and shadcn set up and themed;
   - the type, spacing and radius scales;
   - the components listed above;
   - `lucide-react`;
   - the i18n module, guards and language switch;
   - the app shell restyled, with focus mode;
   - JASSUB clean-up.

   Existing screens keep working on old CSS until migrated.
2. **Studio:** the new studio route, panels and top bar, redirects from the old routes, and the
   old Setup, Extraction, Editor, Approval and Logs pages removed.
3. **Other screens:** migrate the remaining screens and delete their old CSS.
4. **Clean-up:** remove `Icon.tsx` and leftover CSS, a final i18n sweep, a visual pass in light and
   dark, and the `impeccable` audit.

## Testing

- The existing UI tests are updated rather than deleted. They query by role and translated name.
  The default test locale is `en`; a test helper renders with a chosen locale.
- New tests:
  - i18n key parity;
  - no literal strings (lint);
  - studio panel switching keeps the draft;
  - old routes redirect to the right panel;
  - the primary action matches each source state in the table;
  - focus mode hides the sidebar;
  - the language switch re-renders and persists;
  - the JASSUB single-copy build check.
- `make check` stays green after every phase. Release CI builds both platforms.
- Visual checks: drive the installed app in light and dark, in `vi` and `en`, on the studio and
  every screen, using the `impeccable` audit and critique. The owner does a final look at the end
  of each phase.

## Left to the builder

- Exact Tailwind and shadcn versions: pinned, at least two weeks old, React 19 compatible.
- The icon mapping table.
- Message key structure.
- Keyboard shortcuts beyond 1–6.
- Whether the frame picker sits in the Regions panel or on the stage toolbar.

## Calls made by Claude (not explicitly decided by the owner)

- Vietnamese is the default locale; locale is stored in `localStorage`.
- Type scale is 11/12/13/14/16/20/24 px; control heights are 28/32/36 px.
- Old sub-routes redirect to `?panel=`.
- The primary-action rules above.
- The save order. Setup fields are not in undo.
- The unsaved-changes guard uses a data-router migration and Tauri `onCloseRequested`; the
  dialog offers Save and leave / Discard / Stay.
- The AI panel is always on the rail.
- The pre-preview stage uses `FramePicker`/`RegionEditor`.
- The default test locale is `en`.
- Legacy CSS sits in a cascade layer; no preflight until phase 4.
- The panel grouping in the rail table.
- Engine English text maps via `code`/`step`; unknown text is shown as-is.
- Legacy CSS is deleted per screen; the phase order is as listed.
