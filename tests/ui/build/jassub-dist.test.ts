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
