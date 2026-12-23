import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { LEGACY_UNTRANSLATED } from "../../../apps/desktop/eslint.config.js";

// Vitest runs from apps/desktop (its config lives there).
const desktop = process.cwd();
const src = resolve(desktop, "src");

const P3_DIRS = ["features/projects", "features/settings", "features/presets", "features/diagnostics", "features/jobs"];
const P3_EXCLUDED = new Set(["features/settings/GeneralSection.tsx"]); // P1-owned
const P3_FILES = [
  "features/sources/LibraryPage.tsx",
  "features/sources/SourceCard.tsx",
  "features/sources/BatchIntakePage.tsx",
  "features/sources/BatchSources.tsx",
  "features/sources/PipelineStartDialog.tsx",
  "lib/ui/ErrorBanner.tsx",
  "lib/ui/Pagination.tsx",
  "lib/ui/WorkspaceIllustration.tsx",
  "app/SidecarGate.tsx",
];

const LEGACY_IMPORTS = ["@/lib/ui/Icon", "@/lib/ui/ConfirmDialog", "@/lib/ui/Modal", "@/lib/ui/Tooltip"];
const LEGACY_CLASSES = new Set([
  "button", "primary", "secondary", "small", "form-input", "form-label", "field", "field-help", "field-error",
  "page-heading", "eyebrow", "settings-section", "empty-state", "chip", "tone-pill", "muted", "text-link",
  "icon-button", "dialog-actions", "section-actions", "check-row", "meta-grid", "inline-controls", "provider-card",
  "source-card", "stage-dot", "data-table", "editor-section", "loading-indicator", "engine-root",
]);

/** P3-owned source files, as paths relative to `src` (e.g. `features/jobs/JobActions.tsx`). */
function p3Files(): string[] {
  const out: string[] = [];
  const walk = (rel: string) => readdirSync(join(src, rel)).forEach((name) => {
    const child = `${rel}/${name}`;
    if (statSync(join(src, child)).isDirectory()) walk(child);
    else if (/\.tsx?$/.test(name) && !P3_EXCLUDED.has(child)) out.push(child);
  });
  P3_DIRS.forEach(walk);
  return [...out, ...P3_FILES].sort();
}

/** Index just past the expression that starts at `start` (a quoted string, or a brace-balanced `{…}`). */
function expressionEnd(code: string, start: number): number {
  const open = code[start];
  if (open === '"' || open === "'") return code.indexOf(open, start + 1) + 1;
  if (open !== "{") return start;
  let depth = 0;
  for (let i = start; i < code.length; i++) {
    const c = code[i];
    if (c === '"' || c === "'" || c === "`") {
      // Skip string bodies so braces inside them do not count (template `${…}` braces are balanced anyway).
      const close = code.indexOf(c, i + 1);
      if (close < 0) return code.length;
      i = close;
      continue;
    }
    if (c === "{") depth++;
    else if (c === "}" && --depth === 0) return i + 1;
  }
  return code.length;
}

/**
 * The class strings each `className` attribute (or `className:` prop) builds: every string literal in its
 * expression, minus literals compared with `===`/`!==` (those are values, not classes), with template
 * `${…}` holes removed.
 */
function classNameStrings(code: string): string[] {
  const out: string[] = [];
  for (const m of code.matchAll(/\bclassName\s*[=:]\s*/g)) {
    const start = m.index! + m[0].length;
    const expr = code.slice(start, expressionEnd(code, start));
    for (const lit of expr.matchAll(/(!==|===|==|!=)?\s*(["'`])((?:(?!\2)[\s\S])*)\2(\s*(?:!==|===|==|!=))?/g)) {
      if (lit[1] || lit[4]) continue;
      out.push(lit[3].replace(/\$\{[^}]*\}/g, " "));
    }
  }
  return out;
}

describe("P3 screens carry no legacy styling", () => {
  const files = p3Files();
  const read = (rel: string) => readFileSync(join(src, rel), "utf8");

  it("covers every P3-owned file", () => {
    expect(files).toContain("features/jobs/BatchReviewPage.tsx");
    expect(files).toContain("app/SidecarGate.tsx");
    expect(files).not.toContain("features/settings/GeneralSection.tsx");
    files.forEach((f) => expect(existsSync(join(src, f)), f).toBe(true));
  });

  it("imports none of the legacy lib/ui primitives", () => {
    const offenders = files.flatMap((f) => {
      const code = read(f);
      return LEGACY_IMPORTS.filter((mod) => new RegExp(`from\\s+["']${mod}["']`).test(code)).map((mod) => `${f}: ${mod}`);
    });
    expect(offenders).toEqual([]);
  });

  it("uses no legacy class names in className strings", () => {
    const offenders = files.flatMap((f) =>
      classNameStrings(read(f)).flatMap((s) => s.split(/\s+/).filter((cls) => LEGACY_CLASSES.has(cls)).map((cls) => `${f}: ${cls}`)),
    );
    expect(offenders).toEqual([]);
  });

  it("matches only whole legacy classes", () => {
    expect(classNameStrings(`<p className="text-muted bg-primary-tint rounded-button" />`).join(" ").split(/\s+/)
      .filter((c) => LEGACY_CLASSES.has(c))).toEqual([]);
    expect(classNameStrings(`<p className={cn("muted", x && \`button \${y}\`, tone === "primary" && "p-1")} />`))
      .toEqual(["muted", "button  ", "p-1"]);
  });

  it("has no file left in LEGACY_UNTRANSLATED", () => {
    const legacy = new Set<string>(LEGACY_UNTRANSLATED);
    expect(files.map((f) => `src/${f}`).filter((f) => legacy.has(f))).toEqual([]);
  });

  it("deletes app/workspace-settings.css", () => {
    expect(existsSync(join(src, "app/workspace-settings.css"))).toBe(false);
  });
});
