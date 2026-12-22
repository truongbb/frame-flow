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
