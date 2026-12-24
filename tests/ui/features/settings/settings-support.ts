import { screen } from "@testing-library/react";
import { vi } from "vitest";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import type { HealthResponse } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useModelInstallStore } from "@/features/settings/model-install-store";
import { useSyncStore } from "@/features/jobs/sync-store";

export function resetStores(): void {
  localStorage.setItem("frameflow.model-onboarding.v1", "seen");
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  useSyncStore.getState().reset();
  useModelInstallStore.setState({ jobs: {}, installed: null });
}

export const health = (): HealthResponse => ({
  app_version: "0.1.0", api_version: 1, pid: 1, schema_version: 6, ffmpeg_version: "7.1", ytdlp_version: null,
  ocr: { status: "available", backend: "rapidocr" }, asr: { status: "unavailable", backend: null },
  separation: { status: "unavailable", backend: null }, selected_encoder: "h264_videotoolbox",
  runtime: { executable: "/usr/bin/python3", mechanism: "dev", python_version: "3.12.8", utf8_mode: true }, ffmpeg_source: "path", ffmpeg_integrity: "unpinned", probes_complete: true,
});

/** Every settings section's GET, with defaults that individual tests override with `.on(...)`. */
export function settingsApi(): MockApi {
  return createMockApi()
    .on("GET", "/settings/providers", fx.providers())
    .on("GET", "/settings/source-credentials", [fx.credential(), fx.credential({ platform: "douyin" })])
    .on("GET", "/tools", fx.tools())
    .on("GET", "/models", { models: [] })
    .on("GET", "/health", health())
    .on("GET", "/capabilities", { platform: "darwin", architecture: "arm64", cpu_count: 8, ram_bytes: 17_179_869_184 });
}

export const card = (providerId: string) => screen.findByRole("group", { name: `Provider ${providerId}` });

/**
 * jsdom has no CSS animations, so Radix unmounts a closing dialog at once. This reports an exit animation for a closed
 * alert dialog, which keeps it mounted (as in the app's 200ms fade-out) until `animationend`, so its closing copy can be read.
 */
export function holdClosingAlertDialogs() {
  const real = window.getComputedStyle.bind(window);
  vi.spyOn(window, "getComputedStyle").mockImplementation((el, pseudo) => {
    const style = real(el, pseudo);
    if (el.getAttribute("role") !== "alertdialog") return style;
    return new Proxy(style, {
      get(target, prop) {
        if (prop === "animationName") return el.getAttribute("data-state") === "closed" ? "dialog-exit" : "dialog-enter";
        const value = Reflect.get(target, prop, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
  });
}

/** The alert dialog still in the document (open or closing), read without role filtering. */
export const alertDialogNode = () => document.querySelector<HTMLElement>('[role="alertdialog"]');
