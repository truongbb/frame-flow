import { describe, expect, it } from "vitest";
import {
  loadDiagnostics,
  diagnosticsReportText,
} from "@/features/diagnostics/loadDiagnostics";
import { sortIssues } from "@/features/diagnostics/issues";
import { createMockApi } from "../../support/mock-api";
import type { SidecarState } from "@/lib/sidecar";
import { capabilities, health } from "./fixtures";

const ready: SidecarState = { state: "ready", port: 5000 };
describe("diagnostics data", () => {
  it("loads health and capabilities independently and sorts issue severity", async () => {
    const api = createMockApi()
      .on("GET", "/health", health)
      .on("GET", "/capabilities", capabilities);
    const s = await loadDiagnostics(api, ready);
    expect(s.health?.ok && s.health.value.runtime.mechanism).toBe("pbs-uv");
    expect(
      s.capabilities?.ok && s.capabilities.value.issues.map((i) => i.code),
    ).toEqual(["CPU_ENCODER_FALLBACK", "FFMPEG_MISSING", "DISK_SPACE_LOW"]);
    if (s.capabilities?.ok)
      expect(
        sortIssues(s.capabilities.value.issues).map((i) => i.code),
      ).toEqual(["FFMPEG_MISSING", "DISK_SPACE_LOW", "CPU_ENCODER_FALLBACK"]);
  });
  it("keeps one section available when the other request fails and redacts tokens", async () => {
    const api = createMockApi()
      .on("GET", "/health", health)
      .fail("GET", "/capabilities", {
        status: 500,
        code: "INTERNAL_ERROR",
        message: "failed",
      });
    const s = await loadDiagnostics(api, ready);
    expect(s.health?.ok).toBe(true);
    expect(s.capabilities?.ok).toBe(false);
    expect(
      diagnosticsReportText({
        ...s,
        sidecar: {
          state: "unavailable",
          reason: "x",
          exit_code: null,
          stderr_tail: ["boom"],
        },
        token:"tok-secret",
      } as typeof s),
    ).not.toContain("tok-secret");
  });
  it("does not call the engine while unavailable", async () => {
    const api = createMockApi();
    const s = await loadDiagnostics(api, {
      state: "unavailable",
      reason: "runtime manifest",
      exit_code: null,
      stderr_tail: [],
    });
    expect(s.health).toBeNull();
    expect(api.calls).toHaveLength(0);
  });
});
