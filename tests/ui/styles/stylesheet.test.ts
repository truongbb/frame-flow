// tests/ui/styles/stylesheet.test.ts
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { compile } from "tailwindcss";
import { describe, expect, it } from "vitest";

const desktop = process.cwd();
const entry = resolve(desktop, "src/styles/index.css");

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
  it("imports Tailwind whole (preflight on) and nothing into a legacy layer", () => {
    const src = readFileSync(entry, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect([...src.matchAll(/@import "([^"]+)"/g)].map((m) => m[1])).toEqual(["tailwindcss", "tw-animate-css"]);
    expect(src).not.toMatch(/layer\(legacy\)|@layer\s+legacy|tailwindcss\/(theme|utilities)\.css|@source not inline\("inline"\)/);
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
    const css = await build(["text-base", "text-md", "h-8", "p-1", "rounded-md", "bg-surface", "dark:bg-surface", "bg-red-500", "text-3xl", "scrollbar-stable", "z-100", "z-110", "inline", "inline-flex"]);
    expect(css).toMatch(/--text-base:\s*13px/);
    expect(css).toMatch(/--text-md:\s*14px/);
    expect(css).toMatch(/--spacing:\s*4px/);
    expect(css).toMatch(/--radius-md:\s*6px/);
    // Utilities read the --color-* token, which carries a literal light value and a dark override.
    expect(css).toMatch(/\.bg-surface\s*\{\s*background-color:\s*var\(--color-surface\)/);
    expect(css).toMatch(/--color-surface:\s*#[0-9a-f]{3,8}/i);
    expect(css).toMatch(/\[data-theme="?dark"?\]\s*\{[^}]*--color-surface:\s*#[0-9a-f]{3,8}/i);
    expect(css).toMatch(/\[data-theme=dark\]/);
    expect(css).not.toMatch(/\.bg-red-500/);
    expect(css).not.toMatch(/\.text-3xl/);
    expect(css).toMatch(/scrollbar-gutter:\s*stable/);
    // Preflight's opening selector list.
    expect(css).toMatch(/\*,\s*::after,\s*::before,\s*::backdrop,\s*::file-selector-button\s*\{/);
    expect(css).toMatch(/\.z-100\s*\{\s*z-index:\s*100/);
    expect(css).toMatch(/\.z-110\s*\{\s*z-index:\s*110/);
    expect(css).toMatch(/\.h-8\s*\{\s*height:\s*calc\(var\(--spacing\)\s*\*\s*8\)/);
    expect(css).not.toMatch(/@layer legacy|\.app-shell/);
    expect(css).toMatch(/(^|[\s{};,])\.inline\s*\{\s*display:\s*inline;?\s*\}/);
    expect(css).toMatch(/\.inline-flex\s*\{\s*display:\s*inline-flex/);
  });
});
