import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// Vitest runs from apps/desktop (its config lives there).
const read = (rel: string) => readFileSync(resolve(process.cwd(), rel), "utf8");

describe("desktop CSP", () => {
  it("lets <audio> play the blob: URLs the preset editor makes for reference voices", () => {
    const csp: string = JSON.parse(read("src-tauri/tauri.conf.json")).app.security.csp;
    const media = csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("media-src "))!;
    expect(media.split(/\s+/)).toContain("blob:");
    // Images already relied on it; keep both.
    expect(csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("img-src "))!.split(/\s+/)).toContain("blob:");
  });
});
