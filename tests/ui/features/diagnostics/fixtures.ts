import type { CapabilitiesResponse, HealthResponse } from "@/lib/api/types";

/** Engine responses shared by the diagnostics data and page tests, checked against the API types. */
export const health = {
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
} satisfies HealthResponse;
export const capabilities = {
  ai_recap_studio: false,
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
      area: "encoder",
      severity: "info",
      summary: "fallback",
      action: "Install encoder",
    },
    {
      code: "FFMPEG_MISSING",
      area: "ffmpeg",
      severity: "error",
      summary: "missing",
      action: "Reinstall FrameFlow",
    },
    {
      code: "DISK_SPACE_LOW",
      area: "storage",
      severity: "warning",
      summary: "low",
      action: "Free disk",
    },
  ],
} satisfies CapabilitiesResponse;
