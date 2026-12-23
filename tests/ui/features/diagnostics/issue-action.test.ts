import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { hasMessage, translateIn, type T } from "@/i18n";
import { ISSUE_ACTION_KEYS, issueAction, issueDetail, sortIssues } from "@/features/diagnostics/issues";

const schema = readFileSync(resolve(process.cwd(), "src/lib/api/schema.d.ts"), "utf8");
const codes = [...(/\bDiagnosticCode: ((?:"[^"]+"\s*\|?\s*)+);/.exec(schema)![1].matchAll(/"([^"]+)"/g))].map((m) => m[1]);
const tIn = (locale: "en" | "vi") => Object.assign((k: string, p?: Record<string, string | number>) => translateIn(locale, k as never, p), { plural: () => "" }) as unknown as T;

describe("issueAction", () => {
  it("has exactly one action key per generated DiagnosticCode", () => {
    expect(codes.length).toBeGreaterThan(0);
    expect(codes.filter((c) => !Object.hasOwn(ISSUE_ACTION_KEYS, c))).toEqual([]); // a new engine code with no entry
    expect(Object.keys(ISSUE_ACTION_KEYS).filter((c) => !codes.includes(c))).toEqual([]); // e.g. LOCAL_MODEL_MISSING
    for (const c of codes) expect(hasMessage(ISSUE_ACTION_KEYS[c as keyof typeof ISSUE_ACTION_KEYS])).toBe(true);
  });
  it("translates known codes and keeps unknown engine text", () => {
    expect(issueAction(tIn("en"), "RUNTIME_NOT_UTF8", "raw")).toBe("Reinstall FrameFlow.");
    expect(issueAction(tIn("vi"), "RUNTIME_NOT_UTF8", "raw")).toBe(translateIn("vi", "diagnostics.issueAction.RUNTIME_NOT_UTF8"));
    expect(issueAction(tIn("en"), "LOCAL_MODEL_MISSING", "As received")).toBe("As received");
    expect(issueAction(tIn("en"), "toString", "As received")).toBe("As received");
  });
  it("keeps local provider wording as provider detail", () => {
    const base = { severity: "warning", area: "translation", summary: "Local translation (Ollama) for provider ol: its model is missing.", action: "Run: ollama pull qwen2.5" } as const;
    expect(issueDetail({ ...base, code: "LOCAL_PROVIDER_UNAVAILABLE" })).toBe(`${base.summary} ${base.action}`);
    expect(issueDetail({ ...base, code: "DISK_SPACE_LOW" })).toBeNull();
  });
});

describe("sortIssues", () => {
  it("ranks an unknown severity after info and keeps the known order", () => {
    const issue = (code: string, severity: string) => ({ code, severity, area: "runtime", summary: code, action: "" }) as unknown as Parameters<typeof sortIssues>[0][number];
    const sorted = sortIssues([issue("A", "critical"), issue("B", "info"), issue("C", "error"), issue("D", "warning"), issue("E", "toString")]);
    expect(sorted.map((i) => i.code)).toEqual(["C", "D", "B", "A", "E"]);
  });
});
