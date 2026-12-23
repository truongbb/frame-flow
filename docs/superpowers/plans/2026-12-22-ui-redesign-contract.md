# UI redesign: shared interface contract

The four phase plans implement
`docs/superpowers/specs/2026-12-22-ui-redesign-design.md` and share the names and signatures below.
Phase 1 creates them; phases 2–4 consume them. A plan that needs something not listed here adds it
**in its own phase** and says so; it never renames an item listed here.

Paths are relative to `apps/desktop/src`. The alias `@/` maps to `apps/desktop/src`.

## Phase dependencies

```
P1 Foundation ──► P2 Studio ──┐
              └─► P3 Screens ─┴─► P4 Clean-up
```

P2 and P3 touch disjoint features and can be implemented in parallel after P1 is merged. Shared
files that both may touch are listed under "Ownership" below.

## Styling (P1)

- Entry stylesheet: `styles/index.css`, imported once from `main.tsx` in place of today's four
  global imports. It declares:
  `@layer legacy, theme, base, components, utilities;`
  - legacy files: `@import "../theme.css" layer(legacy);` and the same for `../styles.css`,
    `../app.css`, `../app/ui.css` and every other legacy stylesheet that `main.tsx` or a component
    imports globally today;
  - Tailwind: `@import "tailwindcss/theme.css" layer(theme); @import "tailwindcss/utilities.css" layer(utilities);`
    with **no preflight** until P4;
  - `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));`
  - `@theme` tokens.
- Theme tokens (CSS variables; Tailwind utilities derive from them):
  - surfaces: `--color-bg`, `--color-surface`, `--color-surface-2`, `--color-surface-3`;
  - borders: `--color-border`, `--color-border-strong`;
  - text: `--color-text-strong`, `--color-text`, `--color-text-body`, `--color-muted-strong`,
    `--color-muted`, `--color-faint`;
  - accent: `--color-accent`, `--color-accent-strong`, `--color-accent-solid`,
    `--color-accent-solid-hover`, `--color-accent-tint`, `--color-accent-tint-strong`,
    `--color-accent-border`, `--color-on-accent`;
  - status: `--color-ok|danger|warn|info`, each with `-bg` and `-border` variants;
  - `--color-media`.

  Values are copied from today's `theme.css`, light and dark.
- Type scale: `--text-xs` 11px, `--text-sm` 12px, `--text-base` 13px, `--text-md` 14px,
  `--text-lg` 16px, `--text-xl` 20px, `--text-2xl` 24px, each with a matching `--text-*--line-height`.
- Spacing: `--spacing: 4px` is pinned in `@theme`. Today's `styles.css` sets `:root { font-size: 14px }`,
  so rem-based spacing would drift, and it would jump when P4 removes that rule. Control heights
  and spacing must not depend on the root font size.
- Radii: `--radius-sm` 4px, `--radius-md` 6px, `--radius-lg` 8px, `--radius-xl` 12px.
- Control heights (utility classes): `h-7` = 28px (sm), `h-8` = 32px (md), `h-9` = 36px (lg).
- Toasts: `lib/ui/notifications.tsx` keeps its exported `notify(message: string, tone?)` signature
  (11 importers) but renders through shadcn `sonner`. P1 makes the switch; callers pass
  translated text.
- `lib/utils.ts`: `export function cn(...inputs: ClassValue[]): string` (clsx + tailwind-merge).
- Lint: ESLint forbids arbitrary values in `className` (`text-[…]`, `p-[…]`, etc.) and JSX literal
  text in `src/`, except the allow-list in `eslint.config.js`.

## Components (P1)

shadcn/ui output in `components/ui/`, restyled to direction A, with lower-case file names as
shadcn generates them:

`button`, `input`, `textarea`, `select`, `checkbox`, `switch`, `radio-group`, `slider`, `tabs`,
`tooltip`, `dropdown-menu`, `popover`, `dialog`, `alert-dialog`, `badge`, `progress`, `separator`,
`scroll-area`, `sonner` (toast).

Project primitives live in `components/app/`, one component per file, with the names below:

| Component | Signature (props) | Notes |
|---|---|---|
| `IconButton` | `{ icon: LucideIcon; label: MessageKey \| string; onClick?; disabled?; variant?: "ghost" \| "outline" \| "default"; size?: "sm" \| "md"; pressed?: boolean; shortcut?: string }` | Always renders a `Tooltip` and `aria-label` from `label`. A string label is allowed only for already-translated text. |
| `Field` | `{ label: string; htmlFor?: string; help?: string; error?: string \| string[]; icon?: LucideIcon; children }` | One-column rule: the label sits above the control, and help or error text below. |
| `FieldPair` | `{ children }` | A two-column grid for short related fields. |
| `Section` | `{ icon?: LucideIcon; title: string; actions?: ReactNode; children }` | Panel and form group with a titled header. |
| `Toolbar` | `{ label: string; children }` | `role="toolbar"`. |
| `PageHeader` | `{ title: string; description?: string; actions?: ReactNode; back?: { to: string; label: string } }` | |
| `EmptyState` | `{ icon: LucideIcon; title: string; description?: string; action?: ReactNode }` | |
| `StatusBadge` | `{ tone: "neutral" \| "accent" \| "ok" \| "warn" \| "danger" \| "info"; icon?: LucideIcon; children }` | |
| `ConfirmLeaveDialog` | `{ open: boolean; saving: boolean; onSaveAndLeave(): void; onDiscard(): void; onStay(): void }` | Used by the unsaved-changes guard. |

- Icons: `components/app/icons.ts` exports semantic names mapped to `lucide-react` components, for
  example `Icons.subtitles`, `Icons.voice`, `Icons.export`, `Icons.logs`, `Icons.ai`,
  `Icons.region`, `Icons.textStyle`, `Icons.audio`, `Icons.save`, `Icons.undo`, `Icons.redo`,
  `Icons.back`, `Icons.more`, `Icons.preset`, `Icons.start`, `Icons.retry`, `Icons.cancel`,
  `Icons.folder`.
  - Features import from this map, never directly from `lucide-react`, so each concept has exactly
    one icon.
  - P1 writes the full mapping. P2 and P3 may add entries; they never change existing ones.
- The brand mark stays custom (`components/app/BrandMark.tsx`).

## i18n (P1)

- `i18n/vi.ts`: `export const vi = { … } as const` (the source of truth, nested by feature:
  `common`, `nav`, `settings`, `projects`, `library`, `batch`, `presets`, `diagnostics`, `studio`,
  `errors`, `jobs`, `steps`).
- `i18n/en.ts`: `export const en = { … } satisfies Messages`.
- `i18n/types.ts`: `Messages` (the deep string shape of `vi`), `MessageKey` (dotted path union),
  `Locale = "vi" | "en"`.
- `i18n/index.tsx`:
  - `LocaleProvider` (props `{ initialLocale?: Locale; children }`; reads and writes
    `localStorage["frameflow.locale"]`, default `"vi"`);
  - `useLocale(): { locale: Locale; setLocale(l: Locale): void }`;
  - `useT(): T`, where `T = (key: MessageKey, params?: Record<string, string | number>) => string`;
  - plural: `useT()` returns a function that also has `.plural(key, count, params?)` for keys whose
    value is `{ one: string; other: string }`.
- Non-React translator: `i18n/index.tsx` also exports
  `translate(key: MessageKey, params?: Record<string, string | number>): string`. It reads the
  current locale from the same store `LocaleProvider` writes. Use it for code outside components:
  `lib/native.ts` and `lib/session.ts` dialog titles, toasts from stores.
- `LocaleProvider` keeps `document.documentElement.lang` in sync with the locale. `index.html`
  starts with `lang="vi"`.
- `i18n/format.ts`: `formatBytes(n: number, locale: Locale)`, `formatDurationMs(ms: number | null | undefined, locale: Locale)`,
  `formatUtc(iso: string | null | undefined, locale: Locale)`, `formatDateTime(iso: string, locale: Locale)`.
  The old `lib/format.ts` functions delegate to these during migration; P4 removes them.
- `i18n/engine.ts`: `errorMessage(t: T, code: string | undefined, fallback: string): string`,
  `jobStepLabel(t: T, step: string): string`, `diagnosticText(t: T, code: string, fallback: string): string`.
  Unknown codes return the fallback (the engine's English text).
- Tests:
  - `tests/ui/i18n/parity.test.ts`: identical key sets in `vi` and `en`, and no empty values;
  - `tests/ui/i18n/engine-codes.test.ts`: every `ErrorCode` in `lib/api/schema.d.ts` has a key.

## Router and guard (P1)

- `app/router.tsx`: `export function createAppRouter(opts?: { memory?: { initialEntries: string[] }; onLocationChange?(path: string): void })`.
  It returns a data router: `createHashRouter`, or `createMemoryRouter` when `memory` is given. It
  uses the same route tree as today's `AppRouter`, expressed as route objects.
- `App.tsx` renders `<RouterProvider router={…} />`. `AppRouter` (routes.tsx) is kept as a thin
  wrapper `AppRouter({ router: "memory" | "hash", initialEntries, onLocationChange })` around
  `RouterProvider`, so `renderApp` keeps its API.
- Route `handle` values: `{ focus?: boolean }`. Studio routes set `focus: true`; `AppShell` reads
  `useMatches()` and hides the sidebar when any match has `focus`.
- `app/useUnsavedChangesGuard.tsx`:
  `useUnsavedChangesGuard(opts: { dirty: boolean; save(): Promise<void>; discard(): void }): { dialog: ReactNode }`.
  It wraps `useBlocker`, the Tauri `onCloseRequested` hook (through `NativeBridge` so tests can
  fake it) and `ConfirmLeaveDialog`.
- `src-tauri/capabilities/default.json` gains `core:window:allow-destroy` and
  `core:window:allow-close`.

## Settings → General (P1)

Settings has no "General" section today (`features/settings/SettingsPage.tsx:12-14`). P1 adds
`features/settings/GeneralSection.tsx` with the language and appearance switches, and registers
it as the first section. P3 restyles the other sections and does not move General.

## Paths (P2 adds)

- `paths.source(projectId: string, sourceId: string, panel?: StudioPanel)` →
  `/projects/:p/sources/:s` with `?panel=` when `panel` is given.
- `StudioPanel = "regions" | "text" | "subtitles" | "audio" | "ai" | "logs"`.
- `paths.setup/extraction/editor/logs` stay. The route tree redirects them to `paths.source(…)` with
  the matching panel; `editor?view=approve` maps to `panel=ai`.

## Test helpers (P1)

- `renderApp(opts)` gains `locale?: Locale` (default `"en"`). Its signature stays the same
  otherwise.
- `renderWithApi` (render-with-api.tsx) gains `locale?: Locale` and uses `createMemoryRouter`.
- `tests/ui/support/render-with-locale.tsx`:
  `renderWithLocale(ui: ReactElement, opts?: { locale?: Locale })`.
- `tests/ui/setup.ts` adds polyfills for `ResizeObserver`, `hasPointerCapture`,
  `setPointerCapture`, `releasePointerCapture`, `scrollIntoView` and `matchMedia`.

## Ownership (avoid merge conflicts between P2 and P3)

| File / area | Owner |
|---|---|
| `components/ui/*`, `components/app/*`, `i18n/*` (structure), `styles/index.css`, router, AppShell | P1 |
| `features/studio/**` (new), `features/sources/{SourceLayout,VideoSetupPage,ExtractionSetupPage,SourceLogsPage}`, `features/editor/**`, `features/ai/**` | P2 |
| `features/projects/**`, `features/settings/**`, `features/presets/**`, `features/diagnostics/**`, `features/jobs/**`, `features/sources/{library,batch,intake,SourceCard}*` | P3 |
| Message catalogues | Each phase adds keys only under its own namespaces (`studio.*` for P2; `projects`, `library`, `batch`, `presets`, `settings`, `diagnostics` for P3). `common.*` additions go through P1 or are appended at the end of `common` with a unique prefix. |
| Legacy CSS deletion | The phase that migrates the last importer of a stylesheet deletes it (P2: studio CSS; P3: screen CSS). P4 deletes whatever remains, including `styles.css`, `theme.css` and `features/sources/library-repair.css`, which is imported by `lib/ui/notifications.tsx:3`. |
| `lib/ui/Icon.tsx` removal, preflight on | P4 |

## Amendments after plan review (binding)

- The unsaved-changes guard is **in scope**: the owner asked to add it. `ConfirmLeaveDialog`,
  `useUnsavedChangesGuard` and the Tauri window permissions stay as specified. P1 creates them
  and P2 wires them into the studio. No plan may forbid or drop the guard.
- Codex reviews are active, not paused.
- The default test locale is `en`. The spec's line "query … in the default locale (`vi`)" is
  superseded: tests default to `en`.
- Route tree: P1 flattens the nested project `<Routes>` into route objects in `app/router.tsx`
  (`projectChildRoutes()`, re-exported from `routes.tsx`), so `useMatches()` sees `handle.focus`.
  P2 adds the studio route and the redirects **there**, as route objects. P1 already sets
  `handle: { focus: true }` on `sources/:sourceId`.
- P1 moves the CSS `import` lines out of 15 P2/P3-owned files into `styles/index.css`, inside the
  legacy layer. P2/P3 delete a stylesheet by removing its `@import` there once nothing uses its
  classes.
- Ownership of files the table missed:
  - `lib/ui/FramePicker.tsx`, `lib/ui/JobProgress.tsx`, `lib/ui/RegionEditor.tsx` → P2;
  - `app/SidecarGate.tsx`, `lib/ui/ErrorBanner.tsx`, `lib/ui/Pagination.tsx`,
    `lib/ui/WorkspaceIllustration.tsx` → P3;
  - `lib/ui/Modal.tsx` → replaced by `dialog`, removed in P4.
- Each phase removes the files it translates from P1's `LEGACY_UNTRANSLATED` lint allow-list.
- One overlay z-index layer (`z-100`; they stack in the order they open) with toasts on top
  (`z-110`). This supersedes the spec's tooltip < menu < dialog ordering.
- Combobox is not built (it would need `cmdk`). Use `select`, or `popover` plus a list, where one
  is needed.
- Stock shadcn colour classes (`bg-accent`, `bg-primary`…) are banned in `components/ui`; shadcn's
  "accent" maps to `accent-tint`.
- Shell breadcrumb in focus mode (P1, needed by P2):
  - P1 keeps the shell top bar in focus mode and keeps the `NavigationSlot` / `BreadcrumbSlot`
    portals and the `group-has-[.breadcrumb-parent]` variant. The studio portals its back link
    and crumbs into them, as `SourceLayout.tsx:43-49` does today.
  - The shell's `area` crumb renders nothing on the studio index route.
- Cross-owned tests: P2's redirects change one location expectation, `batch-review.test.tsx:98`
  (it renders through `renderApp`). P2 edits only that expectation. When P2 and P3 run in parallel,
  P3 rebases onto P2's change to that line. `tests/ui/features/sources/library.test.tsx:71,104` are
  not affected: they use `renderWithApi`, whose router is a single catch-all route, so no redirect
  runs there. P2 does not change them.
- `PipelineStartDialog.tsx` is used unchanged by P2 and restyled by P3. P3 owns it.
- Toast and dialog strings: the JSX-literal lint rule does not see `notify("…")`, `confirm("…")` or
  `throw new Error("…")` messages shown to the user. Each phase translates these in the files it
  owns (P1: shell, router, `notifications.tsx`, `native.ts`, `session.ts`; P2: studio, editor and
  setup files; P3: every other screen), using `t(...)` in components and `translate(...)` outside
  React. P4's `call` lint rule is the backstop that fails on any one left.
