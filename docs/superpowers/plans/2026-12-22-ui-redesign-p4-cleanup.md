# UI redesign — Phase 4: clean-up and final polish — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove every legacy UI layer the redesign left behind (`lib/ui` components, legacy stylesheets, the `@layer legacy` cascade, `lib/format.ts` shims, the last hard-coded strings and inline visual styles), turn Tailwind preflight on, prove the result on the installed app with the `impeccable` audit and critique in light/dark × vi/en, and ship it through `make check`, a release CI run and updated docs.

**Architecture:** Phase 4 runs after phases 1–3 are merged on `feat/ui-redesign`. It adds no features. It adds permanent guard tests under `tests/ui/hygiene/` (pure source scanners plus repo-wide assertions) so that the clean state cannot regress. Each removal is a verification-plus-fix step: an exact command shows what P1–P3 left behind, then the step fixes only that.

**Tech Stack:** React 19.2, Vite 7, Tauri 2, Tailwind CSS v4 (CSS-first, `@tailwindcss/vite`), shadcn/ui (Radix), `lucide-react`, vitest 4 + Testing Library (jsdom), ESLint 9, pnpm 11.25.0 via corepack, Node 24.

**Spec:** `docs/superpowers/specs/2026-12-22-ui-redesign-design.md` (Phasing step 4, "Build hygiene", "Testing"). **Contract:** `docs/superpowers/plans/2026-12-22-ui-redesign-contract.md`. Paths below are relative to the repo root unless they start with `src/`, which means `apps/desktop/src/`. The alias `@/` maps to `apps/desktop/src`.

## Global Constraints

- One design system: Tailwind v4 configured CSS-first (`@theme`); shadcn/ui in `src/components/ui/`; project primitives in `src/components/app/`.
- Type scale: `xs` 11 px, `sm` 12 px, `base` 13 px, `md` 14 px, `lg` 16 px, `xl` 20 px, `2xl` 24 px; one line-height per step.
- Spacing: 4 px grid. Radii: `sm` 4 px, `md` 6 px, `lg` 8 px, `xl` 12 px. Control heights: `h-7` = 28 px, `h-8` = 32 px, `h-9` = 36 px.
- "Arbitrary values (`text-[13.5px]`, `p-[7px]`) are banned by lint."
- Dark mode: `lib/theme.ts` writes the resolved theme to `html[data-theme]`; Tailwind uses `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));`. Theme choice key `frameflow.theme`.
- Icons: features import from `src/components/app/icons.ts` (`Icons.*`), never from `lucide-react` directly; `src/components/ui/*` may import `lucide-react`. The brand mark stays custom (`src/components/app/BrandMark.tsx`). "An icon-only control always has a translated tooltip and `aria-label`."
- "No hard-coded user-visible strings. Every string goes through `t()`, with complete `vi` and `en` catalogues." `vi` is the source of truth and the default locale; stored in `localStorage["frameflow.locale"]`. Default **test** locale is `en`.
- Engine text: known codes/steps map to keys; "Unknown text is shown as received inside a neutral 'details' affordance; it is never silently dropped."
- Non-goals: no engine/API changes, no new product features, no new themes beyond light and dark, no mobile layouts, "Minimum window size stays as today" (Tauri `minWidth` 1120, `minHeight` 720), no version bump.
- The unsaved-changes guard (P1 `useUnsavedChangesGuard` + `ConfirmLeaveDialog`, wired by P2) is in scope and must survive clean-up: P4 removes no part of it, and the final visual pass checks its dialog in vi/en × light/dark.
- P4 adds **no new dependencies**. Every new message key goes into both `src/i18n/vi.ts` and `src/i18n/en.ts`, under the namespace of the feature that shows it.
- `make check` stays green at the end of every task. Commit once per task. Do not push or open a PR without the owner's go-ahead (Task 9).

## Review Focus

1. **Raw controls after preflight**: a `<button>`, `<input>`, `<select>` or `<textarea>` with no classes renders as bare text once preflight resets it; a user expects every control to look like a control. Pinned by `findUnstyledControls` (Task 1) and the repo assertion in Task 4.
2. **Dark mode after `theme.css` is deleted**: native selects, colour inputs, scrollbars, caret and the no-flash theme switch depend on `color-scheme`, `scrollbar-color`, `caret-color` and `.theme-switching` that live only in `theme.css` today (theme.css:7, 145-169). Pinned by the stylesheet assertions in Task 4.
3. **Legacy CSS variable names in TSX**: `var(--accent)`, `var(--accent-solid)`, `var(--media-bg)` in inline styles (OverlayLayer.tsx:113,131; VideoCanvas.tsx:277) silently resolve to nothing once the legacy tokens go. Pinned by the "every `var(--…)` resolves" test in Task 4.
4. **`<html lang>` stuck on `en`** (index.html:2) while the UI speaks Vietnamese: screen readers pronounce Vietnamese with English rules. Pinned by `tests/ui/i18n/html-lang.test.tsx` in Task 6.
5. **Empty and invalid values in formatters after the shim goes**: today `formatUtc(null)` gives "—", an invalid ISO string is returned unchanged, `formatDurationMs(null)` gives "—" and `formatBytes(512)` gives "512 B" (lib/format.ts:1-22). Callers expect the same after switching to `i18n/format.ts`. Pinned by `tests/ui/i18n/format.test.ts` in Task 2.

---

## Before you start (gate, no commit)

Run from the repo root:

```bash
git rev-parse --abbrev-ref HEAD                    # Expected: feat/ui-redesign
git log --oneline main..HEAD | wc -l               # Expected: > 1 (P1–P3 commits present)
test -f apps/desktop/src/styles/index.css && test -d apps/desktop/src/components/ui \
  && test -f apps/desktop/src/i18n/vi.ts && test -f apps/desktop/src/i18n/format.ts \
  && test -f apps/desktop/src/components/app/icons.ts && echo P1-READY   # Expected: P1-READY
test -d apps/desktop/src/features/studio && echo P2-READY                 # Expected: P2-READY
make check                                         # Expected: exit 0
```

If any line fails, stop: P4 does not start on an unfinished P1–P3.

### Inventory at plan time (`1a49243`), for orientation only

The real state after P3 decides; each task re-checks it.

| `src/lib/ui/` file | Importers today | P4 fate |
|---|---|---|
| `Icon.tsx` | 18 files (AppShell, settings, projects, sources, jobs, presets, editor, Pagination, notifications) | Superseded by `Icons` map → **delete** |
| `Modal.tsx` | DeleteWorkspaceButton, CreateProjectDialog, PipelineStartDialog, RetryDialog, ConfirmDialog | Superseded by `components/ui/dialog` → **delete** |
| `ConfirmDialog.tsx` | 8 files | Superseded by `components/ui/alert-dialog` → **delete** |
| `Tooltip.tsx` | SourceCard | Superseded by `components/ui/tooltip` / `IconButton` → **delete** |
| `FieldErrors.tsx` | ExtractionSetupPage, PresetEditor | Component superseded by `Field error`; helper `fieldMessages` may survive → **delete component** |
| `FramePicker.tsx`, `RegionEditor.tsx` | studio stage, presets | Logic the studio reuses (spec §4) → **keep** |
| `JobProgress.tsx`, `Pagination.tsx`, `ErrorBanner.tsx`, `notifications.tsx`, `WorkspaceIllustration.tsx`, `navigation-slot.ts` | various | Not superseded by a contract item → **keep if still imported, delete if orphaned** |

| Stylesheet | Imported by today |
|---|---|
| `src/theme.css`, `src/styles.css`, `src/app.css`, `src/app/ui.css` | `main.tsx` |
| `src/app/compact-shell.css`, `src/app/workspace-settings.css` | AppShell, settings sections, ProjectsPage |
| `src/features/sources/library-repair.css` | SourceCard, LibraryPage, `lib/ui/notifications.tsx` |
| `src/features/ai/ai-run.css`, `src/features/sources/{video-setup,workspace-repair,extraction-logs}.css`, `src/features/editor/editor-inspectors.css` | studio-era pages (P2 deletes them with the pages) |

`lib/format.ts` importers today: ModelsSection, ModelOnboarding, ToolsSection, SourceCredentialsSection, AIRunChanges, ExtractionSetupPage, SourceCard, LibraryPage, `tests/ui/lib/format.test.ts`.

`style={{` today: 25 sites in ExtractionSetupPage, VideoSetupPage (2), BatchReviewPage (2), PresetEditor (2), OverlayInspector, SubtitleLayer, OverlayLayer (6), VideoCanvas (3), SubtitleTimeline (4), RegionEditor (3); plus `el.style.cssText` in SubtitleLayer.tsx:89.

---

## File Structure

| File | Responsibility |
|---|---|
| `tests/ui/hygiene/scan.ts` (create) | Pure source scanners: file walk, comment stripping, and one `find*` function per rule. No assertions. |
| `tests/ui/hygiene/scan.test.ts` (create) | Fixture tests proving each scanner flags the bad pattern and accepts the good one. |
| `tests/ui/hygiene/allowlist.ts` (create) | The only exceptions: proper nouns, allowed Vietnamese literals, allowed inline-style sites. Each entry has a reason. |
| `tests/ui/hygiene/legacy-removed.test.ts` (create) | `lib/format.ts` and superseded `lib/ui` components are gone; no orphans in `lib/ui`; `lucide-react` only via the icon map. |
| `tests/ui/hygiene/styling.test.ts` (create) | One stylesheet, preflight on, no legacy layer, theme globals kept, `var(--…)` resolves, no arbitrary values, inline styles only on allow-listed sites, no unstyled raw controls. |
| `tests/ui/hygiene/i18n.test.ts` (create) | No hard-coded user-visible strings and no Vietnamese outside `i18n/vi.ts`. |
| `tests/ui/i18n/format.test.ts` (create or extend) | Formatter behaviour formerly in `tests/ui/lib/format.test.ts`. |
| `tests/ui/i18n/html-lang.test.tsx` (create) | `<html lang>` follows the active locale. |
| `apps/desktop/src/styles/index.css` (modify) | The single stylesheet: Tailwind with preflight, tokens light/dark, base globals. |
| `apps/desktop/src/i18n/index.tsx` (modify) | Sets `document.documentElement.lang`; non-hook `t` if P1 did not export one. |
| `apps/desktop/index.html` (modify) | `lang="vi"`. |
| `docs/<YYYY-MM-DD>-ui-redesign-final-pass.md` (create) | Evidence record of the visual/a11y pass (the date is the day Task 7 runs). |
| `README.md`, `docs/phase-1-operations.md` (modify) | Studio, language switch, appearance, contributor rules. |

Deleted: `src/lib/format.ts`, `tests/ui/lib/format.test.ts`, the superseded/orphaned `src/lib/ui/*` files, every `*.css` under `src/` except `styles/index.css`.

---

### Task 1: Source hygiene scanners

**Files:**
- Create: `tests/ui/hygiene/scan.ts`
- Create: `tests/ui/hygiene/allowlist.ts`
- Test: `tests/ui/hygiene/scan.test.ts`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces (all in `tests/ui/hygiene/scan.ts`):
  - `interface Finding { file: string; line: number; rule: "jsx-attr" | "call" | "object-prop" | "prose-literal" | "vietnamese" | "arbitrary-value" | "unstyled-control"; text: string }`
  - `interface InlineStyle { file: string; line: number; keys: string[]; staticKeys: string[]; opaque: boolean }`
  - `SRC: string` = `resolve(process.cwd(), "src")` (vitest runs from `apps/desktop`, as `tests/ui/app/layout-css.test.ts` already relies on)
  - `sourceFiles(root: string, opts?: { ext?: string[]; exclude?: RegExp[] }): { file: string; code: string }[]` — recursive, `file` relative to `root` with `/` separators; default `ext` `[".ts", ".tsx"]`
  - `stripComments(code: string): string` — blanks `//…` and `/*…*/` (also `{/*…*/}` in JSX) with spaces, keeps newlines and string contents, so line numbers stay valid
  - `findHardcodedUiStrings(file: string, code: string, isAllowed: (literal: string) => boolean): Finding[]`
  - `findVietnamese(file: string, code: string): Finding[]`
  - `findArbitraryValues(file: string, code: string): Finding[]`
  - `findInlineStyles(file: string, code: string): InlineStyle[]`
  - `findUnstyledControls(file: string, code: string): Finding[]`
  - `messageKeys(catalogue: object): Set<string>` — dotted paths of every leaf; an object whose keys are exactly `one`/`other` counts as one leaf at its own path
- Produces (in `tests/ui/hygiene/allowlist.ts`):
  - `PROPER_NOUNS: ReadonlySet<string>`
  - `ALLOWED_VIETNAMESE: readonly { file: string; literal: string; reason: string }[]`
  - `STYLE_ALLOWLIST: Readonly<Record<string, { keys: readonly string[]; reason: string }>>`

Rule definitions the implementer must follow exactly:

- **jsx-attr**: attributes `aria-label`, `aria-description`, `aria-valuetext`, `aria-roledescription`, `title`, `placeholder`, `alt`, `label`, `description`, `tooltip`, `confirmLabel`, `cancelLabel`, `heading`, `message`, `containerAriaLabel`, whose value is a string literal, or a template literal whose static parts contain `/\p{L}{2,}/u`. Allowed if `isAllowed(literal)`, or the literal has no `/\p{L}{2,}/u` (so `alt=""` passes).
- **call**: first argument of `notify(`, `toast(`, `toast.<name>(`, `confirm(`, `window.confirm(`, `alert(`, `window.alert(`, `prompt(`, `window.prompt(` is a string or template literal with a letter run that `isAllowed` rejects.
- **object-prop**: `label|help|title|description|tooltip|placeholder|hint|message|summary` followed by `:` and such a literal.
- **prose-literal**: any other string/template literal that either (a) has at least two space-separated words with `\p{L}` and starts with an uppercase letter, or (b) contains a space and ends in `.`, `…`, `?` or `!`; skipped when it is an argument of `console.*(`, `new Error(`, `cn(`, `clsx(`, `cva(`, or an `import`/`export … from` specifier, or a `className=`/`data-testid=` value.
- Each literal yields at most one finding: the first matching rule in the order above.
- **arbitrary-value**: inside any string literal or template static part, a class token containing `-[` … `]` or `-(` … `)` that is not followed by `:` (that would be an arbitrary *variant*, allowed) and whose bracket content does not contain `--radix-` (Radix CSS variables are the one allowed value).
- **inline style**: JSX `style={{ … }}` → `keys` are its top-level keys (a spread is the key `"..."`), `staticKeys` those whose value is a bare number or a string literal without `${`. `style={expr}` (not an object literal) and DOM writes `.style.<prop> =` / `.style.cssText =` produce `opaque: true` with empty `keys`.
- **unstyled-control**: an opening `<button`, `<input`, `<select>`/`<select ` or `<textarea` tag (lower-case, i.e. a DOM element) with no `className=` attribute before its closing `>`.

- [ ] **Step 1: Write the failing fixture tests** in `tests/ui/hygiene/scan.test.ts`

```ts
import { describe, expect, it } from "vitest";
import { findArbitraryValues, findHardcodedUiStrings, findInlineStyles, findUnstyledControls, findVietnamese, messageKeys, stripComments } from "./scan";

const allowed = (s: string) => s === "studio.save";
const rules = (code: string) => findHardcodedUiStrings("x.tsx", code, allowed).map((f) => f.rule);

describe("findHardcodedUiStrings", () => {
  it("flags literal and template UI attributes", () => {
    expect(rules(`<button aria-label="Close" />`)).toEqual(["jsx-attr"]);
    expect(rules("<div aria-label={`${label} resize ${handle}`} />")).toEqual(["jsx-attr"]);
    expect(rules(`<input placeholder="Search" title="Find it" />`)).toEqual(["jsx-attr", "jsx-attr"]);
  });
  it("accepts message keys, empty alt and expressions", () => {
    expect(rules(`<IconButton label="studio.save" /><img alt="" /><b title={t("a.b")} />`)).toEqual([]);
  });
  it("flags literal toasts and confirms, once each", () => {
    expect(rules("notify(\"Setup saved.\"); window.confirm(\"Discard?\"); toast.error(`Failed ${x}`)")).toEqual(["call", "call", "call"]);
    expect(rules(`notify(t("studio.saved"))`)).toEqual([]);
  });
  it("flags copy in label/help objects and prose tuples", () => {
    expect(rules(`[{ value: "manual", label: "Manual", help: "Code runs OCR" }]`)).toEqual(["object-prop", "object-prop"]);
    expect(rules(`const S = [["settings-ai", "AI Connections"]];`)).toEqual(["prose-literal"]);
  });
  it("ignores keys, errors, classes and imports", () => {
    expect(rules(`if (e.key === "Escape") throw new Error("engine media request returned 500"); cn("flex items-center"); import x from "./A B";`)).toEqual([]);
  });
  it("reports the 1-based line", () => {
    expect(findHardcodedUiStrings("x.tsx", `\n\n<b title="Hi there" />`, allowed)[0].line).toBe(3);
  });
});

it("stripComments keeps strings and line count", () => {
  const out = stripComments(`const u = "http://a"; // note\n/* x\ny */ {/* z */}`);
  expect(out).toContain(`"http://a"`); expect(out).not.toMatch(/note|x|z/); expect(out.split("\n")).toHaveLength(3);
});

it("findVietnamese ignores comments", () => {
  expect(findVietnamese("x.ts", `// Duyệt\nconst a = "Đã lưu";`)).toEqual([expect.objectContaining({ line: 2, rule: "vietnamese" })]);
});

it.each([
  ["text-[13px] p-2", 1], ["rounded-[2px]", 1], ["bg-(--color-x)", 1],
  ["data-[state=open]:bg-accent [&_svg]:size-4", 0],
  ["w-(--radix-select-trigger-width) max-h-[var(--radix-popover-content-available-height)]", 0],
])("findArbitraryValues(%s)", (cls, n) => expect(findArbitraryValues("x.tsx", `cn("${cls}")`)).toHaveLength(n));

describe("findInlineStyles", () => {
  it("separates dynamic and static keys", () => {
    expect(findInlineStyles("x.tsx", `<div style={{ left: x, top: y }} />`)).toEqual([{ file: "x.tsx", line: 1, keys: ["left", "top"], staticKeys: [], opaque: false }]);
    expect(findInlineStyles("x.tsx", `<div style={{ position: "absolute", height: 224, ...rest }} />`)[0]).toMatchObject({ keys: ["position", "height", "..."], staticKeys: ["position", "height"] });
    expect(findInlineStyles("x.tsx", `<div style={{ "--frame-ratio": w / h } as CSSProperties} />`)[0].keys).toEqual(["--frame-ratio"]);
  });
  it("marks non-literal and DOM styles opaque", () => {
    expect(findInlineStyles("x.tsx", `<div style={s} />`)[0].opaque).toBe(true);
    expect(findInlineStyles("x.ts", `el.style.cssText = "position:absolute";`)[0].opaque).toBe(true);
  });
});

it("findUnstyledControls", () => {
  expect(findUnstyledControls("x.tsx", `<button type="button" onClick={f}>`)).toHaveLength(1);
  expect(findUnstyledControls("x.tsx", `<button className={cn("x")} type="button"><Button>`)).toHaveLength(0);
});

it("messageKeys flattens plurals to one key", () => {
  expect([...messageKeys({ a: { b: "x", n: { one: "1", other: "n" } } })].sort()).toEqual(["a.b", "a.n"]);
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `pnpm --filter desktop exec vitest run hygiene/scan`
Expected: FAIL — `Failed to resolve import "./scan"`.

- [ ] **Step 3: Implement `tests/ui/hygiene/scan.ts`** with the signatures and rules above. Use `node:fs` (`readdirSync`, `readFileSync`) and plain regular expressions over `stripComments(code)`; compute `line` from the match offset. No TypeScript-compiler dependency.

- [ ] **Step 4: Create `tests/ui/hygiene/allowlist.ts`** with the three exports. Start `PROPER_NOUNS` with product and engine names that are never translated: `FrameFlow`, `Ollama`, `Gemini`, `Claude`, `Azure`, `F5`, `F5-TTS`, `ViZipVoice`, `VieNeu-TTS`, `yt-dlp`, `FFmpeg`, `HDemucs`, `RapidOCR`, `OCR`, `ASR`, `TTS`, `MP4`. Start `ALLOWED_VIETNAMESE` with the subtitle sample line `"Phụ đề tiếng Việt mẫu…"` (today `features/sources/video-setup-model.ts:14`; use the file P2 moved it to), reason: "sample of the Vietnamese output subtitle shown in the text-style preview; it is output content, not UI copy, so it is the same in both locales". Start `STYLE_ALLOWLIST` empty; Task 5 fills it.

- [ ] **Step 5: Run to verify it passes**

Run: `pnpm --filter desktop exec vitest run hygiene/scan`
Expected: PASS (all cases).

- [ ] **Step 6: Lint and commit**

Run: `pnpm --filter desktop lint` — Expected: exit 0.

```bash
git add tests/ui/hygiene/scan.ts tests/ui/hygiene/scan.test.ts tests/ui/hygiene/allowlist.ts
git commit -m "test(ui): add source hygiene scanners for the redesign clean-up"
```

---

### Task 2: Retire the `lib/format.ts` shims

**Files:**
- Delete: `apps/desktop/src/lib/format.ts`, `tests/ui/lib/format.test.ts`
- Modify: every importer of `@/lib/format` (list from Step 1)
- Test: `tests/ui/hygiene/legacy-removed.test.ts` (create), `tests/ui/i18n/format.test.ts` (create or extend)

**Interfaces:**
- Consumes: `SRC`, `sourceFiles` (Task 1); from P1 `src/i18n/format.ts`: `formatBytes(n: number, locale: Locale)`, `formatDurationMs(ms: number, locale: Locale)`, `formatUtc(iso: string | null | undefined, locale: Locale)`, `formatDateTime(iso: string, locale: Locale)`; `useLocale(): { locale: Locale; setLocale(l: Locale): void }` from `@/i18n`.
- Produces: `tests/ui/hygiene/legacy-removed.test.ts` with a helper `importers(spec: RegExp): string[]` that Task 3 reuses: the files whose `import … from "<specifier>"` (or `import "<specifier>"`) specifier matches `spec`, as paths relative to `SRC` for app files (`features/…`, `lib/ui/…`) and prefixed `tests/ui/` for test files.

- [ ] **Step 1: List what still uses the shim**

Run: `rg -n "@/lib/format|lib/format\"" apps/desktop/src tests/ui`
Expected: some lines (P1–P3 may have migrated a few). Keep this list for Step 5.

- [ ] **Step 2: Write the failing tests**

In `tests/ui/hygiene/legacy-removed.test.ts`:

```ts
it("lib/format.ts is gone and nothing imports it", () => {
  expect(existsSync(resolve(SRC, "lib/format.ts"))).toBe(false);
  expect(importers(/(^|\/)lib\/format$/)).toEqual([]);
});
```

In `tests/ui/i18n/format.test.ts` (add only the cases P1's tests do not already pin; values carried over from `tests/ui/lib/format.test.ts` plus Review Focus 5):

```ts
it.each([[0, "0:00"], [65_000, "1:05"], [3_725_000, "1:02:05"]] as const)("formatDurationMs(%s)", (ms, out) => {
  expect(formatDurationMs(ms, "en")).toBe(out); expect(formatDurationMs(ms, "vi")).toBe(out);
});
it("formatDurationMs shows a dash for non-finite input", () => expect(formatDurationMs(Number.NaN, "vi")).toBe("—"));
it("formatBytes", () => {
  expect(formatBytes(1_572_864, "en")).toBe("1.5 MB"); expect(formatBytes(1_572_864, "vi")).toBe("1,5 MB");
  expect(formatBytes(512, "en")).toBe("512 B"); expect(formatBytes(2048, "en")).toBe("2.0 KB");
});
it("formatUtc keeps today's empty and invalid behaviour", () => {
  expect(formatUtc(null, "vi")).toBe("—"); expect(formatUtc(undefined, "en")).toBe("—");
  expect(formatUtc("not a date", "en")).toBe("not a date");
  expect(formatUtc("2026-12-22T08:30:00Z", "vi")).not.toBe(formatUtc("2026-12-22T08:30:00Z", "en"));
});
```

If P1's implementation already pins a different but intentional value for a case (for example `"2,0 KB"` rounding), keep P1's value and drop the duplicate here.

- [ ] **Step 3: Run to verify they fail**

Run: `pnpm --filter desktop exec vitest run hygiene/legacy-removed i18n/format`
Expected: FAIL on "lib/format.ts is gone" (file still exists). Any formatter case that fails is a P1 behaviour gap: fix it in `src/i18n/format.ts` in Step 4.

- [ ] **Step 4: Switch every caller to `@/i18n/format`** with the active locale: in components take `const { locale } = useLocale()`; module-level helpers (today `AIRunChanges.tsx:14`) gain a `locale: Locale` parameter. Callers that may pass `null` to `formatDurationMs` guard at the call site (the contract signature takes `number`; SourceCard already guards with `source.duration_ms ? … : null`).

- [ ] **Step 5: Delete the shim and its old test**

```bash
git rm apps/desktop/src/lib/format.ts tests/ui/lib/format.test.ts
```

- [ ] **Step 6: Verify**

Run: `pnpm --filter desktop exec vitest run hygiene/legacy-removed i18n/format && pnpm --filter desktop typecheck && pnpm --filter desktop test`
Expected: PASS; `tsc` exit 0.

- [ ] **Step 7: Commit**

```bash
git add -A apps/desktop/src tests/ui
git commit -m "refactor(ui): drop lib/format shims in favour of i18n/format"
```

---

### Task 3: Retire superseded `lib/ui` components

**Files:**
- Delete: `src/lib/ui/Icon.tsx`, `Modal.tsx`, `ConfirmDialog.tsx`, `Tooltip.tsx`, `FieldErrors.tsx`, and any other `src/lib/ui/*` file with no importer
- Create (only if `fieldMessages` is still imported): `src/lib/field-messages.ts`
- Modify: remaining importers found in Step 1
- Test: `tests/ui/hygiene/legacy-removed.test.ts`

**Interfaces:**
- Consumes: `importers()` (Task 2); `Icons` from `@/components/app/icons`; `Dialog*`, `AlertDialog*`, `Tooltip*` from `@/components/ui/*`; `IconButton`, `Field` from `@/components/app/*`; `notify` as P1 left it.
- Produces: `fieldMessages(errors: Record<string, string[]>, path: string): string[]` in `src/lib/field-messages.ts` (unchanged behaviour: messages for `path` and every key under `path.`), only if still used.

- [ ] **Step 1: Inventory remaining importers**

```bash
for f in Icon Modal ConfirmDialog Tooltip FieldErrors FramePicker RegionEditor JobProgress Pagination ErrorBanner notifications WorkspaceIllustration navigation-slot; do
  printf '%-22s ' "$f"; rg -l "lib/ui/$f[\"']|from \"\./$f\"" apps/desktop/src tests/ui | tr '\n' ' '; echo; done
ls apps/desktop/src/lib/ui
```

Expected: the first five lines empty (P1–P3 migrated them). Every non-empty line among the first five is a leftover to migrate in Step 4.

- [ ] **Step 2: Write the failing tests** in `tests/ui/hygiene/legacy-removed.test.ts`

```ts
const SUPERSEDED = ["Icon.tsx", "Modal.tsx", "ConfirmDialog.tsx", "Tooltip.tsx", "FieldErrors.tsx"];
it.each(SUPERSEDED)("lib/ui/%s is gone", (f) => expect(existsSync(resolve(SRC, "lib/ui", f))).toBe(false));

it("every lib/ui module is imported from outside lib/ui", () => {
  const orphans = readdirSync(resolve(SRC, "lib/ui")).filter((f) => {
    const name = f.replace(/\.tsx?$/, "");
    return importers(new RegExp(`lib/ui/${name}$`)).filter((p) => !p.startsWith("lib/ui/")).length === 0;
  });
  expect(orphans).toEqual([]);
});

it("features take icons from the Icons map only", () => {
  const direct = sourceFiles(SRC).filter(({ file, code }) =>
    /(from\s+|import\s*\(\s*)["']lucide-react["']/.test(code) && !file.startsWith("components/ui/") && file !== "components/app/icons.ts");
  expect(direct.map((f) => f.file)).toEqual([]);
});
```

- [ ] **Step 3: Run to verify**

Run: `pnpm --filter desktop exec vitest run hygiene/legacy-removed`
Expected: FAIL at least on "lib/ui/Icon.tsx is gone" (P4 owns its removal per the contract's Ownership table).

- [ ] **Step 4: Migrate any leftovers from Step 1**, then delete

  - `Icon name="…"` → the `Icons` entry for that concept. Use the existing `Icons` key when the concept has one (`captions`→`Icons.subtitles`, `mic`→`Icons.voice`, `save`→`Icons.save`, `folder`→`Icons.folder`, `chevron-left`→`Icons.back`, `regenerate`→`Icons.retry` only if it means retry). For a concept with no key, append one entry to `components/app/icons.ts` (never change existing ones) using: `plus`→`Plus`, `search`→`Search`, `close`→`X`, `check`→`Check`, `refresh`→`RefreshCw`, `layers`→`Layers`, `film`→`Film`, `sidebar`→`PanelLeft`, `sun`→`Sun`, `moon`→`Moon`, `monitor`→`Monitor`, `chevron-right`→`ChevronRight`, `chevrons-left`→`ChevronsLeft`, `chevrons-right`→`ChevronsRight`, `chevron-down`→`ChevronDown`, `alert`→`TriangleAlert`, `download`→`Download`, `translate`→`Languages`, `clock`→`Clock`, `play`→`Play`, `file-text`→`FileText`, `upload`→`Upload`, `trash`→`Trash2`, `arrow`→`ArrowRight`.
  - `Modal` → `Dialog` + `DialogContent` + `DialogHeader`/`DialogTitle`; `busy` maps to blocking `onOpenChange` while pending.
  - `ConfirmDialog` → `AlertDialog` with `AlertDialogCancel` and a destructive `AlertDialogAction`; `pending` disables both.
  - `Tooltip` (render-prop) → `IconButton` for icon-only triggers, else `Tooltip`/`TooltipTrigger asChild`/`TooltipContent`.
  - `FieldErrors` → `Field error={fieldMessages(errors, path)}`; move `fieldMessages` to `src/lib/field-messages.ts` if anything still imports it.
  - `notifications.tsx`: if it still renders its own `ToastViewport` or imports `Icon`/a `.css` file, make it a thin wrapper over sonner keeping `notify(message: string, tone: "success" | "warning" | "error" = "success"): void` (same name and callers; `toast.success`/`toast.warning`/`toast.error`; durations 5000 ms for success and 12000 ms otherwise; an identical visible message+tone is not shown twice; `<Toaster visibleToasts={4} />` from `components/ui/sonner` is the only viewport). Keep `tests/ui/support/notifications.test.tsx` passing, updating only selectors.

  ```bash
  git rm apps/desktop/src/lib/ui/{Icon,Modal,ConfirmDialog,Tooltip,FieldErrors}.tsx
  ```

  Delete any further file the orphan test names.

- [ ] **Step 5: Verify**

Run: `pnpm --filter desktop exec vitest run hygiene/legacy-removed && pnpm --filter desktop typecheck && pnpm --filter desktop lint && pnpm --filter desktop test`
Expected: all PASS / exit 0.

- [ ] **Step 6: Commit**

```bash
git add -A apps/desktop/src tests/ui
git commit -m "refactor(ui): remove superseded lib/ui components and the legacy icon set"
```

---

### Task 4: One stylesheet — fold `theme.css`, delete legacy CSS, preflight on

**Files:**
- Modify: `apps/desktop/src/styles/index.css`, `apps/desktop/src/main.tsx` (only if it still imports a legacy file)
- Delete: every `*.css` under `apps/desktop/src` except `styles/index.css` (at plan time: `theme.css`, `styles.css`, `app.css`, `app/ui.css`, `app/compact-shell.css`, `app/workspace-settings.css`, `features/sources/library-repair.css`, plus any of `features/ai/ai-run.css`, `features/sources/{video-setup,workspace-repair,extraction-logs}.css`, `features/editor/editor-inspectors.css` that P2 left)
- Modify: `tests/ui/app/layout-css.test.ts`; components still carrying legacy class names (Step 4)
- Test: `tests/ui/hygiene/styling.test.ts` (create)

**Interfaces:**
- Consumes: `SRC`, `sourceFiles`, `findUnstyledControls` (Task 1); contract tokens `--color-*`, `--text-*`, `--radius-*`.
- Produces: tokens `--color-selection` and `--color-scrollbar` (light `#ded6ec` / `#cdc6d8`, dark `#3b3456` / `#3d394a`, copied from theme.css) if P1 did not define them; `--font-sans` = `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif` (styles.css:2); `--spacing: 4px`.

- [ ] **Step 1: Write the failing tests** in `tests/ui/hygiene/styling.test.ts`

```ts
const css = () => readFileSync(resolve(SRC, "styles/index.css"), "utf8");

describe("stylesheet", () => {
  it("is the only stylesheet", () => expect(sourceFiles(SRC, { ext: [".css"] }).map((f) => f.file)).toEqual(["styles/index.css"]));
  it("enables preflight and drops the legacy layer", () => {
    expect(css()).toMatch(/@import\s+"tailwindcss";/);
    expect(css()).not.toMatch(/layer\(legacy\)|@layer\s+legacy|tailwindcss\/(theme|utilities)\.css/);
  });
  it("keeps the 4px grid and the theme globals theme.css provided", () => {
    const c = css();
    expect(c).toMatch(/--spacing:\s*4px/);
    expect(c).toMatch(/color-scheme:\s*light/); expect(c).toMatch(/color-scheme:\s*dark/);
    expect(c).toMatch(/\.theme-switching[\s\S]*transition:\s*none\s*!important/);
    expect(c).toMatch(/scrollbar-color:\s*var\(--color-scrollbar\)/);
    expect(c).toMatch(/caret-color:\s*var\(--color-accent\)/);
    expect(c).toMatch(/::selection/);
  });
});

it("every var(--…) in TS/TSX resolves to a declared token", () => {
  const declared = new Set([...css().matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));
  const files = sourceFiles(SRC);
  for (const { code } of files) for (const m of code.matchAll(/"(--[\w-]+)"\s*:/g)) declared.add(m[1]);
  const missing = files.flatMap(({ file, code }) => [...code.matchAll(/var\((--[\w-]+)/g)]
    .map((m) => m[1]).filter((v) => !declared.has(v) && !/^--(radix|tw)-/.test(v)).map((v) => `${file}: ${v}`));
  expect(missing).toEqual([]);
});

it("raw DOM controls outside components/ui carry classes", () => {
  expect(sourceFiles(SRC, { exclude: [/^components\/ui\//] }).flatMap(({ file, code }) => findUnstyledControls(file, code))).toEqual([]);
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `pnpm --filter desktop exec vitest run hygiene/styling`
Expected: FAIL on "is the only stylesheet" (legacy files listed) and "enables preflight".

- [ ] **Step 3: Inventory imports and token wiring**

```bash
find apps/desktop/src -name '*.css' | sort
rg -n "\.css[\"']" apps/desktop/src
rg -n "layer\(legacy\)|@layer|@import|--spacing|@custom-variant" apps/desktop/src/styles/index.css
rg -n "var\(--(bg|canvas|surface|border|text|muted|faint|accent|on-accent|ok|danger|warn|info|media-bg|shadow-rgb|scrollbar|selection|sage)" apps/desktop/src/styles/index.css
rg -n "delete root.dataset.theme" apps/desktop/src/lib/theme.ts
```

Expected: only `main.tsx` imports `./styles/index.css` (any component-level `.css` import is removed in Step 5). The fourth command shows whether P1's `@theme` refers to legacy names: if it does, Step 5 moves those values. The fifth must print nothing (P1 made "system" resolve to a concrete `data-theme`); if it prints, keep the `prefers-color-scheme` dark block in Step 5.

- [ ] **Step 4: Find legacy class names that would go dead**

```bash
cd /Users/buibatruong/Documents/Projects/frame-flow
for f in src/theme.css src/styles.css src/app.css src/app/ui.css src/app/compact-shell.css src/app/workspace-settings.css \
  src/features/ai/ai-run.css src/features/sources/library-repair.css src/features/sources/video-setup.css \
  src/features/sources/workspace-repair.css src/features/sources/extraction-logs.css src/features/editor/editor-inspectors.css; do
  git show "5916562:apps/desktop/$f"; done | grep -oE '\.[A-Za-z_][A-Za-z0-9_-]*' | sed 's/^\.//' | sort -u > /tmp/ff-legacy-classes.txt
python3 - <<'PY'
import re, pathlib
legacy = set(pathlib.Path("/tmp/ff-legacy-classes.txt").read_text().split())
hits = {}
files = list(pathlib.Path("apps/desktop/src").rglob("*.ts*")) + list(pathlib.Path("tests/ui").rglob("*.ts*"))
pat = re.compile(r'className=\{?["`]([^"`]*)["`]|cn\(([^)]*)\)|querySelector(?:All)?\(["\']([^"\']*)["\']|toHaveClass\(([^)]*)\)')
for p in files:
    for m in pat.finditer(p.read_text()):
        for tok in re.findall(r'[A-Za-z_][\w-]*', " ".join(g or "" for g in m.groups())):
            if tok in legacy: hits.setdefault(tok, set()).add(str(p))
for tok in sorted(hits): print(tok, "->", ", ".join(sorted(hits[tok])))
PY
```

Expected: every printed token is also a Tailwind utility (`flex`, `hidden`, `sticky`, `truncate`, …). Any other token (`button`, `secondary`, `chip`, `muted`, `small`, `field-help`, …) is a dead legacy class: replace it with components/utilities in the listed source file, or with a role/name query in the listed test file. Re-run until only Tailwind utilities remain.

- [ ] **Step 5: Rewrite `src/styles/index.css`**

  - Replace the `@layer legacy, …` declaration, every `@import "…" layer(legacy);` and the two `tailwindcss/theme.css`/`utilities.css` imports with `@import "tailwindcss";` (theme + preflight + utilities).
  - Keep `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));` and the `@theme` block. Ensure `@theme` has `--spacing: 4px` and `--font-sans` (values above).
  - Token values: `--color-*` light values on `@theme`/`:root`, dark values under `:root[data-theme="dark"]` (plus `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { … } }` only if Step 3's last command printed a line). Values are copied verbatim from `theme.css` light (lines 6–50) and dark (lines 52–143). Add `--color-selection` and `--color-scrollbar` if missing. Drop legacy names (`--bg`, `--surface`, …, `--shadow-rgb`, `--sage`, `--canvas`) once the var test passes without them.
  - `@layer base`: `:root { color-scheme: light }` and `color-scheme: dark` inside the dark selector(s); `body { background: var(--color-bg); color: var(--color-text); font-size: var(--text-base); line-height: var(--text-base--line-height); min-width: 760px; -webkit-font-smoothing: antialiased; font-synthesis: none; text-rendering: optimizeLegibility }`; `::selection { background: var(--color-selection); color: var(--color-text-strong) }`; `* { scrollbar-color: var(--color-scrollbar) transparent }`; `input, textarea { caret-color: var(--color-accent) }`; `.theme-switching, .theme-switching * { transition: none !important }`; `button:not(:disabled), [role="button"]:not([aria-disabled="true"]) { cursor: pointer }` (legacy styles.css behaviour; preflight v4 resets it); `:where(a, button, input, select, textarea, summary, [tabindex]):focus-visible { outline: 3px solid var(--color-accent); outline-offset: 3px }` (legacy styles.css values; component `focus-visible:` utilities still win); `svg { flex-shrink: 0 }`.
  - Replace remaining `var(--legacy-name)` in TSX with the `--color-*` token or, better, a class (Task 5 converts the inline styles).

- [ ] **Step 6: Delete the legacy stylesheets and their imports**

```bash
find apps/desktop/src -name '*.css' ! -path '*/styles/index.css' -print0 | xargs -0 git rm
rg -n "\.css[\"']" apps/desktop/src     # Expected: only main.tsx importing ./styles/index.css
```

- [ ] **Step 7: Move the CSS-file assertions in `tests/ui/app/layout-css.test.ts`**

Keep the `desktop CSP` describe. Delete the `layout CSS` describe (it reads deleted files) and, unless P3 already covers them, assert the same behaviour on the rendered component: the element holding the preset editor's save/cancel actions has classes `sticky` and `top-0` (in `tests/ui/features/presets/preset-editor.test.tsx`); the Settings → Workflow limits grid has `items-start` (in `tests/ui/features/settings/workflow-settings.test.tsx`).

- [ ] **Step 8: Run the tests**

Run: `pnpm --filter desktop exec vitest run hygiene/styling app/layout-css && pnpm --filter desktop test && pnpm --filter desktop build`
Expected: PASS; build exit 0.

- [ ] **Step 9: Preflight regression sweep in the running app**

Quit the installed app first (same app-data directory). Run:

```bash
FRAMEFLOW_SIDECAR_CMD="[\"uv\",\"run\",\"--project\",\"$PWD\",\"python\",\"-m\",\"frameflow.sidecar\"]" pnpm --filter desktop tauri dev
```

On every screen (list in Task 7) check the preflight-sensitive elements and fix with utilities on the owning component: headings keep their scale (`text-xl`/`text-lg`); lists that are meant to look like lists have `list-disc pl-5`; links are distinguishable; no bare buttons; tables keep cell padding/borders; `fieldset` and `details/summary` look intended; `<progress>` is styled; `input[type=color]` and `input[type=range]` keep size; the stage `<video>` and frame `<img>` keep aspect ratio and are not stretched or clipped (`img, video { max-width:100%; height:auto; display:block }` from preflight); inline icons inside text still sit on the text line (preflight sets `svg { display:block; vertical-align:middle }`; keep the global `svg { flex-shrink:0 }` from `styles.css:3`, and give an icon that sits inside running text `inline-block align-middle` on that icon rather than changing the global rule); elements with the `hidden` attribute stay hidden. Expected: no regression left; each fix committed with this task.

- [ ] **Step 10: Commit**

```bash
git add -A apps/desktop/src tests/ui
git commit -m "style(ui): single Tailwind stylesheet with preflight; fold theme.css; delete legacy CSS"
```

---

### Task 5: No arbitrary values; inline styles only for dynamic geometry

**Files:**
- Modify: `tests/ui/hygiene/allowlist.ts` (`STYLE_ALLOWLIST`), `tests/ui/hygiene/styling.test.ts`
- Modify: every file the new tests name (at plan time: `SubtitleTimeline.tsx:130,133,152,184`, `VideoCanvas.tsx:273,359`, `OverlayLayer.tsx:107-155,237-280`, `OverlayInspector.tsx:181`, `SubtitleLayer.tsx:145`; P2 may have moved them under `features/studio/`)

**Interfaces:**
- Consumes: `findArbitraryValues`, `findInlineStyles`, `STYLE_ALLOWLIST` (Task 1).
- Produces: the final `STYLE_ALLOWLIST` — the list of places allowed to set inline styles, each with its allowed keys and reason.

- [ ] **Step 1: Write the failing tests** (append to `tests/ui/hygiene/styling.test.ts`)

```ts
it("uses no arbitrary Tailwind values", () => {
  expect(sourceFiles(SRC).flatMap(({ file, code }) => findArbitraryValues(file, code))).toEqual([]);
});

describe("inline styles", () => {
  const sites = sourceFiles(SRC).flatMap(({ file, code }) => findInlineStyles(file, code));
  it("appear only in allow-listed files, with allowed dynamic keys", () => {
    const bad = sites.filter((s) => {
      const entry = STYLE_ALLOWLIST[s.file];
      return !entry || s.staticKeys.length > 0 || s.keys.some((k) => !entry.keys.includes(k) && !k.startsWith("--"));
    });
    expect(bad).toEqual([]);
  });
  it("allow-list has no stale entries", () => {
    expect(Object.keys(STYLE_ALLOWLIST).filter((f) => !sites.some((s) => s.file === f))).toEqual([]);
  });
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `pnpm --filter desktop exec vitest run hygiene/styling`
Expected: FAIL, listing each inline-style site (the allow-list is empty) and any arbitrary values.

- [ ] **Step 3: Fill `STYLE_ALLOWLIST`** with the sites whose values are computed at run time and cannot be a static class, and nothing else. Allowed keys per category:
  - **Stage geometry** (positions and sizes in video/frame pixels): `left`, `top`, `right`, `bottom`, `width`, `height`, `aspectRatio`, `transform`, custom properties `--*`. Candidates: `RegionEditor.tsx` (frame aspect ratio, region rects), `VideoCanvas.tsx` (measured container height, video rect), `OverlayLayer.tsx` (overlay boxes, clip rect), `SubtitleLayer.tsx` (subtitle host box; the `el.style.cssText` DOM write is `opaque` and listed with reason "JASSUB canvas host"), the studio stage frame wrappers that set `--frame-ratio`.
  - **Virtualised timeline rows**: `top`, `height` in `SubtitleTimeline.tsx` (row offset = index × `ROW_HEIGHT`).
  - **Previews of user-chosen values**: the subtitle text-style sample (`fontSize`, `color`, `background`, `WebkitTextStroke`), mask fill/blur in `OverlayLayer.tsx` (`background`, `backdropFilter`), watermark preview `opacity` (`PresetEditor.tsx` and the studio's regions panel).
  - **Data-driven bar widths**: `width` in the batch progress bar (`BatchReviewPage.tsx`), unless P3 replaced it with `Progress`.
  - Opaque `style={expr}` sites are allowed only in these files and must carry a reason naming what the expression holds.

- [ ] **Step 4: Convert every static visual style to classes** (via `cn()` for state): at plan time `display: "none"` → `hidden`; `overflowY: "auto", height: 224` → `overflow-y-auto h-56`; `marginLeft: 6` → `ml-1.5`; row `padding: "8px 12px"`, `cursor: "pointer"`, `position: "absolute"`, `left: 0, right: 0` → `px-3 py-2 cursor-pointer absolute inset-x-0`; `position: "absolute", bottom: 4` → `absolute bottom-1`; `background: "var(--media-bg)"` → `bg-media`; overlay `border: selected ? "2px solid var(--accent)" : "1px dashed var(--accent)"` → `selected ? "border-2 border-accent" : "border border-dashed border-accent"`; `opacity: enabled ? 1 : 0.3` → `!enabled && "opacity-30"`; `pointerEvents`/`touchAction`/`overflow` → `pointer-events-auto|none`, `touch-none`, `overflow-hidden`; resize handles `width: 8, height: 8, background: "var(--accent-solid)", left: -4 …` → `absolute size-2 bg-accent-solid -left-1|-right-1|-top-1|-bottom-1`. Replace each arbitrary value with the nearest scale token (type, spacing, radius); where no token fits, raise it with the owner instead of adding an exception.

- [ ] **Step 5: Run the tests**

Run: `pnpm --filter desktop exec vitest run hygiene/styling && pnpm --filter desktop lint && pnpm --filter desktop test`
Expected: PASS / exit 0.

- [ ] **Step 6: Commit**

```bash
git add -A apps/desktop/src tests/ui/hygiene
git commit -m "style(ui): replace static inline styles and arbitrary values with tokens"
```

---

### Task 6: Final i18n sweep

**Files:**
- Modify: `apps/desktop/eslint.config.js` (only if Step 1 fails), `apps/desktop/src/i18n/index.tsx`, `apps/desktop/index.html`, `apps/desktop/src/i18n/{vi,en}.ts`, every file the tests name
- Modify: `tests/ui/hygiene/allowlist.ts` (`PROPER_NOUNS`, `ALLOWED_VIETNAMESE` only with reasons)
- Test: `tests/ui/hygiene/i18n.test.ts` (create), `tests/ui/i18n/html-lang.test.tsx` (create)

**Interfaces:**
- Consumes: `findHardcodedUiStrings`, `findVietnamese`, `messageKeys`, `PROPER_NOUNS`, `ALLOWED_VIETNAMESE` (Task 1); `vi` from `@/i18n/vi`; `LocaleProvider`, `useLocale`, `useT`, `T`, `MessageKey` from `@/i18n`; `renderWithLocale` from `tests/ui/support/render-with-locale.tsx`.
- Produces: `LocaleProvider` keeps `document.documentElement.lang` equal to the active locale. A non-hook translator `t: T` exported from `@/i18n` (the spec's `t(key, params?)`), reading the locale `LocaleProvider` stores — only if P1 did not already export one; non-React modules (`lib/native.ts`, `lib/session.ts`, `features/editor/project-persistence.ts`, toast helpers) use it.

- [ ] **Step 1: Probe the JSX-literal lint rule**

```bash
cd apps/desktop
printf 'export const P = () => <p>Hello world</p>;\nexport const Q = () => <p>{"Hello"}</p>;\n' > src/__i18n_probe.tsx
pnpm exec eslint src/__i18n_probe.tsx; echo "exit=$?"; rm src/__i18n_probe.tsx
```

Expected: two errors (one per line) and `exit=1`. If either line passes, tighten the P1 rule in `eslint.config.js` so both fail (for `react/jsx-no-literals`: `["error", { noStrings: true, ignoreProps: true, allowedStrings: [<the existing allow-list>] }]`). Check that `src/components/ui/**` is **not** excluded from it, so shadcn's built-in `<span className="sr-only">Close</span>` texts are translated too.

- [ ] **Step 2: Write the failing tests**

`tests/ui/hygiene/i18n.test.ts`:

```ts
const keys = messageKeys(vi);
const isAllowed = (s: string) => keys.has(s) || PROPER_NOUNS.has(s.trim());
const files = sourceFiles(SRC, { exclude: [/^i18n\//, /^lib\/api\//] });

it("has no hard-coded user-visible strings", () => {
  expect(files.flatMap(({ file, code }) => findHardcodedUiStrings(file, code, isAllowed))).toEqual([]);
});

it("has no Vietnamese outside i18n/vi.ts", () => {
  const found = files.flatMap(({ file, code }) => findVietnamese(file, code))
    .filter((f) => !ALLOWED_VIETNAMESE.some((a) => a.file === f.file && f.text.includes(a.literal)));
  expect(found).toEqual([]);
});
```

`tests/ui/i18n/html-lang.test.tsx`:

```tsx
function Switch() { const { setLocale } = useLocale(); return <button type="button" className="x" onClick={() => setLocale("en")}>en</button>; }
it("keeps <html lang> equal to the active locale", async () => {
  renderWithLocale(<Switch />, { locale: "vi" });
  expect(document.documentElement.lang).toBe("vi");
  await userEvent.click(screen.getByRole("button"));
  expect(document.documentElement.lang).toBe("en");
});
it("index.html defaults to the default locale", () => {
  expect(readFileSync(resolve(process.cwd(), "index.html"), "utf8")).toMatch(/<html lang="vi">/);
});
```

(The test file may need an `// eslint-disable-next-line` for the `en` literal if the lint rule covers `tests/ui`; prefer `{"en"}` in an allow-listed form if the rule allows it.)

- [ ] **Step 3: Run to verify they fail**

Run: `pnpm --filter desktop exec vitest run hygiene/i18n i18n/html-lang`
Expected: FAIL; the first test lists the remaining literals (at minimum the native dialog titles in `lib/native.ts:9` and `lib/session.ts:19` unless P1–P3 fixed them), `html-lang` fails on `lang`.

- [ ] **Step 4: Fix each finding**

  - Every literal becomes a key in **both** catalogues under the namespace of the feature that shows it (`studio.*`, `projects.*`, `settings.*`, …; shared words go to `common.*`). Interpolated text (`` `${label} resize ${handle}` ``) becomes a key with `{label}`/`{handle}` params. Counts use `t.plural`.
  - Non-React modules call the non-hook `t`.
  - `window.confirm` texts become `t()` strings, or the `AlertDialog` P2 introduced.
  - Third-party defaults that surface English: sonner `<Toaster containerAriaLabel={t("common.notifications")} />` and any default `aria-label`/sr-only text inside `components/ui/*`.
  - Engine text stays as received inside the details affordance (spec §2); it is data, not a literal in `src/`.
  - Add to `PROPER_NOUNS`/`ALLOWED_VIETNAMESE` only true proper nouns / output content, each with a reason. Never add UI copy there.
  - `LocaleProvider`: set `document.documentElement.lang = locale` on mount and on change. `index.html`: `<html lang="vi">`.

- [ ] **Step 5: Run the tests and the parity guards**

Run: `pnpm --filter desktop exec vitest run hygiene/i18n i18n && pnpm --filter desktop lint && pnpm --filter desktop typecheck && pnpm --filter desktop test`
Expected: PASS / exit 0, including P1's `tests/ui/i18n/parity.test.ts` and `engine-codes.test.ts`.

- [ ] **Step 6: Commit**

```bash
git add -A apps/desktop tests/ui
git commit -m "fix(i18n): translate remaining strings; html lang follows the locale"
```

---

### Task 7: Visual and accessibility pass on the installed app (impeccable)

**Files:**
- Create: `docs/<YYYY-MM-DD>-ui-redesign-final-pass.md` (evidence record; screenshots stay outside the repo, per `docs/phase-1-operations.md`)
- Modify: only files that P0/P1 findings point at, each fix with a test when it changes behaviour

**Interfaces:**
- Consumes: the built app from Tasks 1–6.
- Produces: the evidence record; no code interface.

- [ ] **Step 1: Build the frontend and record sizes**

Run: `pnpm --filter desktop build`
Expected: exit 0. Note the CSS and JS asset sizes (raw and gzip) next to the spec baseline (CSS 91 KB / 17 KB gzip, JS 522 KB / 163 KB gzip) for the record. Then:

```bash
find apps/desktop/dist -name '*.wasm' -exec basename {} \; | sort | uniq -c   # Expected: every count is 1
test ! -e apps/desktop/public/jassub && echo NO-JASSUB-COPY                    # Expected: NO-JASSUB-COPY
```

- [ ] **Step 2: Build the macOS app bundle** (reuses the staged runtime in `apps/desktop/src-tauri/resources`; if that folder is missing run `make bundle-runtime TARGET=aarch64-apple-darwin` first)

```bash
pnpm --filter desktop tauri build --bundles app --target aarch64-apple-darwin --config src-tauri/tauri.bundle.conf.json
APP_NEW=apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app
make verify-bundle TARGET=aarch64-apple-darwin RESOURCES="$APP_NEW/Contents/Resources"
codesign --verify --deep --strict "$APP_NEW" && echo SIGNED
```

Expected: build exit 0; verify-bundle reports no problems; `SIGNED`.

- [ ] **Step 3: Install to `/Applications/FrameFlow.app`**

```bash
AD="$HOME/Library/Application Support/app.frameflow.desktop"
sqlite3 -readonly "$AD/frameflow.db" "select kind, state from jobs where state in ('queued','running');"
sqlite3 -readonly "$AD/frameflow.db" "select state, count(*) from ai_runs where state not in ('completed','failed','cancelled') group by state;"
```

Expected: the first query prints nothing; the second prints nothing or only states waiting on the user. If a job or AI run is executing, wait — do not quit the app under it. Then:

```bash
osascript -e 'quit app "FrameFlow"'; sleep 3
STAMP=$(date +%Y%m%d-%H%M%S); mv /Applications/FrameFlow.app "/tmp/FrameFlow-before-p4-$STAMP.app"
ditto "$APP_NEW" /Applications/FrameFlow.app
codesign --verify --deep --strict /Applications/FrameFlow.app && open -a /Applications/FrameFlow.app
```

Expected: the app starts and reaches the Projects screen (engine ready). The previous app stays in `/tmp` for rollback.

- [ ] **Step 4: Load impeccable context once** (repo root as cwd)

Run: `/Users/buibatruong/.claude/skills/impeccable/scripts/impeccable context --target apps/desktop/src`
Expected: context printed (no PRODUCT.md/DESIGN.md exists; the pass is a refinement of the shipped direction A, so do not run `init` or redesign — "Refinement preserves").

- [ ] **Step 5: Capture each screen in four combinations**

Combinations: **vi + light**, **vi + dark**, **en + light**, **en + dark**. Switch language in Settings → General → Language and theme in Settings (or the sidebar footer) inside the app. Size the window to the minimum for one pass and to 1440×960 for the other:

```bash
osascript -e 'tell application "System Events" to tell process "FrameFlow" to set size of front window to {1120, 720}'
EV=/tmp/frameflow-p4-visual; mkdir -p "$EV"
osascript -e 'tell application "FrameFlow" to activate'; sleep 1
screencapture -x "$EV/<screen>-<locale>-<theme>-<size>.png"
```

(Or the harness's computer-use screenshot with FrameFlow frontmost.) Navigate with the app's own UI; the installed build has no address bar. Screens:

1. App start (engine starting / ready) and the model-onboarding dialog if it appears.
2. Projects: list, empty state, Create project dialog, delete-workspace confirmation.
3. Project library: table, pagination, source cards in each status.
4. Batch intake (new batch).
5. Batch review (progress bar, bulk actions).
6. Studio: top bar (breadcrumb, save state, undo/redo, ⋯ menu, primary action); each rail panel `regions`, `text`, `subtitles`, `audio`, `ai`, `logs`; stage before a preview (FramePicker + RegionEditor) and with a preview (VideoCanvas, source ↔ edited); timeline empty and with segments; AI approval state; conflict/warning banner if reproducible; PipelineStartDialog; Retry dialog.
7. Presets list and preset editor.
8. Settings: every section, including General (language, theme).
9. Diagnostics.
10. Toasts and alert dialogs met on the way.

- [ ] **Step 6: Per-screen checklist** (every combination; record ✔ or the finding in the evidence record)

- Language: every visible string is in the active locale, except proper nouns, user content and engine text inside its details affordance; no raw key (`studio.…`) visible; Vietnamese text not clipped or overflowing at 1120×720.
- System: type sizes only from the scale (page title `xl`, section `lg`); control heights 28/32/36; labels above controls; left edges of controls in a panel aligned; icons from one family, one icon per concept.
- Icon-only controls: tooltip on hover **and** on keyboard focus; accessible name read by VoiceOver (⌘F5) matches the tooltip.
- Keyboard: Tab order follows the layout; focus ring visible on every control in both themes; Esc closes menus/dialogs and focus returns to the trigger; studio shortcuts 1–6 switch panels.
- Contrast: body text ≥ 4.5:1, large text and icons ≥ 3:1; check `muted`/`faint` text and disabled states in dark.
- Dark: no light flashes on theme switch or navigation; native selects, colour inputs and scrollbars are dark.
- States: empty, loading and error states exist and use `EmptyState`/banners.
- Preflight: nothing in the Task 4 Step 9 list regressed.

- [ ] **Step 7: Run the impeccable audit per screen**

For each screen in Step 5 invoke the `impeccable` skill with `audit <screen route or feature folder>` (for example `audit apps/desktop/src/features/studio`), giving it the four screenshots. Tauri on macOS uses WKWebView, which exposes no DevTools port, so per `reference/audit.md` the rendered detector cannot run: the audit scans source with

```bash
/Users/buibatruong/.claude/skills/impeccable/scripts/impeccable detect --json apps/desktop/src/features/<feature>
```

(exit 0 = no findings, 2 = findings; verify each finding in context) and states "rendered check did not run (WKWebView, no CDP)". Let the skill save the report (`impeccable audit-storage write …`). Record each screen's score out of 20 and P0–P3 counts.

- [ ] **Step 8: Run the impeccable critique per screen**

Invoke the `impeccable` skill with `critique <screen>`. On Tauri/macOS it runs Assessment A (design review on the screenshots) and the source scan only, and says so in Run Notes (`reference/critique.md`). Give Assessment A the vi + light screenshots as primary and the other three combinations as evidence. Record the score and findings.

- [ ] **Step 9: Fix P0 and P1 findings; record P2/P3**

Fix every P0/P1 from Steps 6–8 within this phase's scope (no redesign; direction A tokens only; no new features), using the command the audit recommends for it (`harden`, `layout`, `typeset`, `clarify`, `adapt`, `polish`), scoped to the screen. A behaviour fix gets a test in the owning feature's test file; a visual fix is re-captured. Re-run `audit` on each changed screen. Expected: zero open P0/P1 on every screen. P2/P3 go to the evidence record for the owner.

- [ ] **Step 10: Write the evidence record** `docs/<YYYY-MM-DD>-ui-redesign-final-pass.md`: commit hash; app build command; bundle sizes vs baseline; the screen × combination matrix; audit and critique scores per screen; fixed findings (with commit); open P2/P3; the statement that the rendered detector did not run on WKWebView; WebView2 status (filled in by Task 9).

- [ ] **Step 11: Verify and commit**

Run: `make check`
Expected: exit 0.

```bash
git add -A apps/desktop tests/ui docs/*-ui-redesign-final-pass.md
git commit -m "fix(ui): final visual and accessibility pass (impeccable audit and critique)"
```

---

### Task 8: README and operations docs for the new UI

**Files:**
- Modify: `README.md` (Features: "Per-video setup", "Editor"; "How it works"; "Quick start"; "Repository layout" line for `src/`; "Development → Conventions")
- Modify: `docs/phase-1-operations.md` (new "Language and appearance" section after "Install and uninstall"; UI paths in "yt-dlp update and rollback", "Models folder")

**Interfaces:**
- Consumes: the final `src/i18n/en.ts` and `src/i18n/vi.ts` labels.
- Produces: docs only.

- [ ] **Step 1: Write the doc changes**

  - README Features: merge "Per-video setup" and "Editor" into **Video studio**: one screen with the video and timeline always visible; a left rail with Regions & masks, Text style, Subtitles, Audio & voice, AI, Logs (shortcuts 1–6); a top bar with breadcrumb, save state, undo/redo, ⋯ menu and one primary action that follows the video's state; opening a video hides the app sidebar (focus mode). Keep every capability sentence that exists today.
  - README: new subsection **Language and appearance**: Vietnamese (default) or English, switched in Settings → General → Language, applied immediately and remembered on this computer; light, dark or system theme.
  - README Quick start steps 3–5 and the "How it works" diagram: studio wording (`(editor)` → `(studio)`), with the English labels from `en.ts`, and one sentence saying the app starts in Vietnamese and where to switch (quote the Vietnamese path from `vi.ts`).
  - README Repository layout: `src/` lists `components (ui, app), i18n` next to the features.
  - README Conventions: every user-visible string goes through `t()` with keys in both `i18n/vi.ts` and `i18n/en.ts`; styling uses Tailwind tokens only (no arbitrary values; inline styles only for the dynamic geometry listed in `tests/ui/hygiene/allowlist.ts`); icons come from `components/app/icons.ts`; `make ui-lint` and `make ui-test` enforce these.
  - Operations doc: "Language and appearance" (same facts, plus: engine messages that the UI does not recognise are shown in English inside a details box); update UI paths to the English labels and note the Vietnamese equivalents once.

- [ ] **Step 2: Verify every quoted UI label exists**

```bash
cd /Users/buibatruong/Documents/Projects/frame-flow
for l in <each bold or →-path label quoted in the changed README/ops sections>; do
  rg -qF "\"$l\"" apps/desktop/src/i18n/en.ts || echo "MISSING: $l"; done
```

Expected: no `MISSING:` line. Run the same against `vi.ts` for the Vietnamese path.

- [ ] **Step 3: Commit**

```bash
git add README.md docs/phase-1-operations.md
git commit -m "docs: video studio, language switch and UI conventions"
```

---

### Task 9: `make check` and the release CI run

**Files:** none changed unless CI fails (then the failing file, with a test).

**Interfaces:** none.

- [ ] **Step 1: Full local check**

Run: `make check && pnpm --filter desktop build`
Expected: both exit 0 (`make check` does not run the UI build; release CI does).

- [ ] **Step 2: Final hygiene greps** (belt-and-braces over the tests)

```bash
find apps/desktop/src -name '*.css' | grep -v styles/index.css          # Expected: no output
rg -n "lib/ui/(Icon|Modal|ConfirmDialog|Tooltip|FieldErrors)|@/lib/format" apps/desktop/src tests/ui   # Expected: no output
rg -n "layer\(legacy\)" apps/desktop/src                                # Expected: no output
```

- [ ] **Step 3: Open the PR to `main`** — ask the owner first; push and open only on a yes.

```bash
gh pr list --head feat/ui-redesign --state open     # reuse an open PR if there is one
git push -u origin feat/ui-redesign
gh pr create --base main --head feat/ui-redesign --title "UI redesign: design system, i18n and video studio" --body-file <body>
```

The body lists the four phases, the evidence record path, and ends with the attribution line the session requires.

- [ ] **Step 4: Watch the release workflow**

Run: `gh pr checks <pr-number> --watch`
Expected: `build (windows-x64 …)` and `build (macos-arm64 …)` pass; `publish` is skipped (it runs only on tag pushes). On failure: `gh run view <run-id> --log-failed`, fix with a test, commit, push, watch again.

- [ ] **Step 5: WebView2 smoke**

```bash
gh run download <run-id> -n release-windows-x64 -D /tmp/frameflow-ci-win
gh run download <run-id> -n release-macos-arm64 -D /tmp/frameflow-ci-mac
```

Ask the owner to run the Windows portable build on a Windows 11 machine and check the Task 7 Step 6 list on Projects, Studio and Settings in vi + light and en + dark. Record the result, or "not run: no Windows machine", in the evidence record and commit it:

```bash
git add docs/*-ui-redesign-final-pass.md && git commit -m "docs: record release CI and WebView2 smoke" && git push
```

- [ ] **Step 6: Hand back** the PR link and the evidence record path to the owner for the final look (spec "Testing": the owner does a final look at the end of each phase).
