# UI Redesign Phase 1 (Foundation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the foundation that phases 2–4 use: Tailwind v4 and shadcn/ui themed to direction A on top of the legacy CSS, the token and type scales, typed `vi`/`en` i18n with guards, project primitives and icons, a data router with focus mode and the unsaved-changes guard, a restyled and translated AppShell, Settings → General, and the JASSUB build clean-up. Every existing screen keeps working on legacy CSS, and `make check` is green.

**Architecture:** One entry stylesheet (`styles/index.css`) puts every legacy stylesheet in `@layer legacy` (lowest), then Tailwind's theme and utilities layers with no preflight. Tokens map 1:1 onto today's `theme.css` variables through `@theme inline`, so light/dark keep switching through `html[data-theme]`. i18n is a small zustand store plus typed catalogues; React reads it through `useT()`, non-React code through `translate()`. The router moves to `createHashRouter`/`createMemoryRouter` with the same route tree flattened into route objects, which enables `useMatches()` (focus mode) and `useBlocker()` (guard).

**Tech Stack:** React 19.2.3, react-router 7.18.7 (data router), zustand 5.1.0, Vite 7.3.0, Tauri 2 (`@tauri-apps/api` 2.9.1), Tailwind CSS 4.3.5 via `@tailwindcss/vite` 4.3.5, shadcn/ui registry style `new-york-v4` (shadcn 4.24.1) on `radix-ui` 1.8.4, `class-variance-authority` 0.7.1, `clsx` 2.1.1, `tailwind-merge` 3.7.3, `lucide-react` 1.88.0, `sonner` 2.0.8, `tw-animate-css` 1.4.0, vitest 4.0.16 + Testing Library, ESLint 9.39.2.

**Spec:** `docs/superpowers/specs/2026-12-22-ui-redesign-design.md`
**Contract (binding names and signatures):** `docs/superpowers/plans/2026-12-22-ui-redesign-contract.md`

Paths below are relative to the repo root unless they start with `src/`, which means `apps/desktop/src/`. Run package commands from the repo root with `corepack pnpm --filter desktop …` (`pnpm` is not on PATH here). `make check` calls `pnpm`; if it is not on PATH, run the same targets through corepack: `corepack pnpm --filter desktop typecheck`, `… lint`, `… test`, plus the engine and Rust targets (`make engine-lint engine-typecheck engine-test packaging-test api-types-check rust-test`).

## Global Constraints

- Pinned exact versions (all published at least two weeks before 2026-12-22, all accept React 19 and Vite 7): `tailwindcss@4.3.5`, `@tailwindcss/vite@4.3.5` (peer `vite ^5.2 || ^6 || ^7 || ^8`), `radix-ui@1.8.4`, `class-variance-authority@0.7.1`, `clsx@2.1.1`, `tailwind-merge@3.7.3`, `lucide-react@1.88.0`, `sonner@2.0.8`, `tw-animate-css@1.4.0`. Install with `-E` (exact); never `^`/`~`. Do not upgrade anything already in `apps/desktop/package.json`.
- shadcn component sources come from the registry style `new-york-v4` as served for shadcn 4.24.1 (`https://ui.shadcn.com/r/styles/new-york-v4/<name>.json`, field `files[0].content`). Do **not** run `shadcn init`/`add`: it installs unpinned packages and rewrites CSS. Copy the file, then restyle it.
- Legacy CSS stays and is **not** deleted in P1. It lives only in `@layer legacy`. No Tailwind preflight until P4.
- Cascade order is fixed: `@layer legacy, theme, base, components, utilities;` is the first statement of `src/styles/index.css`.
- Tokens: names exactly as the contract lists (`--color-bg` … `--color-media`), values from `src/theme.css` (light and dark), through `@theme inline` so they follow `data-theme`.
- Type scale: `xs` 11px/16px, `sm` 12px/16px, `base` 13px/20px, `md` 14px/20px, `lg` 16px/24px, `xl` 20px/28px, `2xl` 24px/32px (size/line-height). No other font sizes.
- `--spacing: 4px` pinned (today `styles.css` sets `:root{font-size:14px}`). Radii `sm` 4px, `md` 6px, `lg` 8px, `xl` 12px. Control heights `h-7` 28px (sm), `h-8` 32px (md, default), `h-9` 36px (lg).
- Overlay z-index (above every legacy layer, which tops out at `.toast-viewport` 80): dialog, alert-dialog, popover, dropdown-menu, select content and tooltip all use `z-100` and stack by portal order; sonner toasts use `z-110`. (This deliberately differs from the spec's strict tooltip < popover < dialog order; see the Notes at the end.)
- Arbitrary Tailwind values (`text-[13.5px]`, `p-[7px]`, `[mask-type:x]`) are banned by lint everywhere in `src/`. Arbitrary *variants* (`data-[state=open]:`, `[&_svg]:`, `has-[…]:`) and CSS-variable shorthand (`max-h-(--radix-select-content-available-height)`) are allowed.
- No user-visible literal in any P1-written JSX: everything goes through `t()` / `translate()`. The only literal allowed text is the brand name `FrameFlow` and strings without letters (`/`, `·`, `…`, `—`).
- Default locale `vi`, stored in `localStorage["frameflow.locale"]`. Default **test** locale `en` (contract amendment). `en` copy for every string that exists today is today's English text verbatim, so existing English assertions keep passing.
- Features import icons only from `src/components/app/icons.ts`, never from `lucide-react` (lint-enforced).
- Every element rendered by `src/components/ui/*` and `src/components/app/*` carries a `data-slot` attribute (shadcn already does; project primitives add their own). The scoped base reset in `index.css` keys on it.
- No engine/API changes. No version bump. Do not touch files owned by P2/P3 beyond what a task below names (removing a stylesheet import, registering General).
- The repo owner's Codex review gate applies to every task: run `/codex:review --wait` on the task's diff before its commit is considered done, and resolve findings per `~/.claude/CODEX-REVIEW.md`.

## Review Focus

1. **A developer machine still has the old untracked `apps/desktop/public/jassub/`.** Vite would copy it into `dist` and ship the wasm twice; the build must fail loudly and say which file is duplicated (Task 1 test: duplicate fixture exits 1 naming `jassub-worker.wasm`).
2. **`cn()` silently drops a class from the custom type scale.** Stock `tailwind-merge` does not know `text-md` is a font size and would treat `text-md text-muted` as two colours and keep one (Task 3 test: `cn("text-md", "text-muted") === "text-md text-muted"`).
3. **Save fails during "Save and leave" / "Save and close".** The user must stay on the page with the dialog closed (so the page's own error shows), and the window must not be destroyed (Task 13 tests).
4. **A corrupt or unreadable stored locale** (`"fr"`, `""`, `localStorage` throwing). The app must start in `vi` and not crash (Task 5 test).
5. **Same-path navigation while dirty** (only `?panel=` / search changes) must never prompt, and a **clean** window close must still close (no `preventDefault`) once the Tauri listener is installed (Task 13 tests).

---

## File Structure

New (under `apps/desktop/`):

| Path | Responsibility |
|---|---|
| `scripts/check-dist-jassub.mjs` | CLI: fails the build unless each JASSUB wasm appears exactly once in `dist` (by SHA-256). |
| `eslint/frameflow-ui.js` | Local ESLint plugin: `no-jsx-literals`, `no-arbitrary-values`. |
| `src/styles/index.css` | The single global stylesheet: layer order, legacy imports, Tailwind layers, tokens, scales, dark variant, scoped base reset, `scrollbar-stable` utility. |
| `src/lib/utils.ts` | `cn()` with a `tailwind-merge` config that knows the custom scales. |
| `src/i18n/types.ts` | `Locale`, `Messages`, `MessageKey`, `PluralKey`, `Params`, `T`. |
| `src/i18n/vi.ts`, `src/i18n/en.ts` | Catalogues (`vi` is the source of truth). |
| `src/i18n/store.ts` | zustand locale store, storage read/write. |
| `src/i18n/index.tsx` | `LocaleProvider`, `useLocale`, `useT`, `translate`, `hasMessage`, `getLocale`, `setActiveLocale`, `translateIn`. |
| `src/i18n/format.ts` | Locale-aware formatters. |
| `src/i18n/engine.ts` | Engine error/step/diagnostic mapping. |
| `src/components/ui/*.tsx` | 19 restyled shadcn components (contract list). |
| `src/components/app/*.tsx`, `icons.ts` | Project primitives, icon map, `BrandMark`, `ThemeSwitch`, `LanguageSwitch`, `ConfirmLeaveDialog`. |
| `src/app/router.tsx` | `createAppRouter`, route objects, `RouteHandle`, `useFocusMode`, `projectChildRoutes`. |
| `src/app/useUnsavedChangesGuard.tsx` | The guard hook (`.tsx` because it returns JSX; the contract's `.ts` path cannot hold JSX — see Notes). |
| `src/features/settings/GeneralSection.tsx` | Language + appearance switches. |

Tests (new, under `tests/ui/`): `build/jassub-dist.test.ts`, `styles/stylesheet.test.ts`, `lint/frameflow-ui.test.ts`, `lib/utils.test.ts`, `lib/theme.test.ts`, `i18n/i18n.test.tsx`, `i18n/parity.test.ts`, `i18n/format.test.ts`, `i18n/engine-codes.test.ts`, `components/ui-theme.test.ts`, `components/ui-controls.test.tsx`, `components/ui-overlays.test.tsx`, `components/app-primitives.test.tsx`, `app/router.test.tsx`, `app/app-shell.test.tsx`, `app/unsaved-changes-guard.test.tsx`, `features/settings/general-section.test.tsx`, `support/render-with-locale.tsx`.

Modified: `apps/desktop/package.json`, `pnpm-lock.yaml`, `apps/desktop/vite.config.ts`, `apps/desktop/vitest.config.ts`, `apps/desktop/tsconfig.json`, `apps/desktop/eslint.config.js`, `apps/desktop/index.html`, `.gitignore`, `apps/desktop/src-tauri/capabilities/default.json`, `src/main.tsx`, `src/App.tsx`, `src/app/routes.tsx`, `src/app/AppShell.tsx`, `src/app/providers.tsx`, `src/lib/theme.ts`, `src/lib/format.ts`, `src/lib/native.ts`, `src/lib/session.ts`, `src/lib/ui/notifications.tsx`, `src/features/settings/SettingsPage.tsx`, the 15 files that import a stylesheet today (Task 2), `tests/ui/setup.ts`, `tests/ui/support/{render-app.tsx,render-with-api.tsx,fake-native.ts,notifications.test.tsx}`, `tests/ui/app/sidebar-navigation.test.tsx`, `tests/ui/features/settings/onboarding-navigation.test.tsx`, `tests/ui/features/sources/workspace-navigation.test.tsx`.

---

### Task 1: Remove the JASSUB copy step and check `dist` holds each wasm once

**Files:**
- Delete: `apps/desktop/scripts/copy-jassub.mjs`
- Create: `apps/desktop/scripts/check-dist-jassub.mjs`
- Modify: `apps/desktop/package.json:7-8,13` (drop `predev`/`prebuild`; build script), `.gitignore` (drop `apps/desktop/public/jassub/`), `apps/desktop/eslint.config.js:8` (drop `public/jassub/**` from `ignores`)
- Test: `tests/ui/build/jassub-dist.test.ts`

**Interfaces:**
- Produces: CLI `node scripts/check-dist-jassub.mjs [--dist <dir>] [--wasm <dir>]` (defaults `dist`, `node_modules/jassub/dist/wasm`, relative to `apps/desktop`). Exit 0 and print `JASSUB wasm: each file appears once in <dist>` when every `*.wasm` in the wasm dir has exactly one byte-identical file (SHA-256) anywhere under dist; otherwise exit 1 and print one line per offending file: `<name> found <n> times in <dist>: <paths…>`.

- [ ] **Step 1: Write the failing test**

```ts
// tests/ui/build/jassub-dist.test.ts
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { describe, expect, it } from "vitest";

const script = resolve(process.cwd(), "scripts/check-dist-jassub.mjs");
function fixture(copies: Record<string, number>) {
  const root = mkdtempSync(join(tmpdir(), "jassub-"));
  const wasm = join(root, "wasm"); const dist = join(root, "dist");
  mkdirSync(wasm); mkdirSync(join(dist, "assets"), { recursive: true }); mkdirSync(join(dist, "jassub"));
  for (const [name, n] of Object.entries(copies)) {
    const bytes = Buffer.from(`${name}-${Math.random()}`);
    writeFileSync(join(wasm, name), bytes);
    for (let i = 0; i < n; i++) writeFileSync(join(dist, i === 0 ? "assets" : "jassub", `${i}-${name}`), bytes);
  }
  return spawnSync(process.execPath, [script, "--dist", dist, "--wasm", wasm], { encoding: "utf8" });
}

describe("check-dist-jassub", () => {
  it("passes when each wasm is shipped once, whatever its hashed name", () => {
    const r = fixture({ "jassub-worker.wasm": 1, "jassub-worker-modern.wasm": 1 });
    expect(r.status).toBe(0);
  });
  it("fails and names the file shipped twice (stale public/jassub)", () => {
    const r = fixture({ "jassub-worker.wasm": 2, "jassub-worker-modern.wasm": 1 });
    expect(r.status).toBe(1);
    expect(r.stdout + r.stderr).toMatch(/jassub-worker\.wasm found 2 times/);
  });
  it("fails when a wasm is missing from dist", () => {
    const r = fixture({ "jassub-worker.wasm": 0, "jassub-worker-modern.wasm": 1 });
    expect(r.status).toBe(1);
    expect(r.stdout + r.stderr).toMatch(/jassub-worker\.wasm found 0 times/);
  });
});
```

- [ ] **Step 2: Run it and see it fail**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/build/jassub-dist.test.ts`
Expected: FAIL (script missing, exit status not 0/1 as expected).

- [ ] **Step 3: Implement `scripts/check-dist-jassub.mjs`**

Plain Node ESM, no dependencies: parse the two flags, hash every `*.wasm` in the wasm dir with `node:crypto` SHA-256, walk dist recursively hashing every file whose size equals one of the source sizes, count matches per source file, print and set `process.exitCode`.

- [ ] **Step 4: Wire it into the build and remove the copy step**

`package.json` scripts: delete `predev` and `prebuild`; `"build": "tsc --noEmit && vite build && node scripts/check-dist-jassub.mjs"`. Delete `scripts/copy-jassub.mjs`. Remove `apps/desktop/public/jassub/` from `.gitignore` and `public/jassub/**` from the ESLint `ignores`. Delete the local untracked directory: `rm -rf apps/desktop/public/jassub`. `src/features/editor/preview/SubtitleLayer.tsx:4-8` already bundles worker and wasm through `?url`; no source change.

- [ ] **Step 5: Run the test and a real build**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/build/jassub-dist.test.ts` → PASS.
Run: `corepack pnpm --filter desktop build` → ends with `JASSUB wasm: each file appears once in dist`; `ls apps/desktop/dist` has no `jassub/`.

- [ ] **Step 6: Commit**

```bash
git add -A apps/desktop/scripts apps/desktop/package.json apps/desktop/eslint.config.js .gitignore tests/ui/build
git commit -m "build: drop the duplicate JASSUB copy and check dist ships each wasm once"
```

---

### Task 2: Tailwind v4, the entry stylesheet and the token scales

**Files:**
- Create: `src/styles/index.css`
- Modify: `apps/desktop/package.json` (deps), `pnpm-lock.yaml`, `apps/desktop/vite.config.ts`, `apps/desktop/vitest.config.ts:10` (dedupe), `apps/desktop/tsconfig.json:8` (paths), `src/main.tsx:3-8`
- Modify (delete one `import "….css"` line each, nothing else): `src/app/AppShell.tsx:11-12`, `src/features/settings/{ProvidersSection.tsx:12,AIConnectionsSection.tsx:12,WorkflowSection.tsx:11}`, `src/features/projects/ProjectsPage.tsx:16`, `src/features/ai/{AIRunPanel.tsx:14,ApprovalPage.tsx:12}`, `src/features/sources/{ExtractionSetupPage.tsx:24,SourceLayout.tsx:10,SourceLogsPage.tsx:9,VideoSetupPage.tsx:29-30,SourceCard.tsx:32,LibraryPage.tsx:18}`, `src/features/editor/EditorPage.tsx:24-25`, `src/lib/ui/notifications.tsx:3`
- Test: `tests/ui/styles/stylesheet.test.ts`

**Interfaces:**
- Produces: `src/styles/index.css` (the only stylesheet imported anywhere); Tailwind theme tokens per the contract plus `--color-accent-border-strong`, `--color-black`, `--color-white` and `--shadow-sm|md|lg`; utility `scrollbar-stable`; `dark:` variant on `[data-theme=dark]`.

- [ ] **Step 1: Install**

```bash
corepack pnpm --filter desktop add -E tailwindcss@4.3.5 @tailwindcss/vite@4.3.5 tw-animate-css@1.4.0
```

`vite.config.ts`: `plugins: [tailwindcss(), react()]` (`import tailwindcss from "@tailwindcss/vite"`). `vitest.config.ts`: add `"tailwindcss"` to `resolve.dedupe` (tests live outside the package; dedupe is how they already resolve `react-router`). `tsconfig.json` paths: add `"tailwindcss": ["node_modules/tailwindcss"]`.

- [ ] **Step 2: Write the failing test**

```ts
// tests/ui/styles/stylesheet.test.ts
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { compile } from "tailwindcss";
import { describe, expect, it } from "vitest";

const desktop = process.cwd();
const entry = resolve(desktop, "src/styles/index.css");
const LEGACY_ORDER = ["../theme.css", "../styles.css", "../app.css", "../features/sources/library-repair.css",
  "../app/compact-shell.css", "../app/workspace-settings.css", "../features/sources/workspace-repair.css",
  "../features/sources/extraction-logs.css", "../features/sources/video-setup.css",
  "../features/editor/editor-inspectors.css", "../features/ai/ai-run.css", "../app/ui.css"];

/** Bare CSS ids resolve through the package's `exports` (`style` condition); tw-animate-css exports nothing else. */
function resolveCss(id: string): string {
  const [pkg, ...rest] = id.split("/");
  const dir = join(desktop, "node_modules", pkg);
  const sub = rest.length ? `./${rest.join("/")}` : ".";
  const exp = JSON.parse(readFileSync(join(dir, "package.json"), "utf8")).exports?.[sub];
  return join(dir, typeof exp === "string" ? exp : exp?.style ?? sub);
}
async function build(candidates: string[]) {
  const c = await compile(readFileSync(entry, "utf8"), {
    base: dirname(entry),
    loadStylesheet: async (id: string, base: string) => {
      const path = id.startsWith(".") ? resolve(base, id) : resolveCss(id);
      return { path, base: dirname(path), content: readFileSync(path, "utf8") };
    },
  });
  return c.build(candidates);
}

describe("entry stylesheet", () => {
  it("declares the layer order first and imports every legacy sheet into layer(legacy) in today's cascade order", () => {
    const src = readFileSync(entry, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").trim();
    expect(src.startsWith("@layer legacy, theme, base, components, utilities;")).toBe(true);
    const imports = [...src.matchAll(/@import "([^"]+)" layer\(legacy\);/g)].map((m) => m[1]);
    expect(imports).toEqual(LEGACY_ORDER);
    expect(src).not.toMatch(/preflight/);
  });
  it("is the only stylesheet any module imports", () => {
    const offenders: string[] = [];
    const walk = (d: string) => readdirSync(d).forEach((f) => {
      const p = join(d, f);
      if (statSync(p).isDirectory()) walk(p);
      else if (/\.(ts|tsx)$/.test(p) && /^\s*import\s+["'][^"']+\.css["']/m.test(readFileSync(p, "utf8"))) offenders.push(p);
    });
    walk(resolve(desktop, "src"));
    expect(offenders.map((p) => p.replace(desktop + "/", ""))).toEqual(["src/main.tsx"]);
    expect(readFileSync(resolve(desktop, "src/main.tsx"), "utf8")).toMatch(/import "\.\/styles\/index\.css";/);
  });
  it("generates the direction-A scales and nothing from the stock palette", async () => {
    const css = await build(["text-base", "text-md", "h-8", "p-1", "rounded-md", "bg-surface", "dark:bg-surface", "bg-red-500", "text-3xl", "scrollbar-stable", "z-100", "z-110"]);
    expect(css).toMatch(/--text-base:\s*13px/);
    expect(css).toMatch(/--text-md:\s*14px/);
    expect(css).toMatch(/--spacing:\s*4px/);
    expect(css).toMatch(/--radius-md:\s*6px/);
    expect(css).toMatch(/\.bg-surface\s*\{\s*background-color:\s*var\(--surface\)/);
    expect(css).toMatch(/\[data-theme=dark\]/);
    expect(css).not.toMatch(/\.bg-red-500/);
    expect(css).not.toMatch(/\.text-3xl/);
    expect(css).toMatch(/scrollbar-gutter:\s*stable/);
    // Preflight's opening selector list. Legacy CSS has `::backdrop` (styles.css) and `::file-selector-button`
    // (app/ui.css:222) separately, but never this list, so it only matches when preflight is present.
    expect(css).not.toMatch(/\*,\s*::after,\s*::before,\s*::backdrop,\s*::file-selector-button\s*\{/);
    expect(css).toMatch(/\.z-100\s*\{\s*z-index:\s*100/);
    expect(css).toMatch(/\.z-110\s*\{\s*z-index:\s*110/);
    expect(css).toMatch(/\.h-8\s*\{\s*height:\s*calc\(var\(--spacing\)\s*\*\s*8\)/);
    expect(css).toMatch(/@layer legacy\s*\{[\s\S]*\.app-shell/);
  });
});
```

- [ ] **Step 3: Run it and see it fail**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/styles/stylesheet.test.ts`
Expected: FAIL (`src/styles/index.css` missing).

- [ ] **Step 4: Write `src/styles/index.css`**

In this order:
1. `@layer legacy, theme, base, components, utilities;`
2. The twelve `@import "<path>" layer(legacy);` lines in `LEGACY_ORDER`. This is today's effective cascade order (CSS is concatenated in module-import order from `main.tsx`; per-screen sheets land between `app.css` and `ui.css`, which `main.tsx:7` imports last on purpose). Keeping the order inside one layer keeps every legacy rule's relative precedence.
3. `@import "tailwindcss/theme.css" layer(theme);` and `@import "tailwindcss/utilities.css" layer(utilities);` then `@import "tw-animate-css";`.
4. `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));`
5. `@theme { … }`: reset `--color-*: initial; --text-*: initial; --radius-*: initial; --shadow-*: initial;` then `--spacing: 4px;`, `--font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;` (today's stack, styles.css:2), the seven `--text-*` sizes with `--text-*--line-height` from Global Constraints, the four radii, `--color-black: #000; --color-white: #fff;`.
6. `@theme inline { … }`: every contract colour token as `var(<legacy name>)` — `--color-bg: var(--bg)`, `--color-surface: var(--surface)`, … `--color-on-accent: var(--on-accent)`, the status triples (`--color-ok-bg: var(--ok-bg)` etc.), `--color-accent-border-strong: var(--accent-border-strong)`, `--color-media: var(--media-bg)`; shadows `--shadow-sm: 0 1px 2px rgb(var(--shadow-rgb) / 0.06)`, `--shadow-md: 0 4px 12px rgb(var(--shadow-rgb) / 0.10)`, `--shadow-lg: 0 12px 32px rgb(var(--shadow-rgb) / 0.16)`. Light/dark values stay in `theme.css`, so nothing is duplicated.
7. `@utility scrollbar-stable { scrollbar-gutter: stable; }`
8. `@layer base` scoped reset (beats legacy element rules such as `button{border:0}`, `h1{font-size:32px}`, `main{max-width:1300px}` without touching legacy screens):
   ```css
   @layer base {
     :where([data-slot]) { box-sizing: border-box; margin: 0; padding: 0; border: 0 solid; font: inherit; letter-spacing: inherit; color: inherit; }
     :where(button, input, textarea, select)[data-slot] { background-color: transparent; border-radius: 0; }
   }
   ```
9. A comment recording the overlay z-index scale (`z-100` overlays, `z-110` toasts, legacy ≤ 80).

`main.tsx`: delete the four CSS imports (lines 3–5 and 8, plus the comment on line 7) and add one `import "./styles/index.css";` in their place. Keep `import App from "./App";` (line 6), `initTheme()` and the render. Delete the stylesheet import line in each file listed under **Files**.

Note: rem-based Tailwind defaults that remain (breakpoints, `--container-*`) resolve against the 14px root until P4; P1 code uses no responsive variants or `max-w-<size>` containers.

- [ ] **Step 5: Run the test, then the whole suite and a build**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/styles/stylesheet.test.ts` → PASS.
Run: `corepack pnpm --filter desktop test` → all existing tests PASS (they never loaded CSS).
Run: `corepack pnpm --filter desktop build` → PASS; one CSS asset in `dist/assets`.
Run: `corepack pnpm --filter desktop dev`, open `http://127.0.0.1:1420/?theme=light` and `?theme=dark`: Projects, Settings, Presets look exactly as before (legacy precedence unchanged).

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/package.json pnpm-lock.yaml apps/desktop/vite.config.ts apps/desktop/vitest.config.ts apps/desktop/tsconfig.json apps/desktop/src tests/ui/styles
git commit -m "feat(ui): Tailwind v4 entry stylesheet with legacy CSS in a cascade layer and direction-A tokens"
```

---

### Task 3: `cn()` and the ESLint guards

**Files:**
- Create: `src/lib/utils.ts`, `apps/desktop/eslint/frameflow-ui.js`, `apps/desktop/eslint/frameflow-ui.d.ts`
- Modify: `apps/desktop/eslint.config.js`, `apps/desktop/package.json` (deps), `pnpm-lock.yaml`, `apps/desktop/vitest.config.ts` (dedupe `eslint`), `apps/desktop/tsconfig.json` (paths `eslint`)
- Test: `tests/ui/lib/utils.test.ts`, `tests/ui/lint/frameflow-ui.test.ts`

**Interfaces:**
- Produces: `cn(...inputs: ClassValue[]): string` (contract). Plugin default export `{ rules: { "no-jsx-literals", "no-arbitrary-values" } }` registered as `frameflow`. Exported from `eslint.config.js`: `LEGACY_UNTRANSLATED: string[]` (files still allowed to hold JSX literals; each later phase removes the files it migrates; P4 empties it).

- [ ] **Step 1: Install**

```bash
corepack pnpm --filter desktop add -E clsx@2.1.1 tailwind-merge@3.7.3 class-variance-authority@0.7.1
```

Tests live under the repo-root `tests/ui`, which resolves bare imports from the root `node_modules`; `eslint` and `typescript-eslint` are installed only in `apps/desktop/node_modules` (the same reason `react-router` and `zustand` already have path entries). So:
- add `"eslint"` and `"typescript-eslint"` to vitest `resolve.dedupe`;
- add `"eslint": ["node_modules/eslint"]` and `"typescript-eslint": ["node_modules/typescript-eslint"]` to `apps/desktop/tsconfig.json` `paths`;
- create `apps/desktop/eslint/frameflow-ui.d.ts`, so importing the JS plugin from a test does not fail with TS7016 (tsconfig has no `allowJs`):

```ts
// apps/desktop/eslint/frameflow-ui.d.ts
import type { Rule } from "eslint";
declare const plugin: { rules: Record<"no-jsx-literals" | "no-arbitrary-values", Rule.RuleModule> };
export default plugin;
```

Step 7 runs `corepack pnpm --filter desktop typecheck` as well as the tests, so a missing path or declaration fails there.

- [ ] **Step 2: Write the failing tests**

```ts
// tests/ui/lib/utils.test.ts
import { expect, it } from "vitest";
import { cn } from "@/lib/utils";
it("keeps a custom-scale font size next to a colour", () => expect(cn("text-md", "text-muted")).toBe("text-md text-muted"));
it("resolves conflicts inside the custom type scale", () => expect(cn("text-sm", "text-md")).toBe("text-md"));
it("resolves radius and height conflicts", () => { expect(cn("rounded-md", "rounded-lg")).toBe("rounded-lg"); expect(cn("h-8", "h-7")).toBe("h-7"); });
it("drops falsy inputs", () => expect(cn("a", false && "b", undefined, "c")).toBe("a c"));
```

```ts
// tests/ui/lint/frameflow-ui.test.ts
import { RuleTester } from "eslint";
import tseslint from "typescript-eslint";
import { describe, it } from "vitest";
import plugin from "../../../apps/desktop/eslint/frameflow-ui.js";

RuleTester.describe = describe; RuleTester.it = it; RuleTester.itOnly = it.only;
const tester = new RuleTester({ languageOptions: { parser: tseslint.parser, parserOptions: { ecmaFeatures: { jsx: true } } } });

tester.run("no-jsx-literals", plugin.rules["no-jsx-literals"], {
  valid: [
    "<p>{t('nav.projects')}</p>", "<span>/</span>", "<span> · </span>", "<b>FrameFlow</b>",
    "<IconButton label=\"common.save\" />", "<div className=\"flex gap-2\" />", "<a href=\"/x\" />",
  ],
  invalid: [
    { code: "<p>Projects</p>", errors: 1 },
    { code: "<p>Dự án</p>", errors: 1 },
    { code: "<p>{'Save'}</p>", errors: 1 },
    { code: "<p>{`Save ${n}`}</p>", errors: 1 },
    { code: "<button aria-label=\"Close\" />", errors: 1 },
    { code: "<input placeholder={\"Search\"} />", errors: 1 },
    { code: "<Field label=\"Name\" />", errors: 1 },
  ],
});

tester.run("no-arbitrary-values", plugin.rules["no-arbitrary-values"], {
  valid: [
    "<p className=\"text-base p-2 data-[state=open]:bg-surface [&_svg]:size-4\" />",
    "<p className=\"max-h-(--radix-select-content-available-height)\" />",
    "cn('group-has-[.x]:hidden', ok && 'h-8')", "cva('h-8', { variants: { size: { sm: 'h-7' } } })",
    "const label = 'text-[13px]'", // not a class context
  ],
  invalid: [
    { code: "<p className=\"text-[13.5px]\" />", errors: 1 },
    { code: "<p className={`p-[7px] ${x}`} />", errors: 1 },
    { code: "cn('hover:w-[calc(100%-2px)]')", errors: 1 },
    { code: "cva('h-8', { variants: { v: { a: 'top-[50%]' } } })", errors: 1 },
    { code: "<p className=\"[mask-type:luminance]\" />", errors: 1 },
  ],
});
```

- [ ] **Step 3: Run and see them fail**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/lib/utils.test.ts ../../tests/ui/lint/frameflow-ui.test.ts`
Expected: FAIL (modules missing).

- [ ] **Step 4: Implement `src/lib/utils.ts`**

`cn = (...inputs) => twMerge(clsx(inputs))` where `twMerge = extendTailwindMerge({ extend: { theme: { text: ["xs", "sm", "base", "md", "lg", "xl", "2xl"], radius: ["sm", "md", "lg", "xl"], shadow: ["sm", "md", "lg"] } } })`. Also export the colour token names as a `theme.color` extension so `text-muted`, `text-text-strong` etc. classify as colours.

- [ ] **Step 5: Implement `eslint/frameflow-ui.js`**

`no-jsx-literals` (options `[{ allow?: string[] }]`, default allow `["FrameFlow"]`). A string "has text" when it matches `/\p{L}/u` and its trim is not in `allow`. Report:
- `JSXText` with text;
- a `Literal` string or `TemplateLiteral` (any quasi with text) that is the `expression` of a `JSXExpressionContainer` whose parent is a `JSXElement`/`JSXFragment`;
- a `JSXAttribute` named one of `aria-label, aria-description, aria-placeholder, aria-roledescription, aria-valuetext, title, placeholder, alt, label, description, help, error, tooltip` whose value is a string `Literal` (directly or in a container) with text, unless it is a message key (`/^[a-z][A-Za-z0-9]*(\.[A-Za-z0-9_]+)+$/`).

`no-arbitrary-values`: visit string `Literal`s and `TemplateElement`s that are inside a `JSXAttribute` named `className`, or inside the arguments of a call whose callee is `cn`, `cva` or `clsx` (any depth). Split on whitespace; for each token take the utility part = the text after the last `:` that sits at bracket depth 0, strip a leading/trailing `!`; report the token when the utility matches `/(^|-)\[/`. Message: `Arbitrary Tailwind value "{token}": use a theme token or add one to src/styles/index.css`.

- [ ] **Step 6: Wire the config**

`eslint.config.js`:
- import the plugin; `export const LEGACY_UNTRANSLATED = [ …57 paths below… ]`;
- block `{ files: ["src/**/*.{ts,tsx}"], plugins: { frameflow }, rules: { "frameflow/no-arbitrary-values": "error" } }`;
- block `{ files: ["src/**/*.tsx"], ignores: LEGACY_UNTRANSLATED, rules: { "frameflow/no-jsx-literals": "error" } }`;
- block `{ files: ["src/**/*.{ts,tsx}"], ignores: ["src/components/**"], rules: { "no-restricted-imports": ["error", { paths: [{ name: "lucide-react", message: "Import icons from @/components/app/icons." }] }] } }`.

`LEGACY_UNTRANSLATED` (today's files with JSX literals; generated with the rule above, all under `src/`): `app/AppShell.tsx`, `app/SidecarGate.tsx`, `app/routes.tsx`, `features/ai/{AIRunChanges,AIRunPanel,ApprovalPage,ReviewGuidance}.tsx`, `features/diagnostics/{DiagnosticsPage,ModelsDirSetting}.tsx`, `features/editor/{ApproximationNotice,AudioInspector,EditorPage,OverlayInspector,SubtitleInspector,SubtitleTimeline}.tsx`, `features/editor/preview/{SubtitleLayer,VideoCanvas}.tsx`, `features/jobs/{BatchReviewPage,JobActions,RetryDialog}.tsx`, `features/presets/{GlossaryEditor,PresetAssetField,PresetEditor,PresetsPage}.tsx`, `features/projects/{CreateProjectDialog,DeleteWorkspaceButton,ProjectRoute,ProjectsPage}.tsx`, `features/settings/{AIConnectionsSection,AboutSection,ModelOnboarding,ModelsSection,PendingChargesSection,ProvidersSection,SettingsPage,SourceCredentialsSection,ToolsSection,WorkflowSection}.tsx`, `features/sources/{AIChosenSettings,BatchIntakePage,BatchSources,ExtractionSetupPage,LibraryPage,PipelineStartDialog,SourceCard,SourceLayout,SourceLogsPage,VideoSetupPage,VoiceEngineField,WorkflowModePicker}.tsx`, `lib/ui/{ErrorBanner,FramePicker,JobProgress,Modal,Pagination,WorkspaceIllustration,notifications}.tsx`. Write them expanded, one per line. If `corepack pnpm --filter desktop lint` then flags another legacy file (the final rule also checks `label`/`help`/template children), add it to the list; never add a file under `src/components/`, `src/i18n/` or a file this plan creates.

Tasks 9, 11 and 12 remove `lib/ui/notifications.tsx`, `app/routes.tsx` and `app/AppShell.tsx` from the list when they translate them.

- [ ] **Step 7: Run tests and lint**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/lib/utils.test.ts ../../tests/ui/lint/frameflow-ui.test.ts` → PASS.
Run: `corepack pnpm --filter desktop lint` → no errors.
Run: `corepack pnpm --filter desktop typecheck` → PASS (covers `tests/ui/lint/frameflow-ui.test.ts` importing `typescript-eslint` and the JS plugin).

- [ ] **Step 8: Commit**

```bash
git add apps/desktop/eslint apps/desktop/eslint.config.js apps/desktop/src/lib/utils.ts apps/desktop/package.json pnpm-lock.yaml apps/desktop/vitest.config.ts apps/desktop/tsconfig.json tests/ui/lib/utils.test.ts tests/ui/lint
git commit -m "feat(ui): cn() aware of the custom scales; lint bans JSX literals and arbitrary Tailwind values"
```

---

### Task 4: `lib/theme.ts` always writes the resolved theme

**Files:**
- Modify: `src/lib/theme.ts`, `tests/ui/setup.ts` (matchMedia polyfill + theme/lang cleanup), `tests/ui/features/settings/onboarding-navigation.test.tsx:109`
- Test: `tests/ui/lib/theme.test.ts`

**Interfaces:**
- Produces: `type ResolvedTheme = "light" | "dark"`; `resolveTheme(choice: ThemeChoice, systemDark: boolean): ResolvedTheme`; `applyTheme(choice: ThemeChoice, root?: HTMLElement): void` (always sets `root.dataset.theme` to the resolved value); `initTheme(): () => void` (applies, then listens to `matchMedia("(prefers-color-scheme: dark)")` `change` and re-applies while the choice is `system`; returns the unsubscribe). `useTheme`, `ThemeChoice`, `frameflow.theme` unchanged.

- [ ] **Step 1: Add the matchMedia polyfill to `tests/ui/setup.ts`**

Only when `window.matchMedia` is undefined: return `{ matches: false, media, onchange: null, addEventListener, removeEventListener, addListener, removeListener, dispatchEvent }` with no-op listeners. In `afterEach`, also `delete document.documentElement.dataset.theme` and `document.documentElement.removeAttribute("lang")`.

- [ ] **Step 2: Write the failing test**

```ts
// tests/ui/lib/theme.test.ts
import { afterEach, expect, it, vi } from "vitest";
import { applyTheme, initTheme, resolveTheme, useTheme } from "@/lib/theme";

function fakeMedia(dark: boolean) {
  const listeners: ((e: { matches: boolean }) => void)[] = [];
  const mql = { matches: dark, addEventListener: (_: string, l: (e: { matches: boolean }) => void) => listeners.push(l), removeEventListener: vi.fn() };
  vi.spyOn(window, "matchMedia").mockReturnValue(mql as never);
  return { flip(next: boolean) { mql.matches = next; listeners.forEach((l) => l({ matches: next })); }, mql };
}
afterEach(() => useTheme.setState({ choice: "system" }));

it.each([["system", false, "light"], ["system", true, "dark"], ["light", true, "light"], ["dark", false, "dark"]] as const)(
  "resolveTheme(%s, systemDark=%s) is %s", (choice, dark, out) => expect(resolveTheme(choice, dark)).toBe(out));

it("writes the resolved theme for system instead of removing the attribute", () => {
  fakeMedia(true);
  applyTheme("system");
  expect(document.documentElement.dataset.theme).toBe("dark");
});

it("follows the OS while the choice is system, and stops following after an explicit choice", () => {
  const media = fakeMedia(false);
  const stop = initTheme();
  expect(document.documentElement.dataset.theme).toBe("light");
  media.flip(true);
  expect(document.documentElement.dataset.theme).toBe("dark");
  useTheme.getState().setChoice("light");
  media.flip(true);
  expect(document.documentElement.dataset.theme).toBe("light");
  stop();
  expect(media.mql.removeEventListener).toHaveBeenCalled();
});
```

- [ ] **Step 3: Run it and see it fail**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/lib/theme.test.ts` → FAIL (`resolveTheme` not exported).

- [ ] **Step 4: Implement** the interfaces above in `src/lib/theme.ts`. Keep the `theme-switching` class toggle and the dev `?theme=` override. Read the OS preference with `window.matchMedia?.("(prefers-color-scheme: dark)")?.matches ?? false`.

- [ ] **Step 5: Update the existing assertion**

`onboarding-navigation.test.tsx:109`: "Match system" now gives `expect(document.documentElement.dataset.theme).toBe("light")` (the polyfill reports a light OS).

- [ ] **Step 6: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/lib/theme.test.ts ../../tests/ui/features/settings/onboarding-navigation.test.tsx` → PASS.

- [ ] **Step 7: Commit**

```bash
git add apps/desktop/src/lib/theme.ts tests/ui/setup.ts tests/ui/lib/theme.test.ts tests/ui/features/settings/onboarding-navigation.test.tsx
git commit -m "feat(ui): theme always writes the resolved data-theme and follows the OS in system mode"
```

---

### Task 5: The i18n core

**Files:**
- Create: `src/i18n/types.ts`, `src/i18n/vi.ts`, `src/i18n/en.ts`, `src/i18n/store.ts`, `src/i18n/index.tsx`, `tests/ui/support/render-with-locale.tsx`
- Modify: `src/app/providers.tsx` (`AppProvidersProps.locale`, wrap in `LocaleProvider`), `apps/desktop/index.html` (`lang="vi"`), `tests/ui/setup.ts` (default test locale), `tests/ui/support/render-app.tsx` (`locale` option)
- Test: `tests/ui/i18n/i18n.test.tsx`, `tests/ui/i18n/parity.test.ts`

**Interfaces:**
- Produces (contract): `Locale = "vi" | "en"`; `Messages` (deep string shape of `typeof vi`, plural nodes stay `{ one: string; other: string }`); `MessageKey` (dotted paths to string leaves); `vi` (`as const`); `en` (`satisfies Messages`); `LocaleProvider({ initialLocale?: Locale; children })`; `useLocale(): { locale: Locale; setLocale(l: Locale): void }`; `useT(): T`; `translate(key: MessageKey, params?: Params): string`; `renderApp({ …, locale?: Locale })` default `"en"`; `renderWithLocale(ui: ReactElement, opts?: { locale?: Locale }): RenderResult & { user: UserEvent }`.
- Produces (added by P1, used by P2/P3): `type Params = Record<string, string | number>`; `type PluralKey` (dotted paths to `{ one, other }` nodes); `type T = ((key: MessageKey, params?: Params) => string) & { plural(key: PluralKey, count: number, params?: Params): string }`; `hasMessage(key: string): key is MessageKey`; `getLocale(): Locale`; `setActiveLocale(locale: Locale, opts?: { persist?: boolean }): void`; `translateIn(locale: Locale, key: MessageKey, params?: Params): string`; `readStoredLocale(): Locale`; `LOCALE_STORAGE_KEY = "frameflow.locale"`; `AppProvidersProps.locale?: Locale`.

Semantics:
- `store.ts`: zustand store `{ locale }`, initial value `readStoredLocale()` (`"vi"` unless storage holds exactly `"vi"` or `"en"`; any throw → `"vi"`). `setActiveLocale(l, { persist })` sets the store and, when `persist`, writes storage (a throw is swallowed).
- `LocaleProvider`: when `initialLocale` is given, sets it (not persisted) inside a `useState` initializer so the first paint is already in that locale. An effect keeps `document.documentElement.lang` equal to the store's locale. `useLocale().setLocale` persists.
- `useT()` subscribes to the store and returns a memoised `T` for the current locale. `translate()` reads `getLocale()` at call time (non-React: `lib/native.ts`, `lib/session.ts`, stores, toasts).
- Interpolation replaces `{name}` with `String(params.name)`; a missing param leaves `{name}` in place. A key that does not resolve to a string returns the key itself. `plural` picks `entry[new Intl.PluralRules(locale).select(count)] ?? entry.other` and adds `count` (formatted with `Intl.NumberFormat(locale)`) to params.

Catalogue layout (P1 creates every top-level namespace from the contract, adds `shell`, and fills the parts P1 uses; other phases append under their own namespaces):

| Namespace | P1 keys |
|---|---|
| `common` | `save, cancel, close, discard, retry, back, more, loading, details, dismissNotification, notifications, chooseProjectFolder, videoFiles`; `leave.{title, description, closeDescription, saveAndLeave, saveAndClose, discard, discardAndClose, stay, saving}` |
| `nav` | `main, projects, presets, settings, recents, downloading, rendering, collapseSidebar, expandSidebar, collapseMenu, expandMenu` (`{label}` param), `home`, `settingsSections.{general, providers, workflow, aiConnections, cookies, tools, models, pending, about}` |
| `shell` | `breadcrumb, workspace, project, batch, video, backToProject, backToWorkspace, appearance, themeSystem, themeLight, themeDark, liveUpdates` (`{status}`), `engine.{connected, starting, updateNeeded, shuttingDown, unavailable, reconnecting ({attempt}/{max}), restarting ({attempt}/{max}), recoveryOptions, versionMismatch ({expected},{actual}), openDiagnostics}`, `routeError.{title, body, back}`, `notFound.{eyebrow, title, body}`, `version` |
| `settings` | `general.{title, language, languageHelp, appearance, appearanceHelp}`, `languages.{vi, en}` (endonyms in both catalogues: `Tiếng Việt`, `English`) |
| `projects`, `library`, `batch`, `presets`, `diagnostics`, `studio` | empty objects `{}` except `diagnostics.codes` (Task 7) |
| `errors`, `jobs`, `steps` | filled by Task 7 |

`en` copy = today's English text verbatim (`AppShell.tsx:15-137`, `routes.tsx:29-39,101`, `notifications.tsx:20-22`, `native.ts:9`). Fixed `vi` copy used by tests: `nav.projects` "Dự án", `nav.settings` "Cài đặt", `nav.collapseSidebar` "Thu gọn thanh bên", `settings.general.language` "Ngôn ngữ", `common.leave.saveAndLeave` "Lưu và rời đi", `common.leave.discard` "Bỏ thay đổi", `common.leave.stay` "Ở lại", `common.leave.title` "Có thay đổi chưa lưu". `en` for the leave dialog: "Unsaved changes", "Save and leave", "Save and close", "Discard", "Discard and close", "Stay".

- [ ] **Step 1: Write the failing tests**

```tsx
// tests/ui/i18n/i18n.test.tsx
import { act, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi as mock } from "vitest";
import { LocaleProvider, getLocale, hasMessage, readStoredLocale, setActiveLocale, translate, useLocale, useT } from "@/i18n";

function Probe() {
  const t = useT(); const { setLocale } = useLocale();
  return <><h1>{t("nav.projects")}</h1><button type="button" onClick={() => setLocale("vi")}>{t("settings.languages.vi")}</button></>;
}
beforeEach(() => localStorage.clear());

it("defaults to vi and ignores corrupt or unreadable storage", () => {
  expect(readStoredLocale()).toBe("vi");
  localStorage.setItem("frameflow.locale", "fr"); expect(readStoredLocale()).toBe("vi");
  localStorage.setItem("frameflow.locale", "en"); expect(readStoredLocale()).toBe("en");
  mock.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
  expect(readStoredLocale()).toBe("vi");
});
it("renders in the provider's initial locale, switches without a restart, persists and syncs <html lang>", async () => {
  render(<LocaleProvider initialLocale="en"><Probe /></LocaleProvider>);
  expect(screen.getByRole("heading")).toHaveTextContent("Projects");
  expect(document.documentElement.lang).toBe("en");
  await act(async () => screen.getByRole("button").click());
  expect(screen.getByRole("heading")).toHaveTextContent("Dự án");
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(document.documentElement.lang).toBe("vi");
});
it("translate() outside React follows the store; params interpolate; missing params stay visible", () => {
  setActiveLocale("en");
  expect(getLocale()).toBe("en");
  expect(translate("nav.collapseMenu", { label: "Projects" })).toBe("Collapse Projects menu");
  expect(translate("nav.collapseMenu")).toContain("{label}");
  expect(hasMessage("nav.projects")).toBe(true);
  expect(hasMessage("nav.nope")).toBe(false);
});
```

```ts
// tests/ui/i18n/parity.test.ts
import { expect, it } from "vitest";
import { vi } from "@/i18n/vi";
import { en } from "@/i18n/en";

type Node = string | { [k: string]: Node };
function leaves(node: Node, prefix = ""): [string, string][] {
  if (typeof node === "string") return [[prefix, node]];
  return Object.entries(node).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k));
}
const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

it("vi and en have identical key sets", () => {
  expect(leaves(en as Node).map(([k]) => k).sort()).toEqual(leaves(vi as Node).map(([k]) => k).sort());
});
it("no message is empty", () => {
  for (const [key, value] of [...leaves(vi as Node), ...leaves(en as Node)]) expect(value.trim(), key).not.toBe("");
});
it("both locales use the same {placeholders} per key", () => {
  const enMap = new Map(leaves(en as Node));
  for (const [key, value] of leaves(vi as Node)) expect(placeholders(enMap.get(key)!), key).toEqual(placeholders(value));
});
```

- [ ] **Step 2: Run and see them fail**

Run: `corepack pnpm --filter desktop exec vitest run ../../tests/ui/i18n` → FAIL (module `@/i18n` missing).

- [ ] **Step 3: Implement** `types.ts`, `vi.ts`, `en.ts`, `store.ts`, `index.tsx` per the semantics above.

- [ ] **Step 4: Wire providers and test helpers**

- `providers.tsx`: `AppProvidersProps` gains `locale?: Locale`; `AppProviders` renders `<LocaleProvider initialLocale={props.locale}>` around `BridgeProvider`.
- `index.html`: `<html lang="vi">`.
- `tests/ui/setup.ts`: `beforeEach(() => setActiveLocale("en"))`.
- `render-app.tsx`: `RenderAppOptions.locale?: Locale`; pass `locale={opts.locale ?? "en"}` to `AppProviders`.
- `render-with-locale.tsx`: `renderWithLocale(ui, { locale = "en" } = {})` → `render(<LocaleProvider initialLocale={locale}>{ui}</LocaleProvider>)` plus `userEvent.setup()`.

- [ ] **Step 5: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/i18n` → PASS; `corepack pnpm --filter desktop typecheck` → PASS; `corepack pnpm --filter desktop test` → PASS.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/i18n apps/desktop/src/app/providers.tsx apps/desktop/index.html tests/ui/i18n tests/ui/setup.ts tests/ui/support
git commit -m "feat(i18n): typed vi/en catalogues, locale store, useT/translate and parity test"
```

---

### Task 6: Locale-aware formatters

**Files:**
- Create: `src/i18n/format.ts`
- Modify: `src/lib/format.ts`
- Test: `tests/ui/i18n/format.test.ts` (and the existing `tests/ui/lib/format.test.ts` must keep passing unchanged)

**Interfaces:**
- Consumes: `Locale`, `getLocale()` (Task 5).
- Produces (contract): `formatBytes(n: number, locale: Locale): string`, `formatDurationMs(ms: number | null | undefined, locale: Locale): string`, `formatUtc(iso: string | null | undefined, locale: Locale): string`, `formatDateTime(iso: string, locale: Locale): string`. `lib/format.ts` keeps its three exports with today's signatures (`formatDurationMs` widened to `number | null | undefined`) and delegates with `getLocale()`.

Rules: bytes below 1024 → `${n} B`; else KB/MB/GB/TB with exactly one fraction digit via `Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 })`. Duration: today's `m:ss` / `h:mm:ss`, `—` for null/undefined/non-finite. `formatUtc`: today's options (`year numeric, month short, day numeric, hour 2-digit, minute 2-digit`) with the given locale; invalid ISO returns the input; empty returns `—`. `formatDateTime(iso, locale)`: `{ dateStyle: "medium", timeStyle: "medium" }` (for job logs; P2 replaces `SourceLogsPage.tsx:11-15`'s `toLocaleString()`), invalid returns the input.

- [ ] **Step 1: Write the failing test**

```ts
// tests/ui/i18n/format.test.ts
import { expect, it } from "vitest";
import { formatBytes, formatDateTime, formatDurationMs, formatUtc } from "@/i18n/format";

it("formats bytes per locale", () => {
  expect(formatBytes(1_572_864, "en")).toBe("1.5 MB");
  expect(formatBytes(1_572_864, "vi")).toBe("1,5 MB");
  expect(formatBytes(512, "vi")).toBe("512 B");
  expect(formatBytes(2048, "en")).toBe("2.0 KB");
});
it("formats durations and tolerates missing values", () => {
  expect(formatDurationMs(3_725_000, "vi")).toBe("1:02:05");
  expect(formatDurationMs(undefined, "en")).toBe("—");
  expect(formatDurationMs(null, "vi")).toBe("—");
});
it("formats UTC timestamps in the active locale and passes through bad input", () => {
  const iso = "2026-12-16T08:05:12Z";
  expect(formatUtc(iso, "en")).toBe(new Intl.DateTimeFormat("en", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(iso)));
  expect(formatUtc(iso, "vi")).not.toBe(formatUtc(iso, "en"));
  expect(formatUtc("not-a-date", "vi")).toBe("not-a-date");
  expect(formatUtc(null, "vi")).toBe("—");
  expect(formatDateTime(iso, "vi")).toBe(new Intl.DateTimeFormat("vi", { dateStyle: "medium", timeStyle: "medium" }).format(new Date(iso)));
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/i18n/format.test.ts` → FAIL.
- [ ] **Step 3: Implement** `src/i18n/format.ts`; rewrite `src/lib/format.ts` as one-line delegates using `getLocale()`.
- [ ] **Step 4: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/i18n/format.test.ts ../../tests/ui/lib/format.test.ts` → PASS; then the full suite → PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/i18n/format.ts apps/desktop/src/lib/format.ts tests/ui/i18n/format.test.ts
git commit -m "feat(i18n): locale-aware bytes, duration and date formatters"
```

---

### Task 7: Engine codes, job kinds/states and step labels

**Files:**
- Create: `src/i18n/engine.ts`
- Modify: `src/i18n/vi.ts`, `src/i18n/en.ts` (`errors`, `diagnostics.codes`, `jobs.kinds`, `jobs.states`, `steps`)
- Test: `tests/ui/i18n/engine-codes.test.ts`

**Interfaces:**
- Consumes: `T`, `hasMessage` (Task 5).
- Produces (contract): `errorMessage(t: T, code: string | undefined, fallback: string): string` (key `errors.<CODE>`), `jobStepLabel(t: T, step: string): string`, `diagnosticText(t: T, code: string, fallback: string): string` (key `diagnostics.codes.<CODE>`). Added: `jobKindLabel(t: T, kind: string): string` (`jobs.kinds.<kind>`, unknown → kind), `jobStateLabel(t: T, state: string): string` (`jobs.states.<state>`, unknown → state). Unknown codes return the fallback / input unchanged; nothing is dropped.

Keys:
- `errors.<CODE>` for all 78 members of `ErrorCode` (`src/lib/api/schema.d.ts:1963`, mirrors `engine/frameflow/errors.py`).
- `diagnostics.codes.<CODE>` for all 14 members of `DiagnosticCode` (`schema.d.ts:1868`).
- `jobs.kinds.<kind>` for all 11 `JobKind` members (`schema.d.ts:2325`); `jobs.states.<state>` for all 7 `JobState` members.
- `steps.*` from the engine's progress/checkpoint strings (`engine/frameflow/jobs/context.py:39-55` stores the progress message as `step`). Exact table `STEP_KEYS: Record<string, MessageKey>`:
  `queued, running, preparing, verifying inputs, rendering, rendered, skipped_no_audio, Already downloaded, Already up to date, Audio prepared, Checking downloaded video, Checking for updates, Creating preview proxy, Downloading video, Downloading yt-dlp, Extraction finished, Music track extracted, Proxy already available, Proxy not needed, Proxy ready, Reading video details, Separation finished, Source inspected, Source ready, Subtitles read, Testing the new version, Translated, Translating, Voice ready, Separating, Recognising speech, Reading on-screen text`, and the checkpoint codes `review_required, completed, failed, superseded, manual_fallback, request, request_inflight, request_unknown, tool, tool_inflight, tool_unknown, download, extract, proxy, separate, thumbnail, asset_import, preset_freeze, ai_extract, source_voice_reference, gate, repair` → `steps.<camelCase>`.
  Pattern table (first match wins): `^Generating voice · (\d+) / (\d+) segments$` → `steps.generatingVoiceSegments {done,total}`; `… chunks$` → `steps.generatingVoiceChunks`; `^Shortening voice text · (\d+) / (\d+) segments$` → `steps.shorteningVoice`; `^Generating shortened voice · (\d+) / (\d+) segments$` → `steps.generatingShortenedVoice`; `^AI voice (\d+) / (\d+)$` → `steps.aiVoice`; `^Installing (.+) libraries$` → `steps.installingLibraries {model}`; `^Installing (.+)$` → `steps.installingModel {model}`; `^Updated to (.+)$` → `steps.updatedTo {version}`.
  Head fallback: split on the first `" · "`; if the head is `Downloading`, `Initializing` or `Finalizing` (keys `steps.downloading|initializing|finalizing`), return `translatedHead + " · " + rest`. Otherwise return the step unchanged.

- [ ] **Step 1: Write the failing test**

```ts
// tests/ui/i18n/engine-codes.test.ts
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { hasMessage, translateIn, type T } from "@/i18n";
import { diagnosticText, errorMessage, jobKindLabel, jobStepLabel } from "@/i18n/engine";

const schema = readFileSync(resolve(process.cwd(), "src/lib/api/schema.d.ts"), "utf8");
const union = (name: string) => [...new RegExp(`\\b${name}: ((?:"[^"]+"\\s*\\|?\\s*)+);`).exec(schema)![1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
const t = Object.assign((k: string, p?: Record<string, string | number>) => translateIn("en", k as never, p), { plural: () => "" }) as unknown as T;

describe("engine strings", () => {
  it.each([["ErrorCode", "errors"], ["DiagnosticCode", "diagnostics.codes"], ["JobKind", "jobs.kinds"], ["JobState", "jobs.states"]])(
    "every %s in the generated API types has a message key", (name, ns) => {
      const codes = union(name);
      expect(codes.length).toBeGreaterThan(0);
      expect(codes.filter((c) => !hasMessage(`${ns}.${c}`))).toEqual([]);
    });
  it("maps known codes and keeps unknown engine text visible", () => {
    expect(errorMessage(t, "REVISION_CONFLICT", "raw")).not.toBe("raw");
    expect(errorMessage(t, "SOMETHING_NEW", "Engine said this")).toBe("Engine said this");
    expect(errorMessage(t, undefined, "Engine said this")).toBe("Engine said this");
    expect(diagnosticText(t, "NEW_DIAG", "As received")).toBe("As received");
    expect(jobKindLabel(t, "brand_new_kind")).toBe("brand_new_kind");
  });
  it("labels exact, patterned, headed and unknown steps", () => {
    expect(jobStepLabel(t, "Translating")).toBe(translateIn("en", "steps.translating"));
    expect(jobStepLabel(t, "Generating voice · 3 / 10 segments")).toBe(translateIn("en", "steps.generatingVoiceSegments", { done: 3, total: 10 }));
    expect(jobStepLabel(t, "Downloading · 1.2 MB / 3 MB · 5s remaining")).toBe(`${translateIn("en", "steps.downloading")} · 1.2 MB / 3 MB · 5s remaining`);
    expect(jobStepLabel(t, "Some new engine step")).toBe("Some new engine step");
  });
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/i18n/engine-codes.test.ts` → FAIL.
- [ ] **Step 3: Add the keys** (vi and en copy: one short plain-language sentence per error/diagnostic; labels for kinds, states, steps) **and implement `engine.ts`**.
- [ ] **Step 4: Run** the test, `../../tests/ui/i18n/parity.test.ts` and `typecheck` → PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/i18n tests/ui/i18n/engine-codes.test.ts
git commit -m "feat(i18n): translate engine error codes, diagnostics, job kinds/states and steps"
```

---

### Task 8: shadcn controls, restyled, with the Radix test polyfills

**Files:**
- Create: `src/components/ui/{button,input,textarea,select,checkbox,switch,radio-group,slider,badge,progress,separator}.tsx`
- Modify: `apps/desktop/package.json`, `pnpm-lock.yaml` (`radix-ui`, `lucide-react`), `tests/ui/setup.ts` (polyfills)
- Test: `tests/ui/components/ui-theme.test.ts`, `tests/ui/components/ui-controls.test.tsx`

**Interfaces:**
- Consumes: `cn` (Task 3), tokens (Task 2).
- Produces: shadcn's own exports per file (e.g. `Button`, `buttonVariants`; `Select, SelectTrigger, SelectValue, SelectContent, SelectItem, …`; `RadioGroup, RadioGroupItem`; `Badge, badgeVariants`; …). Button variants `default | destructive | outline | secondary | ghost | link`; sizes `sm` (h-7) | `default` (h-8) | `lg` (h-9) | `icon` (size-8) | `icon-sm` (size-7). `SelectTrigger` `size?: "sm" | "default"` → h-7 / h-8. Input/Textarea/Select default h-8. Badge variants `neutral | accent | ok | warn | danger | info`.

Restyle rules (apply to every component in Tasks 8 and 9):

| shadcn stock | direction A |
|---|---|
| `bg-primary`, `hover:bg-primary/90`, `text-primary-foreground` | `bg-accent-solid`, `hover:bg-accent-solid-hover`, `text-on-accent` |
| `bg-background`, `bg-card`, `bg-popover`, `text-foreground`, `text-popover-foreground`, `text-card-foreground` | `bg-surface`, `text-text` |
| `bg-secondary`, `text-secondary-foreground`, `bg-muted` | `bg-surface-2` / `bg-surface-3`, `text-text` |
| `bg-accent` / `text-accent-foreground` (shadcn's hover surface) | `bg-accent-tint` / `text-accent-strong` (our `accent` is the brand purple) |
| `text-muted-foreground` | `text-muted` |
| `border-input`, `border` default colour | `border-border-strong`, `border-border` |
| `ring-ring/50`, `border-ring`, `ring-[3px]` | `focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:border-accent` |
| `bg-destructive`, `text-destructive`, `aria-invalid:*destructive*` | `bg-danger text-on-accent`, `text-danger`, `aria-invalid:border-danger aria-invalid:ring-danger/30` |
| `text-sm` (14px stock) / `text-xs` | `text-base` (13px) for controls / `text-sm` (12px) dense |
| `shadow-xs` on controls | none; popover/menu/select content `shadow-md`; dialog `shadow-lg` |
| radius | controls `rounded-md`, checkbox/badge `rounded-sm`, cards/popovers `rounded-lg`, dialogs `rounded-xl` |
| arbitrary values (`h-[1.15rem]`, `top-[50%]`, `min-w-[8rem]`, `rounded-[4px]`) | scale values (`h-5`, `top-1/2 -translate-y-1/2`, `min-w-32`, `rounded-sm`) |
| `dark:` classes on stock tokens | removed (tokens switch with `data-theme`) |
| `z-50` | `z-100` (overlays; Task 9) |

Import Radix from `radix-ui` (`import { Select as SelectPrimitive } from "radix-ui"`), icons from `lucide-react` (allowed under `src/components/**`), `cn` from `@/lib/utils`.

- [ ] **Step 1: Install**

```bash
corepack pnpm --filter desktop add -E radix-ui@1.8.4 lucide-react@1.88.0
```

- [ ] **Step 2: Add polyfills to `tests/ui/setup.ts`** (only when missing): `globalThis.ResizeObserver` (class with no-op `observe/unobserve/disconnect`), `Element.prototype.hasPointerCapture` (returns `false`), `setPointerCapture`, `releasePointerCapture`, `scrollIntoView` (no-ops). `matchMedia` already exists from Task 4.

- [ ] **Step 3: Write the failing tests**

```ts
// tests/ui/components/ui-theme.test.ts
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";

const dir = resolve(process.cwd(), "src/components/ui");
const STOCK = /\b(?:bg|text|border|ring|fill|stroke|outline|from|to)-(?:primary|secondary|destructive|background|foreground|popover|card|input|ring|muted-foreground|accent-foreground|primary-foreground|secondary-foreground|sidebar[\w-]*|chart-\d)\b|\bbg-accent(?![\w-])/;
it.each(readdirSync(dir))("%s uses direction-A tokens only and marks its parts with data-slot", (file) => {
  const src = readFileSync(resolve(dir, file), "utf8");
  expect(src).not.toMatch(STOCK);
  expect(src).toMatch(/data-slot=/);
  expect(src).not.toMatch(/\bz-50\b/);
});
```

```tsx
// tests/ui/components/ui-controls.test.tsx
import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Checkbox } from "@/components/ui/checkbox";
import { renderWithLocale } from "../support/render-with-locale";

it.each([["sm", "h-7"], ["default", "h-8"], ["lg", "h-9"]] as const)("Button size %s is %s", (size, cls) => {
  renderWithLocale(<Button size={size}>x</Button>);
  expect(screen.getByRole("button")).toHaveClass(cls);
});
it("Select opens and picks with the pointer in jsdom (polyfills in place)", async () => {
  const { user } = renderWithLocale(<Select defaultValue="a"><SelectTrigger aria-label="Pick"><SelectValue /></SelectTrigger>
    <SelectContent><SelectItem value="a">Alpha</SelectItem><SelectItem value="b">Beta</SelectItem></SelectContent></Select>);
  await user.click(screen.getByRole("combobox", { name: "Pick" }));
  await user.click(await screen.findByRole("option", { name: "Beta" }));
  expect(screen.getByRole("combobox", { name: "Pick" })).toHaveTextContent("Beta");
});
it("Slider moves with the keyboard", async () => {
  const { user } = renderWithLocale(<Slider aria-label="Volume" defaultValue={[50]} max={100} step={1} />);
  screen.getByRole("slider").focus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("slider")).toHaveAttribute("aria-valuenow", "51");
});
it("Checkbox toggles", async () => {
  const { user } = renderWithLocale(<Checkbox aria-label="Agree" />);
  await user.click(screen.getByRole("checkbox", { name: "Agree" }));
  expect(screen.getByRole("checkbox", { name: "Agree" })).toBeChecked();
});
```

- [ ] **Step 4: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/components` → FAIL (components missing).
- [ ] **Step 5: Copy each registry file** (`new-york-v4`) into `src/components/ui/<name>.tsx`, replace `from "cn"`/`@/lib/utils` imports with `@/lib/utils`, and restyle per the table.
- [ ] **Step 6: Run** the component tests, `lint` and `typecheck` → PASS.
- [ ] **Step 7: Commit**

```bash
git add apps/desktop/src/components/ui apps/desktop/package.json pnpm-lock.yaml tests/ui/setup.ts tests/ui/components
git commit -m "feat(ui): shadcn controls restyled to direction A; Radix test polyfills"
```

---

### Task 9: shadcn overlays and sonner; `notify()` renders through sonner

**Files:**
- Create: `src/components/ui/{tooltip,dropdown-menu,popover,dialog,alert-dialog,tabs,scroll-area,sonner}.tsx`
- Modify: `src/lib/ui/notifications.tsx`, `tests/ui/support/notifications.test.tsx`, `apps/desktop/eslint.config.js` (remove `src/lib/ui/notifications.tsx` from `LEGACY_UNTRANSLATED`), `apps/desktop/package.json`, `pnpm-lock.yaml` (`sonner`)
- Test: `tests/ui/components/ui-overlays.test.tsx`

**Interfaces:**
- Consumes: `useT` (Task 5), restyle table (Task 8).
- Produces: shadcn exports per file (`Tooltip, TooltipTrigger, TooltipContent, TooltipProvider`; `Dialog…`; `AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle, AlertDialogDescription, AlertDialogFooter, AlertDialogAction, AlertDialogCancel`; `DropdownMenu…`; `Popover, PopoverTrigger, PopoverContent, PopoverAnchor`; `Tabs, TabsList, TabsTrigger, TabsContent`; `ScrollArea, ScrollBar`; `Toaster`). `TooltipProvider` default `delayDuration={300}`. Overlay content `z-100`; `Toaster` `z-110`, `position="bottom-right"`, `visibleToasts={4}`, `closeButton`, `containerAriaLabel={t("common.notifications")}`, `toastOptions={{ closeButtonAriaLabel: t("common.dismissNotification") }}`, tokens per tone.
- `notify(message: string, tone: "error" | "warning" | "success" = "success"): void` — signature unchanged; calls `toast.success|error|warning(message, { id: \`${tone}:${message}\`, duration: tone === "success" ? 5000 : 12000 })` (the id dedupes like today). `ToastViewport()` keeps its name and now renders `<Toaster />` (AppShell keeps mounting it).

- [ ] **Step 1: Install** `corepack pnpm --filter desktop add -E sonner@2.0.8`.

- [ ] **Step 2: Write the failing tests**

```tsx
// tests/ui/components/ui-overlays.test.tsx
import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { renderWithLocale } from "../support/render-with-locale";

it("Dialog traps focus and returns it to the trigger on Escape", async () => {
  const { user } = renderWithLocale(<Dialog><DialogTrigger asChild><Button>Open</Button></DialogTrigger>
    <DialogContent><DialogTitle>Title</DialogTitle><DialogDescription>Body</DialogDescription><input aria-label="Name" /></DialogContent></Dialog>);
  await user.click(screen.getByRole("button", { name: "Open" }));
  const dialog = await screen.findByRole("dialog", { name: "Title" });
  expect(dialog).toContainElement(document.activeElement as HTMLElement);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("button", { name: "Open" })).toHaveFocus();
});
it("Tooltip opens on keyboard focus", async () => {
  const { user } = renderWithLocale(<Tooltip><TooltipTrigger asChild><Button>Hover</Button></TooltipTrigger><TooltipContent>Hint text</TooltipContent></Tooltip>);
  await user.tab();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("Hint text");
});
it("DropdownMenu activates an item", async () => {
  let picked = "";
  const { user } = renderWithLocale(<DropdownMenu><DropdownMenuTrigger asChild><Button>Menu</Button></DropdownMenuTrigger>
    <DropdownMenuContent><DropdownMenuItem onSelect={() => { picked = "a"; }}>Apply preset</DropdownMenuItem></DropdownMenuContent></DropdownMenu>);
  await user.click(screen.getByRole("button", { name: "Menu" }));
  await user.click(await screen.findByRole("menuitem", { name: "Apply preset" }));
  expect(picked).toBe("a");
});
```

Rewrite `tests/ui/support/notifications.test.tsx`:

```tsx
import { expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { notify, ToastViewport } from "@/lib/ui/notifications";
import { renderWithLocale } from "./render-with-locale";

it("shows each notification once with a translated close control and removes only that toast", async () => {
  const { user } = renderWithLocale(<ToastViewport />);
  act(() => { notify("Unable to generate the voice", "error"); notify("Unable to generate the voice", "error"); notify("Setup saved", "success"); });
  expect(await screen.findAllByText("Unable to generate the voice")).toHaveLength(1);
  const region = screen.getByRole("region", { name: /Notifications/ });
  const toast = within(region).getByText("Unable to generate the voice").closest("li")!;
  await user.click(within(toast).getByRole("button", { name: "Dismiss notification" }));
  await waitFor(() => expect(screen.queryByText("Unable to generate the voice")).toBeNull());
  expect(screen.getByText("Setup saved")).toBeVisible();
});
```

- [ ] **Step 3: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/components/ui-overlays.test.tsx ../../tests/ui/support/notifications.test.tsx` → FAIL.
- [ ] **Step 4: Copy and restyle** the eight registry files; rewrite `notifications.tsx` per the interface (the zustand toast store and legacy markup go; `Icon` import goes). Remove it from `LEGACY_UNTRANSLATED`.
- [ ] **Step 5: Run** the two tests, `ui-theme.test.ts`, then the whole suite, `lint`, `typecheck` → PASS. Any existing test that asserted toasts by `role="status"` is updated to query by text (search `notify(`-driven assertions: `grep -rn "Dismiss notification\|role(\"status\"" tests/ui`).
- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/components/ui apps/desktop/src/lib/ui/notifications.tsx apps/desktop/eslint.config.js apps/desktop/package.json pnpm-lock.yaml tests/ui
git commit -m "feat(ui): shadcn overlays and sonner; notify() renders through sonner"
```

---

### Task 10: Project primitives, icon map, brand mark and switches

**Files:**
- Create: `src/components/app/{icons.ts,IconButton.tsx,Field.tsx,FieldPair.tsx,Section.tsx,Toolbar.tsx,PageHeader.tsx,EmptyState.tsx,StatusBadge.tsx,ConfirmLeaveDialog.tsx,BrandMark.tsx,ThemeSwitch.tsx,LanguageSwitch.tsx}`
- Test: `tests/ui/components/app-primitives.test.tsx`

**Interfaces:**
- Consumes: Tasks 4, 5, 8, 9.
- Produces (contract, verbatim): `IconButton`, `Field`, `FieldPair`, `Section`, `Toolbar`, `PageHeader`, `EmptyState`, `StatusBadge`, `ConfirmLeaveDialog` with the contract's props; `Icons` map; `BrandMark`.
- Produces (added by P1):
  - `ConfirmLeaveDialog` gains optional `intent?: "leave" | "close"` (default `"leave"`): `close` uses `common.leave.closeDescription`, `saveAndClose`, `discardAndClose`.
  - `icons.ts` also exports `type LucideIcon` (re-export) and `type IconName = keyof typeof Icons`.
  - `ThemeSwitch({ variant?: "icons" | "labeled" })`: Radix `RadioGroup` primitive bound to `useTheme`; each item `role="radio"` named `shell.themeSystem|themeLight|themeDark` (en: "Match system", "Light", "Dark"); group named `shell.appearance`. `icons` variant shows icon-only items each wrapped in a Tooltip; `labeled` shows icon + text.
  - `LanguageSwitch()`: `RadioGroup` (`components/ui/radio-group`) bound to `useLocale()`, group named `settings.general.language`, items named by the endonyms.
- Behaviour: `IconButton` → `Tooltip` + `Button` (`size` `sm` → `icon-sm`, `md` → `icon`); `aria-label` = `hasMessage(label) ? t(label) : label`; `pressed` → `aria-pressed`; `shortcut` → shown in the tooltip and set as `aria-keyshortcuts`. `Field` renders `<label htmlFor>` above children, then `help` (`id` linked as `aria-describedby` is the caller's job) and `error` lines (`role="alert"`, one per string). `FieldPair` = 2-column grid `grid grid-cols-2 gap-3`. `Section` = `<section aria-labelledby>` with `<h2>` + icon + actions. `Toolbar` = `<div role="toolbar" aria-label>`. `PageHeader` = `<header>` with `<h1>`, optional back `Link` with `Icons.back`. `EmptyState` = icon, `<h2>`, description, action. `StatusBadge` = `Badge` with the tone variant + optional icon. `ConfirmLeaveDialog` = `AlertDialog`: buttons in order Stay (`AlertDialogCancel`), Discard (`destructive`), Save and leave (primary); while `saving`, all three are disabled and Save shows `aria-busy`; closing via Escape calls `onStay` unless `saving`. Every root carries `data-slot="<kebab-name>"`.

Icon map (semantic name → `lucide-react` export, all verified in 1.88.0): `subtitles: Captions, voice: Mic, audio: AudioLines, textStyle: Type, region: SquareDashed, ai: Sparkles, logs: ScrollText, export: Download, render: Clapperboard, save: Save, undo: Undo2, redo: Redo2, back: ChevronLeft, forward: ChevronRight, expand: ChevronDown, firstPage: ChevronsLeft, lastPage: ChevronsRight, more: Ellipsis, preset: Layers, start: Play, pause: Pause, retry: RotateCcw, refresh: RefreshCw, regenerate: WandSparkles, cancel: CircleStop, close: X, add: Plus, search: Search, confirm: Check, approve: ListChecks, folder: FolderOpen, video: Film, projects: LayoutGrid, library: Library, settings: Settings, diagnostics: Stethoscope, sidebarCollapse: PanelLeftClose, sidebarExpand: PanelLeftOpen, themeSystem: Monitor, themeLight: Sun, themeDark: Moon, language: Globe, translate: Languages, download: CloudDownload, upload: Upload, external: ExternalLink, engine: Cpu, models: BrainCircuit, provider: Plug, credentials: KeyRound, cookies: Cookie, tools: Wrench, delete: Trash, file: FileText, duration: Clock, image: Image, crop: Crop, volume: Volume2, split: Split, merge: Merge, trim: Scissors, success: CircleCheck, warning: TriangleExclamationPoint, error: CircleExclamationPoint, info: Info`. (lucide 1.x renamed the 0.x icons `TriangleAlert`, `CircleAlert` and `Trash2` to `TriangleExclamationPoint`, `CircleExclamationPoint` and `Trash`. 1.88.0 exports only the new names (checked against its `dist/lucide-react.d.ts`), so use the names above. The icons test renders every entry in the map, so a wrong name fails at typecheck and at render.)

`BrandMark`: today's three-bar mark (`AppShell.tsx:89` `brand-mark` spans) as an inline `aria-hidden` SVG or spans styled with utilities.

- [ ] **Step 1: Write the failing test**

```tsx
// tests/ui/components/app-primitives.test.tsx
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { Field } from "@/components/app/Field";
import { ConfirmLeaveDialog } from "@/components/app/ConfirmLeaveDialog";
import { LanguageSwitch } from "@/components/app/LanguageSwitch";
import { renderWithLocale } from "../support/render-with-locale";

describe("IconButton", () => {
  it("translates a key label into aria-label and tooltip, and exposes pressed and shortcut", async () => {
    const { user } = renderWithLocale(<IconButton icon={Icons.save} label="common.save" pressed shortcut="Mod+S" />);
    const btn = screen.getByRole("button", { name: "Save" });
    expect(btn).toHaveAttribute("aria-pressed", "true");
    expect(btn).toHaveAttribute("aria-keyshortcuts", "Mod+S");
    await user.tab();
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Save");
  });
  it("uses an already-translated string as-is and stays named when disabled", () => {
    renderWithLocale(<IconButton icon={Icons.close} label="Đóng bảng" disabled />);
    expect(screen.getByRole("button", { name: "Đóng bảng" })).toBeDisabled();
  });
  it("renders in Vietnamese when the locale is vi", () => {
    renderWithLocale(<IconButton icon={Icons.more} label="common.more" />, { locale: "vi" });
    expect(screen.getByRole("button")).not.toHaveAccessibleName("More");
  });
});
it("Field puts the label above the control and lists every error", () => {
  renderWithLocale(<Field label="Name" htmlFor="n" error={["Required", "Too short"]}><input id="n" /></Field>);
  expect(screen.getByLabelText("Name")).toBeInTheDocument();
  expect(screen.getAllByRole("alert").map((e) => e.textContent)).toEqual(["Required", "Too short"]);
});
describe("ConfirmLeaveDialog", () => {
  it("offers Stay, Discard, Save and leave, wired to callbacks", async () => {
    const cb = { onSaveAndLeave: vi.fn(), onDiscard: vi.fn(), onStay: vi.fn() };
    const { user } = renderWithLocale(<ConfirmLeaveDialog open saving={false} {...cb} />);
    expect(screen.getByRole("alertdialog", { name: "Unsaved changes" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save and leave" })); expect(cb.onSaveAndLeave).toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Discard" })); expect(cb.onDiscard).toHaveBeenCalled();
    await user.keyboard("{Escape}"); expect(cb.onStay).toHaveBeenCalled();
  });
  it("disables every choice while saving and uses close wording for a window close", () => {
    renderWithLocale(<ConfirmLeaveDialog open saving intent="close" onSaveAndLeave={vi.fn()} onDiscard={vi.fn()} onStay={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Save and close" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Discard and close" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Stay" })).toBeDisabled();
  });
});
it("LanguageSwitch switches and persists the locale", async () => {
  const { user } = renderWithLocale(<LanguageSwitch />);
  await user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(screen.getByRole("radio", { name: "Tiếng Việt" })).toBeChecked();
});
it("every icon in the map is a renderable component", () => {
  for (const [name, Icon] of Object.entries(Icons)) expect(Icon, name).toBeTruthy();
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/components/app-primitives.test.tsx` → FAIL.
- [ ] **Step 3: Implement** the files per the interfaces.
- [ ] **Step 4: Run** the test, `ui-theme.test.ts`, `lint`, `typecheck` → PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/components/app tests/ui/components/app-primitives.test.tsx
git commit -m "feat(ui): project primitives, icon map, theme and language switches, leave dialog"
```

---

### Task 11: Data router with focus handles

**Files:**
- Create: `src/app/router.tsx`
- Modify: `src/app/routes.tsx` (becomes the thin wrapper), `src/App.tsx`, `tests/ui/support/render-with-api.tsx`, `tests/ui/features/sources/workspace-navigation.test.tsx:3,32`, `apps/desktop/eslint.config.js` (remove `src/app/routes.tsx` from `LEGACY_UNTRANSLATED`)
- Test: `tests/ui/app/router.test.tsx`

**Interfaces:**
- Consumes: `useT` (Task 5).
- Produces (contract): `createAppRouter(opts?: { memory?: { initialEntries: string[] }; onLocationChange?(path: string): void })`; `AppRouter({ router?: "hash" | "memory"; initialEntries?: string[]; onLocationChange?(path: string): void })` in `routes.tsx`; route `handle: RouteHandle` with `{ focus?: boolean }`; `renderWithApi(ui, api, native?, opts?: { locale?: Locale })`.
- Produces (added by P1): `export interface RouteHandle { focus?: boolean }`; `useFocusMode(): boolean` (true when any `useMatches()` entry's `handle.focus` is true); `projectChildRoutes(): ReactNode` moves to `router.tsx` and is re-exported from `routes.tsx` (tests import it from `@/app/routes`).

Route tree (same as `routes.tsx:41-142`, flattened so `useMatches()` sees every level; today's descendant `<Routes>` in `ProjectRoutes`/`GatedRoutes` are invisible to `useMatches()`):

```
{ element: <RootLayout/>  (LocationReporter + <AppShell><Outlet/></AppShell>)
  children: [
    { path: "diagnostics", element: <DiagnosticsPage/> },
    { element: <EngineGate><RecoverableRoutes><Outlet/></RecoverableRoutes></EngineGate>, children: [
        { index: true, element: <ProjectsPage/> },
        { path: "projects/:projectId", element: <ProjectRoute><Outlet/></ProjectRoute>,
          children: createRoutesFromElements(projectChildRoutes()) },
        { path: "presets", element: <PresetsPage/> },
        { path: "presets/:presetId", element: <PresetEditor/> },
        { path: "settings", element: <SettingsPage/> },
        { path: "*", element: <NotBuilt/> } ] } ] }
```

`projectChildRoutes()` keeps today's JSX (`routes.tsx:42-58`) and adds `handle={{ focus: true }}` to `<Route path="sources/:sourceId" …>` — focus mode applies to the video workspace from P1 on, and P2's studio sits at the same path. `RouteErrorBoundary`, `RecoverableRoutes`, `LocationReporter`, `NotBuilt` move to `router.tsx` unchanged except their copy now uses `t("shell.routeError.*")`/`t("shell.notFound.*")`. `App.tsx`: module-level `const router = createAppRouter();` (one hash router even under StrictMode) and `<AppProviders><SidecarGate><RouterProvider router={router} /></SidecarGate></AppProviders>`. `AppRouter` creates its router once with `useState(() => createAppRouter(…))` and renders `<RouterProvider>`.

`renderWithApi`: the wrapper holds `useState(() => createMemoryRouter([{ path: "*", element: <CurrentUi/> }]))`, where `CurrentUi` reads the latest `children` from a context the wrapper provides above `<RouterProvider>`, so RTL `rerender(ui)` keeps router state; wrapper order `BridgeProvider > LocaleProvider initialLocale={opts?.locale ?? "en"} > RouterProvider`. `workspace-navigation.test.tsx` swaps `<MemoryRouter initialEntries=…>` for `<RouterProvider router={createMemoryRouter([{ path: "*", element: <EngineGate><Routes>…</Routes></EngineGate> }], { initialEntries: ["/projects/p1/sources/s1/setup"] })} />`.

- [ ] **Step 1: Write the failing test**

```tsx
// tests/ui/app/router.test.tsx
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createAppRouter, type RouteHandle } from "@/app/router";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";

const focus = (path: string) => createAppRouter({ memory: { initialEntries: [path] } }).state.matches
  .some((m) => (m.route.handle as RouteHandle | undefined)?.focus === true);

describe("createAppRouter", () => {
  it.each([["/projects/p1/sources/s1/setup", true], ["/projects/p1/sources/s1/editor", true], ["/projects/p1/sources/s1", true],
    ["/", false], ["/projects/p1", false], ["/projects/p1/batches/new", false], ["/settings", false], ["/diagnostics", false]])(
    "%s focus=%s", (path, expected) => expect(focus(path)).toBe(expected));
  it("matches every project level as a data route (visible to useMatches)", () => {
    const ids = createAppRouter({ memory: { initialEntries: ["/projects/p1/sources/s1/logs"] } }).state.matches.map((m) => m.route.path ?? "(layout)");
    expect(ids).toEqual(expect.arrayContaining(["projects/:projectId", "sources/:sourceId", "logs"]));
  });
  it("renders the translated not-found screen", async () => {
    renderApp({ route: "/nope", api: createMockApi() });
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeVisible();
  });
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/app/router.test.tsx` → FAIL.
- [ ] **Step 3: Implement** `router.tsx`, the `routes.tsx` wrapper, `App.tsx`, `renderWithApi`, the workspace-navigation change; remove `src/app/routes.tsx` from `LEGACY_UNTRANSLATED`.
- [ ] **Step 4: Run** the router test, then the **whole** suite (`corepack pnpm --filter desktop test`), `lint`, `typecheck` → PASS. If a test that asserts `location()` right after a click fails because the data router commits navigation in a transition, wrap the assertion in `await waitFor(…)`; do not change app code for it.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/app apps/desktop/src/App.tsx apps/desktop/eslint.config.js tests/ui
git commit -m "feat(app): data router with the same route tree and focus handles on the video workspace"
```

---

### Task 12: AppShell restyled, translated, with focus mode

**Files:**
- Modify: `src/app/AppShell.tsx`, `apps/desktop/eslint.config.js` (remove `src/app/AppShell.tsx` from `LEGACY_UNTRANSLATED`), `tests/ui/app/sidebar-navigation.test.tsx:41`
- Test: `tests/ui/app/app-shell.test.tsx`

**Interfaces:**
- Consumes: `useFocusMode` (Task 11), `ThemeSwitch`, `BrandMark`, `IconButton`, `Icons` (Task 10), `Popover` (Task 9), `useT` (Task 5), `ToastViewport` (Task 9).
- Produces: `AppShell({ children })` (unchanged signature). Keeps `NavigationSlot`/`BreadcrumbSlot` providers, `frameflow.sidebar` storage semantics (`"collapsed"` or anything else = expanded), `ModelOnboarding` when ready, `#main-content`.

Rules:
- Utilities and components only; no legacy class names, except the breadcrumb's `group-has-[.breadcrumb-parent]` arbitrary variant that hides the shell back link when `SourceLayout` portals its own parent link (today `ui.css:310`); P2 drops it with `SourceLayout`.
- Layout (today's measurements): shell `flex h-dvh overflow-hidden bg-bg`; sidebar `w-55` expanded / `w-15` collapsed with a width transition (`motion-reduce:transition-none`), `bg-surface border-r border-border`; topbar `h-12 bg-surface border-b border-border px-5`; `<main id="main-content">` `m-0 max-w-none w-full flex-1 min-h-0 overflow-auto scrollbar-stable px-6 pt-5 pb-6 text-text-body` (overrides the legacy `main{…}` element rules). Type: nav items `text-base`, submenu `text-sm`, breadcrumb `text-md`, footer `text-sm`.
- Focus mode: when `useFocusMode()` is true the `<aside>` is not rendered at all; the stored sidebar preference is neither read-modified nor written, and returns on leaving.
- Copy through `t()`: every string in `AppShell.tsx` today (nav labels, submenus incl. new first entry `nav.settingsSections.general` → `/settings?section=general`, toggles, engine states, status label, breadcrumb, engine popover). Active submenu links set `aria-current="page"` instead of the `is-active` class. Engine failure menu = `Popover` whose content keeps `role="region"` and `aria-label={t("shell.engine.recoveryOptions")}`; trigger `aria-label` "Engine unavailable".
- Topbar keeps `ThemeSwitch variant="icons"`.

- [ ] **Step 1: Write the failing test**

```tsx
// tests/ui/app/app-shell.test.tsx
import { screen } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); });
const api = () => createMockApi().on("GET", "/projects", []);

it("hides the sidebar on the video workspace and restores the saved preference on leaving", async () => {
  localStorage.setItem("frameflow.sidebar", "collapsed");
  const app = renderApp({ route: "/projects/p1/sources/s1/logs", api: api() });
  expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
  expect(screen.queryByRole("button", { name: /sidebar/i })).toBeNull();
  await app.user.click(screen.getByRole("link", { name: "Workspace" }));
  expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeVisible();
  expect(localStorage.getItem("frameflow.sidebar")).toBe("collapsed");
});
it("renders the shell in Vietnamese", () => {
  renderApp({ route: "/", api: api(), locale: "vi" });
  expect(screen.getByRole("link", { name: "Dự án" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Cài đặt" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Thu gọn thanh bên" })).toBeVisible();
});
it("lists General first in the Settings submenu", async () => {
  const app = renderApp({ route: "/", api: api() });
  await app.user.click(screen.getByRole("button", { name: "Expand Settings menu" }));
  const links = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
  expect(links.indexOf("/settings?section=general")).toBeLessThan(links.indexOf("/settings?section=providers"));
});
```

Update `sidebar-navigation.test.tsx:41`: `expect(nav.getByRole("link", { name: "About" })).toHaveAttribute("aria-current", "page")`.

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/app` → the new file FAILS.
- [ ] **Step 3: Rewrite `AppShell.tsx`** per the rules; remove it from `LEGACY_UNTRANSLATED`.
- [ ] **Step 4: Run** `../../tests/ui/app`, `../../tests/ui/features/settings/onboarding-navigation.test.tsx`, then the whole suite, `lint`, `typecheck` → PASS (`sidecar-gate.test.tsx` passes unchanged: same English names and roles).
- [ ] **Step 5: Look at it** in `corepack pnpm --filter desktop dev` (`?theme=light`, `?theme=dark`): sidebar expanded/collapsed, a project, a video (sidebar gone, back link works), engine-unavailable popover.
- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/app/AppShell.tsx apps/desktop/eslint.config.js tests/ui/app
git commit -m "feat(app): AppShell on the design system, translated, with focus mode"
```

---

### Task 13: Unsaved-changes guard and window close

**Files:**
- Create: `src/app/useUnsavedChangesGuard.tsx`
- Modify: `src/app/providers.tsx:19-24` (`NativeBridge`), `src/lib/native.ts`, `src/lib/session.ts:18`, `tests/ui/support/fake-native.ts`, `apps/desktop/src-tauri/capabilities/default.json`
- Test: `tests/ui/app/unsaved-changes-guard.test.tsx`

**Interfaces:**
- Consumes: `ConfirmLeaveDialog` (Task 10), `useNative` (`providers.tsx:61`), data router (Task 11), `translate` (Task 5).
- Produces (contract): `useUnsavedChangesGuard(opts: { dirty: boolean; save(): Promise<void>; discard(): void }): { dialog: ReactNode }`; capability permissions `core:window:allow-destroy`, `core:window:allow-close`.
- Produces (added by P1): `NativeBridge.onCloseRequested(handler: (event: { preventDefault(): void }) => void | Promise<void>): Promise<() => void>` and `NativeBridge.destroyWindow(): Promise<void>`. `defaultNative` implements them with `getCurrentWindow()` from `@tauri-apps/api/window` when `isDesktop()`, else a no-op unlisten / resolved promise. `createFakeNative(over)` defaults: `onCloseRequested: () => Promise.resolve(() => undefined)`, `destroyWindow: () => Promise.resolve()`.

Behaviour:
- In-app: `useBlocker(({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname)`. Search/hash-only changes (`?panel=`) never block. While `blocker.state === "blocked"` the dialog is open with `intent="leave"`.
- Window close: one listener registered on mount (unlisten on unmount); it reads `dirty` from a ref. Clean → do nothing (Tauri's wrapper then destroys the window, which needs `allow-destroy`). Dirty → `event.preventDefault()` and open the dialog with `intent="close"`. No re-entry guard is needed: `destroyWindow()` calls Tauri's `destroy()`, which closes the window *without* emitting a new close-requested event (`@tauri-apps/api` 2.9.1 `window.js:940`). Only `close()` emits one, and the guard never calls it.
- Save and leave/close: `saving = true`; `await save()`; then `blocker.proceed()` or `await native.destroyWindow()`. If `save()` rejects: `saving = false`, close the dialog, `blocker.reset()` (leave) / keep the window (close). The page's own error UI shows the failure.
- Discard: `discard()` then proceed / destroy. Stay: `blocker.reset()` / just close the dialog.
- `lib/native.ts:9,13` and `lib/session.ts:18`: dialog titles and the video filter name use `translate("common.chooseProjectFolder")` / `translate("common.videoFiles")`.

- [ ] **Step 1: Write the failing test**

```tsx
// tests/ui/app/unsaved-changes-guard.test.tsx
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { Link, RouterProvider, createMemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { BridgeProvider } from "@/app/providers";
import { useUnsavedChangesGuard } from "@/app/useUnsavedChangesGuard";
import { LocaleProvider } from "@/i18n";
import { createFakeNative } from "../support/fake-native";

function setup({ dirty = true, save = vi.fn(() => Promise.resolve()) } = {}) {
  const discard = vi.fn();
  let closeHandler: ((e: { preventDefault(): void }) => void | Promise<void>) | null = null;
  const native = createFakeNative({ onCloseRequested: (h) => { closeHandler = h; return Promise.resolve(() => undefined); }, destroyWindow: vi.fn(() => Promise.resolve()) });
  function Studio() {
    const { dialog } = useUnsavedChangesGuard({ dirty, save, discard });
    return <>{dialog}<Link to="/other">Leave</Link><Link to="/studio?panel=audio">Audio panel</Link></>;
  }
  const router = createMemoryRouter([{ path: "/studio", element: <Studio /> }, { path: "/other", element: <p>Other page</p> }], { initialEntries: ["/studio"] });
  render(<BridgeProvider native={native}><LocaleProvider initialLocale="en"><RouterProvider router={router} /></LocaleProvider></BridgeProvider>);
  return { user: userEvent.setup(), router, save, discard, native, close: async () => { const e = { preventDefault: vi.fn() }; await act(async () => { await closeHandler!(e); }); return e; } };
}

describe("in-app navigation", () => {
  it("navigates without asking when clean", async () => {
    const s = setup({ dirty: false });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    expect(await screen.findByText("Other page")).toBeVisible();
  });
  it("never asks for a search-only change such as switching panels", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Audio panel" }));
    await waitFor(() => expect(s.router.state.location.search).toBe("?panel=audio"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("Stay keeps the page", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Stay" }));
    expect(s.router.state.location.pathname).toBe("/studio");
  });
  it("Save and leave saves, then navigates", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    expect(await screen.findByText("Other page")).toBeVisible();
    expect(s.save).toHaveBeenCalledTimes(1);
  });
  it("Discard drops the drafts, then navigates", async () => {
    const s = setup();
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Discard" }));
    expect(await screen.findByText("Other page")).toBeVisible();
    expect(s.discard).toHaveBeenCalledTimes(1);
  });
  it("a failed save keeps the user on the page with the dialog closed", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new Error("conflict"))) });
    await s.user.click(screen.getByRole("link", { name: "Leave" }));
    await s.user.click(await screen.findByRole("button", { name: "Save and leave" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(s.router.state.location.pathname).toBe("/studio");
  });
});

describe("window close", () => {
  it("lets a clean close through", async () => {
    const s = setup({ dirty: false });
    const e = await s.close();
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
  it("prevents a dirty close, then Discard and close destroys the window", async () => {
    const s = setup();
    const e = await s.close();
    expect(e.preventDefault).toHaveBeenCalled();
    await s.user.click(await screen.findByRole("button", { name: "Discard and close" }));
    await waitFor(() => expect(s.native.destroyWindow).toHaveBeenCalledTimes(1));
    expect(s.discard).toHaveBeenCalled();
  });
  it("Save and close saves first, then destroys the window", async () => {
    const ok = setup();
    await ok.close();
    await ok.user.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(ok.native.destroyWindow).toHaveBeenCalled());
    expect(ok.save).toHaveBeenCalled();
  });
  it("does not destroy the window when Save and close fails", async () => {
    const s = setup({ save: vi.fn(() => Promise.reject(new Error("disk full"))) });
    await s.close();
    await s.user.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(s.native.destroyWindow).not.toHaveBeenCalled();
  });
});

it("grants the window close/destroy permissions the listener needs", () => {
  const cap = JSON.parse(readFileSync(resolve(process.cwd(), "src-tauri/capabilities/default.json"), "utf8"));
  expect(cap.permissions).toEqual(expect.arrayContaining(["core:window:allow-destroy", "core:window:allow-close"]));
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/app/unsaved-changes-guard.test.tsx` → FAIL.
- [ ] **Step 3: Implement** the hook, the `NativeBridge` additions, `defaultNative`, the fake defaults, the translated dialog titles; append the two permissions to `default.json`'s `permissions` array.
- [ ] **Step 4: Run** the test, the whole suite, `lint`, `typecheck`, and `make rust-test` (Tauri's build script validates permission identifiers) → PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/app apps/desktop/src/lib/native.ts apps/desktop/src/lib/session.ts apps/desktop/src-tauri/capabilities/default.json tests/ui
git commit -m "feat(app): unsaved-changes guard for in-app navigation and window close"
```

---

### Task 14: Settings → General

**Files:**
- Create: `src/features/settings/GeneralSection.tsx`
- Modify: `src/features/settings/SettingsPage.tsx:12-24` (register `general` first)
- Test: `tests/ui/features/settings/general-section.test.tsx`

**Interfaces:**
- Consumes: `Section`, `Field`, `LanguageSwitch`, `ThemeSwitch`, `Icons` (Task 10), `useT` (Task 5).
- Produces: `GeneralSection(): JSX.Element` — `Section` (icon `Icons.settings`, title `settings.general.title`) with two `Field`s: Language (`LanguageSwitch`, help `settings.general.languageHelp`) and Appearance (`ThemeSwitch variant="labeled"`, help `settings.general.appearanceHelp`). `SettingsPage` `SECTIONS` gains `["settings-general", "General"]` as the first entry and `sections.general = <GeneralSection />`. The default section without `?section` stays `providers` in P1 so existing settings tests and links keep their behaviour (P3 may change the default; it does not move General).

- [ ] **Step 1: Write the failing test**

```tsx
// tests/ui/features/settings/general-section.test.tsx
import { screen } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";

beforeEach(() => useConnectionStore.getState().reset());

it("switches the whole UI to Vietnamese without a restart and remembers it", async () => {
  const app = renderApp({ route: "/settings?section=general", api: createMockApi().on("GET", "/projects", []) });
  const group = await screen.findByRole("radiogroup", { name: "Language" });
  expect(group).toBeVisible();
  await app.user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  expect(await screen.findByRole("link", { name: "Dự án" })).toBeVisible();
  expect(screen.getByRole("radiogroup", { name: "Ngôn ngữ" })).toBeVisible();
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(document.documentElement.lang).toBe("vi");
});
it("offers the appearance switch in Settings", async () => {
  const app = renderApp({ route: "/settings?section=general", api: createMockApi().on("GET", "/projects", []) });
  const radios = await screen.findAllByRole("radio", { name: "Dark" });
  await app.user.click(radios[radios.length - 1]);
  expect(document.documentElement.dataset.theme).toBe("dark");
});
```

- [ ] **Step 2: Run** `corepack pnpm --filter desktop exec vitest run ../../tests/ui/features/settings/general-section.test.tsx` → FAIL.
- [ ] **Step 3: Implement** `GeneralSection.tsx` and the two-line `SettingsPage` registration.
- [ ] **Step 4: Run** the test, `../../tests/ui/features/settings`, `lint`, `typecheck` → PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/settings tests/ui/features/settings/general-section.test.tsx
git commit -m "feat(settings): General section with language and appearance switches"
```

---

### Task 15: Phase verification

**Files:** none (fix-ups go into the task they belong to, with a new commit).

- [ ] **Step 1: Full gate** — `make check` (or its corepack equivalent, see the header). Expected: every target passes.
- [ ] **Step 2: Release build** — `corepack pnpm --filter desktop build`. Expected: PASS and `JASSUB wasm: each file appears once in dist`. Record CSS/JS asset sizes from `dist/assets` next to the spec's baseline (CSS 91 KB, JS 522 KB) in the PR description.
- [ ] **Step 3: Real app smoke (WKWebView)** — run the desktop app (`corepack pnpm --filter desktop tauri dev`) and check, in light, dark and system (flip the macOS appearance while the app is open), and in `vi` and `en`:
  - every existing screen (Projects, Library, a batch, Presets list/editor, every Settings section, Diagnostics, the five video tabs) looks as before P1;
  - the shell (sidebar expand/collapse, submenus, breadcrumb, engine popover, theme switch, toasts);
  - opening a video hides the sidebar; leaving restores it;
  - Settings → General switches language live and survives a restart;
  - the editor preview renders subtitles (JASSUB loads from the bundled wasm, nothing under `/jassub/`);
  - a plain window close still closes (no guard is mounted yet in P1; completed closes with a dirty draft are verified in P2, the first phase that mounts the guard).
- [ ] **Step 4: Windows** — push the branch and let the CI Windows build (WebView2) produce an artifact; smoke the same shell checks there.
- [ ] **Step 5: Owner look** — hand the light/dark × vi/en screenshots of the shell and Settings → General to the owner.

---

## Notes for P2/P3 and the coordinator

- `useUnsavedChangesGuard` lives at `src/app/useUnsavedChangesGuard.tsx` (it returns JSX); import it as `@/app/useUnsavedChangesGuard`, which resolves either way.
- `LEGACY_UNTRANSLATED` in `eslint.config.js` is the migration ledger: remove a file from it in the same commit that translates it.
- Overlay stacking: all Radix overlays share `z-100` and stack by portal order, so a select, menu or tooltip opened from inside a dialog appears above it; toasts are always on top (`z-110`).
- No `combobox` is built: the spec lists Combobox, the contract's component list does not, and it would need an extra dependency (`cmdk`). A phase that needs one adds it under `components/ui/` and lists it.
- Task 2 deletes the stylesheet `import` line from 15 files that P2/P3 own; that is the only change P1 makes to them (besides registering General in `SettingsPage`). Without it, per-screen CSS would stay unlayered and beat both `ui.css` and every Tailwind utility.
- `--accent` is the brand purple. shadcn's "accent" (a hover surface) maps to `accent-tint`.
- `app/SidecarGate.tsx` and `lib/ui/{ErrorBanner,FramePicker,JobProgress,Modal,Pagination,WorkspaceIllustration}.tsx` still hold English JSX after P1. The contract's amendment assigns them: `FramePicker` and `JobProgress` → P2; `SidecarGate`, `ErrorBanner`, `Pagination` and `WorkspaceIllustration` → P3; `Modal` is replaced by `dialog` and removed in P4. P1 leaves all of them in `LEGACY_UNTRANSLATED`.
