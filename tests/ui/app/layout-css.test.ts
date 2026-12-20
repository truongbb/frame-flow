import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// Vitest runs from apps/desktop (its config lives there).
const read = (rel: string) => readFileSync(resolve(process.cwd(), rel), "utf8");
/** Declarations of the first rule whose selector list is exactly `selector`. */
function rule(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\#]/g, "\\$&");
  const m = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!m) throw new Error(`no rule for ${selector}`);
  return m[1];
}

describe("desktop CSP", () => {
  it("lets <audio> play the blob: URLs the preset editor makes for reference voices", () => {
    const csp: string = JSON.parse(read("src-tauri/tauri.conf.json")).app.security.csp;
    const media = csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("media-src "))!;
    expect(media.split(/\s+/)).toContain("blob:");
    // Images already relied on it; keep both.
    expect(csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("img-src "))!.split(/\s+/)).toContain("blob:");
  });
});

describe("layout CSS", () => {
  it("top-aligns the Settings → Workflow fields so help text never shifts its neighbours", () => {
    const css = read("src/app/workspace-settings.css");
    expect(rule(css, "#settings-workflow .workflow-limits")).toMatch(/align-items:\s*start/);
    expect(rule(css, "#settings-workflow .mode-options")).toMatch(/width:\s*100%/);
  });
  it("keeps the preset editor actions sticky and the form responsive", () => {
    const css = read("src/app/ui.css");
    const bar = rule(css, ".preset-editor-bar");
    expect(bar).toMatch(/position:\s*sticky/);
    expect(bar).toMatch(/background:\s*var\(--bg\)/);
    expect(rule(css, ".preset-editor-grid")).toMatch(/grid-template-columns:\s*repeat\(auto-fit,\s*minmax\(min\(100%,\s*\d+px\),\s*1fr\)\)/);
  });
});
