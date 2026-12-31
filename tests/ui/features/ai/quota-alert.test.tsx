import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { useLocation } from "react-router";
import { QuotaAlert } from "@/features/ai/QuotaAlert";
import { formatWhen, percentLeft, quotaSwitchPath, windowLabel } from "@/features/ai/quota-alert-model";
import { SyncContext } from "@/features/jobs/sync-context";
import type { SyncEngine } from "@/features/jobs/sync-engine";
import type { AIQuotaStatus, JobEvent } from "@/lib/api/types";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";

type Usage = NonNullable<AIQuotaStatus["usage"]>;

function usage(over: Partial<Usage> = {}): Usage {
  return {
    reported: false, source: null, captured_at: null, last_success_at: null, windows: [], requests: null, tokens: null,
    retry_after_s: null, retry_at: null, quota_ids: [], ...over,
  };
}

function status(over: Partial<AIQuotaStatus> = {}): AIQuotaStatus {
  return {
    exhausted: false, connection_id: "c1", label: "Key A", runs_affected: 0, enabled_connections: 2, since: null, usage: usage(), ...over,
  };
}

const EXHAUSTED = { exhausted: true, runs_affected: 1, since: "2026-12-31T10:00:00Z" } as const;

function Where() { const l = useLocation(); return <output data-testid="where">{l.pathname + l.search}</output>; }

let answer: AIQuotaStatus;

function fakeEngine() {
  const listeners = new Set<(e: JobEvent, applied: boolean) => void>();
  const engine = { onJobEvent: (l: (e: JobEvent, applied: boolean) => void) => { listeners.add(l); return () => { listeners.delete(l); }; } };
  return { engine: engine as unknown as SyncEngine, emit: () => listeners.forEach((l) => l({ event_type: "state_changed" } as JobEvent, true)) };
}

function setup() {
  const api = createMockApi()
    .on("GET", "/ai-quota-status", () => answer)
    .on("POST", "/ai-quota-status/check", () => answer);
  const fake = fakeEngine();
  const view = renderWithApi(
    <SyncContext.Provider value={fake.engine}><QuotaAlert /><Where /></SyncContext.Provider>,
    api,
  );
  return { api, fake, ...view };
}

beforeEach(() => { answer = status(); });

describe("QuotaAlert indicator", () => {
  it("is green while quota is available, and never blinks", async () => {
    setup();
    const button = await screen.findByTestId("quota-indicator");
    expect(button).toHaveAttribute("data-state-quota", "available");
    expect(button.className).toContain("text-ok");
    expect(button.className).not.toContain("text-danger");
    expect(button.className).not.toMatch(/animate-/);
    expect(button).toHaveTextContent("Key A");
  });

  it("is red when the connection is out of quota, still without a blink", async () => {
    answer = status(EXHAUSTED);
    setup();
    const button = await screen.findByTestId("quota-indicator");
    expect(button).toHaveAttribute("data-state-quota", "exhausted");
    expect(button.className).toContain("text-danger");
    expect(button.className).not.toMatch(/animate-/);
    expect(button).toHaveTextContent("Out of quota");
  });

  it("shows nothing before an AI connection is chosen", async () => {
    answer = status({ connection_id: null, label: null });
    const { api } = setup();
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/ai-quota-status")).toHaveLength(1));
    expect(screen.queryByTestId("quota-indicator")).toBeNull();
  });

  it("turns green again once the engine reports quota is back", async () => {
    answer = status(EXHAUSTED);
    const { fake } = setup();
    expect(await screen.findByTestId("quota-indicator")).toHaveAttribute("data-state-quota", "exhausted");
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answer = status();
    act(() => fake.emit());
    await act(async () => { await vi.advanceTimersByTimeAsync(1_500); });
    vi.useRealTimers();
    await waitFor(() => expect(screen.getByTestId("quota-indicator")).toHaveAttribute("data-state-quota", "available"));
  });
});

describe("QuotaAlert popover", () => {
  it("shows the windows left with reset times, like the Claude Code and Codex CLIs", async () => {
    answer = status({
      usage: usage({
        reported: true, source: "codex", captured_at: "2026-12-31T10:00:00Z",
        windows: [
          { name: "primary", used_percent: 38, window_minutes: 300, resets_at: "2026-12-31T11:40:00Z" },
          { name: "secondary", used_percent: 20, window_minutes: 10080, resets_at: "2027-01-04T02:00:00Z" },
        ],
      }),
    });
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    expect(await screen.findByText("5-hour window")).toBeVisible();
    expect(screen.getByText(/62% left/)).toBeVisible();
    expect(screen.getByText("Weekly")).toBeVisible();
    expect(screen.getByText(/80% left/)).toBeVisible();
    expect(screen.getByText("Quota available")).toBeVisible();
  });

  it("shows requests and tokens left when the provider counts them", async () => {
    answer = status({
      usage: usage({
        reported: true, source: "openai",
        requests: { limit: 500, remaining: 499, resets_at: null },
        tokens: { limit: null, remaining: 29000, resets_at: null },
      }),
    });
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    expect(await screen.findByText("Requests: 499 of 500 left")).toBeVisible();
    expect(screen.getByText("Tokens: 29,000 left")).toBeVisible();
  });

  it("says the provider has not reported its quota, with the last successful request", async () => {
    answer = status({ usage: usage({ last_success_at: "2026-12-31T09:30:00Z" }) });
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    expect(await screen.findByText("The provider has not reported the remaining quota.")).toBeVisible();
    expect(screen.getByText(/Last successful request:/)).toBeVisible();
  });

  it("says so when no request has succeeded yet", async () => {
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    expect(await screen.findByText("No successful request yet.")).toBeVisible();
  });

  it("reads the quota again with the Check button", async () => {
    const { api, user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    answer = status({ usage: usage({ reported: true, windows: [{ name: "primary", used_percent: 90, window_minutes: 300, resets_at: null }] }) });
    await user.click(await screen.findByRole("button", { name: "Check" }));
    expect(await screen.findByText(/10% left/)).toBeVisible();
    expect(api.calls.some((c) => c.method === "POST" && c.path === "/ai-quota-status/check")).toBe(true);
  });

  it("explains the exhausted state and opens the workflow section when several connections are enabled", async () => {
    answer = status(EXHAUSTED);
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    expect(await screen.findByRole("alert")).toHaveTextContent("AI connection Key A is out of quota. Switch to another AI connection.");
    await user.click(screen.getByRole("button", { name: "Switch connection" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/settings?section=workflow");
  });

  it("opens the AI connections section when there is only one connection", async () => {
    answer = status({ ...EXHAUSTED, enabled_connections: 1 });
    const { user } = setup();
    await user.click(await screen.findByTestId("quota-indicator"));
    await user.click(await screen.findByRole("button", { name: "Switch connection" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/settings?section=ai-connections");
  });
});

describe("quota alert model", () => {
  it("routes by the number of enabled connections", () => {
    expect(quotaSwitchPath({ enabled_connections: 3 })).toBe("/settings?section=workflow");
    expect(quotaSwitchPath({ enabled_connections: 1 })).toBe("/settings?section=ai-connections");
    expect(quotaSwitchPath({ enabled_connections: 0 })).toBe("/settings?section=ai-connections");
  });
  it("names windows by their length and turns used into left", () => {
    expect(windowLabel(300).key).toBe("quotaAlert.window5h");
    expect(windowLabel(10_080).key).toBe("quotaAlert.windowWeekly");
    expect(windowLabel(2_880)).toEqual({ key: "quotaAlert.windowDays", params: { days: 2 } });
    expect(windowLabel(180)).toEqual({ key: "quotaAlert.windowHours", params: { hours: 3 } });
    expect(windowLabel(null).key).toBe("quotaAlert.windowGeneric");
    expect(percentLeft(38)).toBe(62);
    expect(percentLeft(120)).toBe(0);
    expect(percentLeft(null)).toBeNull();
  });
  it("shows the weekday only for another day", () => {
    const now = new Date(2026, 11, 31, 8, 0, 0);
    const same = formatWhen(new Date(2026, 11, 31, 18, 40).toISOString(), now, "en");
    const later = formatWhen(new Date(2027, 0, 4, 9, 0).toISOString(), now, "en");
    expect(same).toMatch(/6:40/);
    expect(later).toMatch(/Mon/);
  });
});
