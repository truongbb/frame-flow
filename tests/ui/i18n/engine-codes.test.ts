import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { hasMessage, translateIn, type T } from "@/i18n";
import { diagnosticText, ENGINE_TEXT_KEYS, engineText, errorMessage, jobKindLabel, jobStepLabel } from "@/i18n/engine";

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
  it("names the presets that block deleting a library item", () => {
    const details = { presets: ["Douyin 9:16", "YouTube"] };
    expect(errorMessage(t, "LIBRARY_ITEM_IN_USE", "raw", details)).toContain("Douyin 9:16, YouTube");
    expect(errorMessage(vi, "LIBRARY_ITEM_IN_USE", "raw", details)).toContain("Douyin 9:16, YouTube");
    // Without the names the placeholder cannot be filled, so the engine's own text is kept.
    expect(errorMessage(t, "LIBRARY_ITEM_IN_USE", "The library item is used by presets")).toBe("The library item is used by presets");
  });
  it("labels exact, patterned, headed and unknown steps", () => {
    expect(jobStepLabel(t, "Translating")).toBe(translateIn("en", "steps.translating"));
    expect(jobStepLabel(t, "Generating voice · 3 / 10 segments")).toBe(translateIn("en", "steps.generatingVoiceSegments", { done: 3, total: 10 }));
    expect(jobStepLabel(t, "Downloading · 1.2 MB / 3 MB · 5s remaining")).toBe(`${translateIn("en", "steps.downloading")} · 1.2 MB / 3 MB · 5s remaining`);
    expect(jobStepLabel(t, "Some new engine step")).toBe("Some new engine step");
  });
});

const vi = Object.assign((k: string, p?: Record<string, string | number>) => translateIn("vi", k as never, p), { plural: () => "" }) as unknown as T;
const engineRoot = resolve(process.cwd(), "../../engine/frameflow");
const engineSource = readdirSync(engineRoot, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".py"))
  .map((f) => readFileSync(resolve(engineRoot, f), "utf8")).join("\n")
  // A long sentence is written as adjacent literals, one per line.
  .replace(/"\n\s*"/g, "");

describe("engine sentences", () => {
  it("translates everything a running AI says about itself on the video card", () => {
    const view = readFileSync(resolve(engineRoot, "services/source_view.py"), "utf8");
    const labels = ["_RUN_STEP_LABELS", "_JOB_KIND_LABELS"].flatMap((name) =>
      [...new RegExp(`${name} = \\{([^}]*)\\}`).exec(view)![1].matchAll(/: "([^"]+)"/g)].map((m) => m[1]));
    expect(labels.length).toBeGreaterThan(10);
    expect(labels.filter((l) => jobStepLabel(vi, l) === l)).toEqual([]);
  });
  const PAUSED = [
    "Local voice paused: only 2.7 GiB of system memory is available; at least 4 GiB is required for this step. Close memory-heavy apps, then retry this step.",
    "Local translation paused: only 1.0 GiB of storage is free; at least 5 GiB is needed for temporary files and system swap. Free disk space, then retry this step.",
    "Local processing paused: system memory pressure is critical. Close other apps, then retry.",
    "Local voice paused because system memory and disk headroom could not be checked. Check available memory and free storage, then retry this step.",
    "Local voice paused: system swap is nearly full. Close memory-heavy apps and wait for memory pressure to fall; restart the computer if it stays high, then retry this step.",
    "ViZipVoice is not installed. Open Models to install it",
  ];
  it("translates why a queued AI run waits", () => {
    expect(engineText(t, "The AI run was interrupted. Retrying in 5 s (2/5)")).toBe("The AI run was interrupted. Retrying in 5 s (2/5)");
    expect(engineText(vi, "Could not connect to the API endpoint. Retrying in 15 s (2/5)")).toMatch(/Sẽ thử lại sau 15 giây \(lần 2\/5\)$/);
    expect(engineText(vi, "The AI run was interrupted. Retrying in 5 s (2/5)")).toBe("Lượt chạy AI bị gián đoạn. Sẽ thử lại sau 5 giây (lần 2/5)");
  });
  it("are still what the engine sends", () => {
    const sent = (text: string) => engineSource.includes(text) || (text.startsWith("VieNeu-TTS ") && engineSource.includes(text.slice(11)));
    expect(Object.keys(ENGINE_TEXT_KEYS).filter((text) => !sent(text))).toEqual([]);
  });
  it.each(PAUSED)("keeps the English and translates: %s", (text) => {
    expect(engineText(t, text)).toBe(text);
    expect(engineText(vi, text)).not.toBe(text);
    expect(engineText(vi, text)).not.toMatch(/\{|\b(paused|installed)\b/);
  });
  it("keeps the numbers, and unknown or partial sentences as received", () => {
    expect(engineText(vi, PAUSED[0])).toMatch(/2\.7 GiB.*4 GiB/);
    expect(engineText(vi, "Local voice paused: something new.")).toBe("Local voice paused: something new.");
    expect(engineText(vi, "constructor")).toBe("constructor");
  });
  it("translates what a waiting step waits for", () => {
    const step = "Initializing · Waiting for free memory: 2.7 GiB available, 4 GiB needed (30s / 15 min)";
    expect(jobStepLabel(t, step)).toBe(step);
    expect(jobStepLabel(vi, step)).toMatch(/2\.7 GiB.*4 GiB.*30.*15/);
    expect(jobStepLabel(vi, step)).not.toMatch(/Waiting|available/);
    expect(jobStepLabel(vi, "Initializing · Loading something")).toMatch(/ · Loading something$/);
  });
});
