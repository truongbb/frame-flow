import { describe, expect, it, vi } from "vitest";
import {
  loadDiagnostics,
  diagnosticsReportText,
} from "@/features/diagnostics/loadDiagnostics";
import { sortIssues } from "@/features/diagnostics/issues";
import { createMockApi } from "../../support/mock-api";
import type { SidecarState } from "@/lib/sidecar";

const ready: SidecarState = { state: "ready", port: 5000 };
const health = {
  api_version: 1,
  app_version: "0.1",
  ffmpeg_integrity: "verified",
  ffmpeg_source: "bundled",
  ffmpeg_version: "9.1",
  ocr: { status: "available", backend: "rapidocr" },
  asr: { status: "available", backend: "faster-whisper" },
  separation: { status: "unavailable", backend: null },
  pid: 1,
  probes_complete: true,
  runtime: {
    mechanism: "pbs-uv",
    python_version: "3.12",
    executable: "runtime/python",
    utf8_mode: true,
  },
  schema_version: 1,
  selected_encoder: "h264_videotoolbox",
  ytdlp_version: "2026.01.01",
};
const capabilities = {
  platform: "darwin",
  architecture: "arm64",
  cpu_count: 4,
  free_disk_bytes: 10,
  ram_bytes: 20,
  models_dir: "/tmp/models",
  models: [],
  cuda: { status: "unavailable" },
  metal: { status: "available" },
  videotoolbox: { status: "available" },
  issues: [
    {
      code: "CPU_ENCODER_FALLBACK",
      severity: "info",
      summary: "fallback",
      action: "Install encoder",
    },
    {
      code: "FFMPEG_MISSING",
      severity: "error",
      summary: "missing",
      action: "Reinstall FrameFlow",
    },
    {
      code: "DISK_SPACE_LOW",
      severity: "warning",
      summary: "low",
      action: "Free disk",
    },
  ],
};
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
