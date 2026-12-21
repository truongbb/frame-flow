import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { SourceLogs } from "@/lib/api/types";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
afterEach(() => vi.useRealTimers());

function apiForLogs() {
  const payload: SourceLogs = { source_id: "s1", truncated: false,
    jobs: [fx.jobView({ kind: "tts", state: "failed", error_code: "TTS_LOCAL_FAILED", error_detail: "Voice failed while loading the model", attempt_history: [{ id: "a1", attempt_number: 1, state: "failed", started_at: "2026-12-16T08:00:00Z", finished_at: "2026-12-16T08:01:00Z", error_code: "TTS_LOCAL_FAILED" }] })],
    entries: [{ id: "l1", timestamp: "2026-12-16T08:01:00Z", job_id: "j1", kind: "tts", attempt: 1, level: "WARNING", message: "NotADirectoryError: model configuration" }, { id: "l2", timestamp: "2026-12-16T08:00:00Z", job_id: "j1", kind: "tts", attempt: 1, level: "INFO", message: "Generating voice · 30%" }],
  };
  return createMockApi().on("GET", "/projects/p1", fx.project({ name: "Demo" }))
    .on("GET", "/sources/s1", fx.sourceDetail())
    .on("GET", "/batches/b1", fx.batchView())
    .on("GET", "/sources/s1/logs", payload);
}

it("adds the fourth source tab, correct batch breadcrumb and video-specific run diagnostics", async () => {
  const app = renderApp({ route: "/projects/p1/sources/s1/logs", api: apiForLogs() });
  await screen.findByText("NotADirectoryError: model configuration");
  const tabs = screen.getByRole("navigation", { name: "Source work areas" });
  expect(within(tabs).getAllByRole("link")).toHaveLength(4);
  expect(within(tabs).getByRole("link", { name: "Logs" })).toHaveAttribute("aria-current", "page");
  const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
  expect(await within(crumbs).findByRole("link", { name: "Batch 1" })).toHaveAttribute("href", "/projects/p1/batches/b1");
  expect(crumbs.textContent).toMatch(/Workspace.*Demo.*Batch 1.*Video/);
  expect(screen.getByText("Voice failed while loading the model", { exact: false })).toBeVisible();
  expect(screen.getByText("Generating voice · 30%")).toBeVisible();
  const logFrame = screen.getByRole("region", { name: "Scrollable run log" });
  expect(logFrame).toHaveAttribute("tabindex", "0");
  expect(within(logFrame).getByText("Generating voice · 30%")).toBeVisible();
  expect(within(logFrame).queryByRole("checkbox", { name: "Warnings and errors only" })).toBeNull();
  await app.user.click(screen.getByRole("checkbox", { name: "Warnings and errors only" }));
  expect(screen.queryByText("Generating voice · 30%")).toBeNull();
  expect(screen.getByText("NotADirectoryError: model configuration")).toBeVisible();
});

it("refreshes logs while mounted and stops polling after leaving", async () => {
  const api = apiForLogs();
  const app = renderApp({ route: "/projects/p1/sources/s1/logs", api });
  await screen.findByText("NotADirectoryError: model configuration");
  fireEvent.click(screen.getByRole("checkbox", { name: "Auto-refresh" }));
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("checkbox", { name: "Auto-refresh" }));
  const count = () => api.calls.filter((c) => c.path === "/sources/s1/logs").length;
  const before = count();
  await act(() => vi.advanceTimersByTimeAsync(3100));
  expect(count()).toBeGreaterThan(before);
  app.unmount();
  const after = count();
  await act(() => vi.advanceTimersByTimeAsync(9000));
  expect(count()).toBe(after);
});
