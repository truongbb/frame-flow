// One stylesheet, tokens only: no legacy layer, no arbitrary values, inline styles only for run-time geometry.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { STYLE_ALLOWLIST } from "./allowlist";
import { SRC, findArbitraryValues, findInlineStyles, findUnstyledControls, sourceFiles } from "./scan";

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

it("every var(--…) in the stylesheet resolves to a variable it declares", () => {
  const c = css();
  const declared = new Set([...c.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));
  const missing = [...c.matchAll(/var\((--[\w-]+)/g)].map((m) => m[1]).filter((v) => !declared.has(v) && !/^--(radix|tw)-/.test(v));
  expect([...new Set(missing)]).toEqual([]);
});

it("raw DOM controls outside components/ui carry classes", () => {
  expect(sourceFiles(SRC, { exclude: [/^components\/ui\//] }).flatMap(({ file, code }) => findUnstyledControls(file, code))).toEqual([]);
});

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

// The Toaster's inline style is the module constant (`style={TONES}`), which the scanner reports as opaque.
// Pin what TONES may carry: Sonner's z-index and its own custom properties, read from tokens.
// Also pin that no caller style is merged in, so nothing else can reach that inline style.
it("sonner TONES sets only zIndex and Sonner's custom properties, from tokens", () => {
  const src = readFileSync(resolve(SRC, "components/ui/sonner.tsx"), "utf8");
  const body = src.match(/const TONES = \{([\s\S]*?)\}\s*as React\.CSSProperties/)?.[1] ?? "";
  const keys = [...body.matchAll(/^\s*"?([\w-]+)"?\s*:/gm)].map((m) => m[1]);
  expect(keys).toContain("zIndex");
  expect(keys.filter((k) => k !== "zIndex" && !/^--((normal|success|error|warning|info)-(bg|text|border)|border-radius)$/.test(k))).toEqual([]);
  expect(body).not.toMatch(/var\(--(?!color-|radius-)/);
  expect(src).toMatch(/style=\{TONES\}/);
  expect(src).not.toMatch(/\bstyle,|\.\.\.style\b/);
});

it("every delete button uses the one danger look", () => {
  const odd = sourceFiles(SRC, { ext: [".tsx"] }).flatMap(({ file, code }) => [
    ...[...code.matchAll(/<IconButton\b[^>]*?icon=\{Icons\.delete\}[^>]*/g)].map((m) => m[0]),
    ...[...code.matchAll(/<Button\b((?!<Button\b)[\s\S])*?<Icons\.delete\b/g)].map((m) => m[0]),
  ].filter((tag) => !tag.includes('variant="destructive"')).map((tag) => `${file}: ${tag.slice(0, 80)}`));
  expect(odd).toEqual([]);
});
