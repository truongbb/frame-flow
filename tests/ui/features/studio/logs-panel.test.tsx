import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { formatDateTime, formatDurationMs } from "@/i18n/format";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { SourceDetail, SourceLogs } from "@/lib/api/types";
import type { DeepPartial } from "../../support/fixtures";
import { fx } from "../../support/fixtures";
import { renderStudio, studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
afterEach(() => vi.useRealTimers());

const WARN_AT = "2026-12-16T08:01:00Z";
const INFO_AT = "2026-12-16T08:00:00Z";

function logsPayload(): SourceLogs {
  return { source_id: "s1", truncated: false,
    jobs: [fx.jobView({ kind: "tts", state: "failed", step: "Translating", started_at: INFO_AT, finished_at: WARN_AT, updated_at: WARN_AT,
      error_code: "TTS_LOCAL_FAILED", error_detail: "Voice failed while loading the model",
      attempt_history: [{ id: "a1", attempt_number: 1, state: "failed", started_at: INFO_AT, finished_at: WARN_AT, error_code: "TTS_LOCAL_FAILED" }] })],
    entries: [
      { id: "l1", timestamp: WARN_AT, job_id: "j1", kind: "tts", attempt: 1, level: "WARNING", message: "NotADirectoryError: model configuration" },
      { id: "l2", timestamp: INFO_AT, job_id: "j1", kind: "tts", attempt: 1, level: "INFO", message: "Generating voice · 30%" },
    ],
  };
}

function apiForLogs(o: { detail?: DeepPartial<SourceDetail>; logs?: SourceLogs } = {}) {
  return studioApi({ detail: { source: { batch_id: "b1", title: "Clip 1" }, ...o.detail } })
    .on("GET", "/projects/p1", fx.project({ name: "Demo" }))
    .on("GET", "/batches/b1", fx.batchView())
    .on("GET", "/sources/s1/logs", o.logs ?? logsPayload());
}

describe("logs panel", () => {
  it("shows video-specific run diagnostics with timestamps and the batch breadcrumb", async () => {
    const { user } = renderStudio({ api: apiForLogs(), panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    expect(screen.getByRole("button", { name: "Logs" })).toHaveAttribute("aria-pressed", "true");
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(await within(crumbs).findByRole("link", { name: "Batch 1" })).toHaveAttribute("href", "/projects/p1/batches/b1");
    expect(crumbs.textContent).toMatch(/Demo.*Batch 1.*Clip 1/);

    const steps = screen.getByRole("region", { name: "Step history" });
    expect(within(steps).getByText("Voice")).toBeVisible();                                   // jobs.kinds.tts
    expect(within(steps).getAllByText("Failed").length).toBeGreaterThan(0);                  // jobs.states.failed
    expect(within(steps).getAllByText("The local voice model failed.", { exact: false })[0]).toBeVisible(); // errors.TTS_LOCAL_FAILED
    expect(within(steps).getByText("Voice failed while loading the model", { exact: false })).toBeVisible();
    expect(within(steps).getByText("Step: Translating")).toBeVisible();                     // the vi test proves it is translated
    expect(within(steps).getAllByText("TTS_LOCAL_FAILED")).toHaveLength(2);                  // known codes keep the raw code: job and attempt
    expect(within(steps).getByText(`Duration ${formatDurationMs(60_000, "en")}`, { exact: false })).toBeVisible();
    const updated = steps.querySelector(`time[datetime="${WARN_AT}"]`);
    expect(updated).toHaveTextContent(formatDateTime(WARN_AT, "en"));

    const logFrame = screen.getByRole("region", { name: "Scrollable run log" });
    expect(logFrame).toHaveAttribute("tabindex", "0");
    expect(within(logFrame).getByText("Generating voice · 30%")).toBeVisible();
    expect(within(logFrame).getByText("Warning")).toBeVisible();
    expect(logFrame.querySelector(`time[datetime="${INFO_AT}"]`)).toHaveTextContent(formatDateTime(INFO_AT, "en"));
    expect(within(logFrame).queryByRole("checkbox", { name: "Warnings and errors" })).toBeNull();
    await user.click(screen.getByRole("checkbox", { name: "Warnings and errors" }));
    expect(screen.queryByText("Generating voice · 30%")).toBeNull();
    expect(screen.getByText("NotADirectoryError: model configuration")).toBeVisible();
  });

  it("refreshes logs while the panel is open and stops polling on another panel", async () => {
    const api = apiForLogs();
    renderStudio({ api, panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    const autoRefresh = screen.getByRole("switch", { name: "Auto-refresh" });
    expect(autoRefresh).toBeChecked();
    fireEvent.click(autoRefresh);
    expect(autoRefresh).not.toBeChecked();
    vi.useFakeTimers();
    fireEvent.click(autoRefresh);
    const count = () => api.calls.filter((c) => c.path === "/sources/s1/logs").length;
    const before = count();
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(count()).toBeGreaterThan(before);
    fireEvent.click(screen.getByRole("button", { name: "Regions & masks" }));
    await act(() => vi.advanceTimersByTimeAsync(100));
    const after = count();
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(count()).toBe(after);
  });

  it("refreshes on demand and does not poll while auto-refresh is off", async () => {
    const api = apiForLogs();
    const { user } = renderStudio({ api, panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    const count = () => api.calls.filter((c) => c.path === "/sources/s1/logs").length;
    await user.click(screen.getByRole("switch", { name: "Auto-refresh" }));
    const before = count();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await vi.waitFor(() => expect(count()).toBe(before + 1));
    vi.useFakeTimers();
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(count()).toBe(before + 1);
  });

  it("skips the poll while the document is hidden", async () => {
    const api = apiForLogs();
    renderStudio({ api, panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    const count = () => api.calls.filter((c) => c.path === "/sources/s1/logs").length;
    vi.useFakeTimers();
    // The interval is (re)armed by an effect; let it re-arm under fake timers before hiding the document.
    fireEvent.click(screen.getByRole("switch", { name: "Auto-refresh" }));
    fireEvent.click(screen.getByRole("switch", { name: "Auto-refresh" }));
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    try {
      const before = count();
      await act(() => vi.advanceTimersByTimeAsync(3100));
      expect(count()).toBe(before);
    } finally {
      delete (document as { visibilityState?: unknown }).visibilityState;
    }
    expect(document.visibilityState).toBe("visible");
    const before = count();
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(count()).toBeGreaterThan(before);
  });

  it("keeps Refresh focusable while an auto-refresh loads, and marks it unavailable during a manual reload", async () => {
    const api = apiForLogs();
    renderStudio({ api, panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    const refresh = screen.getByRole("button", { name: "Refresh" });
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("switch", { name: "Auto-refresh" }));
    fireEvent.click(screen.getByRole("switch", { name: "Auto-refresh" }));
    refresh.focus();
    const poll = api.defer("GET", "/sources/s1/logs");
    await act(() => vi.advanceTimersByTimeAsync(3100));                                      // the poll is now in flight
    expect(refresh).toBeEnabled();
    expect(refresh).not.toHaveAttribute("aria-disabled", "true");
    expect(refresh).toHaveFocus();
    await act(async () => { poll.resolve(logsPayload()); await vi.advanceTimersByTimeAsync(0); });
    fireEvent.click(screen.getByRole("switch", { name: "Auto-refresh" }));                    // off: only the manual reload runs
    const manual = api.defer("GET", "/sources/s1/logs");
    fireEvent.click(refresh);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(refresh).toHaveAttribute("aria-disabled", "true");
    expect(refresh).toBeEnabled();
    expect(refresh).toHaveFocus();
    const count = () => api.calls.filter((c) => c.path === "/sources/s1/logs").length;
    const pending = count();
    fireEvent.click(refresh);                                                                 // ignored while it loads
    expect(count()).toBe(pending);
    await act(async () => { manual.resolve(logsPayload()); await vi.advanceTimersByTimeAsync(0); });
    expect(refresh).not.toHaveAttribute("aria-disabled", "true");
  });

  it("formats timestamps with the active locale", async () => {
    renderStudio({ api: apiForLogs(), panel: "logs", locale: "vi" });
    await screen.findByText("NotADirectoryError: model configuration");
    const logFrame = screen.getByRole("region", { name: "Nhật ký chạy (cuộn được)" });
    expect(logFrame.querySelector(`time[datetime="${INFO_AT}"]`)).toHaveTextContent(formatDateTime(INFO_AT, "vi"));
    expect(document.querySelector(`time[datetime="${WARN_AT}"]`)).toHaveTextContent(formatDateTime(WARN_AT, "vi"));
    expect(formatDateTime(INFO_AT, "vi")).not.toBe(formatDateTime(INFO_AT, "en"));
    expect(screen.getAllByText("Mô hình giọng nói cục bộ gặp lỗi.", { exact: false })[0]).toBeVisible();
    expect(screen.getByRole("switch", { name: "Tự làm mới" })).toBeChecked();
    expect(screen.getByText("Bước: Đang dịch")).toBeVisible();                                // steps.translating via jobStepLabel
    expect(screen.getByRole("checkbox", { name: "Cảnh báo và lỗi" })).toBeInTheDocument();
  });

  it("shows unknown engine text as received", async () => {
    const logs: SourceLogs = { source_id: "s1", truncated: true,
      jobs: [fx.jobView({ kind: "mystery_kind" as never, state: "limbo" as never, step: "Doing a new thing", error_code: "NEW_ENGINE_CODE", error_detail: "raw detail",
        attempt_history: [{ id: "a1", attempt_number: 2, state: "outcome_unknown", started_at: INFO_AT, finished_at: null, error_code: null }] })],
      entries: [{ id: "l1", timestamp: "not-a-date", job_id: "j1", kind: "mystery_kind", attempt: 2, level: "TRACE", message: "raw line" }],
    };
    const { user } = renderStudio({ api: apiForLogs({ logs }), panel: "logs" });
    await screen.findByText("raw line");
    const steps = screen.getByRole("region", { name: "Step history" });
    await user.click(within(steps).getByText("mystery_kind"));                              // not failed: the run starts collapsed
    expect(within(steps).getByText("mystery_kind")).toBeVisible();
    expect(within(steps).getByText("limbo")).toBeVisible();
    expect(within(steps).getByText("Doing a new thing", { exact: false })).toBeVisible();
    expect(within(steps).getByText("NEW_ENGINE_CODE", { exact: false })).toBeVisible();
    expect(within(steps).getByText("outcome_unknown", { exact: false })).toBeVisible();
    const logFrame = screen.getByRole("region", { name: "Scrollable run log" });
    expect(within(logFrame).getByText("TRACE")).toBeVisible();
    expect(within(logFrame).getByText("not-a-date")).toBeVisible();
    expect(within(logFrame).getByText("mystery_kind", { exact: false })).toBeVisible();
    expect(screen.getByText("Showing recent history and log records.")).toBeVisible();
    expect(document.body.textContent).not.toMatch(/studio\.logs\./);
  });

  it("stays usable while the AI holds the video", async () => {
    renderStudio({ api: apiForLogs({ detail: { workflow_status: "ai_running" } }), panel: "logs" });
    await screen.findByText("NotADirectoryError: model configuration");
    expect(screen.getByRole("switch", { name: "Auto-refresh" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
    expect(screen.getByRole("checkbox", { name: "Warnings and errors" })).toBeEnabled();
  });
});
