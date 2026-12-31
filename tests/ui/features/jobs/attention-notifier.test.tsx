import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { useLocation } from "react-router";
import { AttentionNotifier } from "@/features/jobs/attention-notifier";
import type { AttentionItem } from "@/features/jobs/attention-model";
import { useNotifyAttention } from "@/features/jobs/attention-settings";
import { SyncContext } from "@/features/jobs/sync-context";
import type { SyncEngine, SyncStatus } from "@/features/jobs/sync-engine";
import { ToastViewport } from "@/lib/ui/notifications";
import { createFakeNative } from "../../support/fake-native";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";

function item(key: string, over: Partial<AttentionItem> = {}): AttentionItem {
  return { project_id: "p1", project_name: "P", source_id: "s1", title: "Clip", kind: "approve", key, ...over };
}

function fakeEngine() {
  const statuses = new Set<(s: SyncStatus) => void>();
  const engine = {
    status: "live" as SyncStatus,
    onJobEvent: () => () => undefined,
    onStatus: (l: (s: SyncStatus) => void) => { statuses.add(l); return () => { statuses.delete(l); }; },
  };
  return { engine: engine as unknown as SyncEngine, poke: () => statuses.forEach((l) => l("live")) };
}

function Where() { const l = useLocation(); return <output data-testid="where">{l.pathname + l.search}</output>; }

let answer: AttentionItem[];
let focused: ReturnType<typeof vi.spyOn>;

function setup() {
  const api = createMockApi().on("GET", "/attention", () => ({ items: answer }));
  const native = createFakeNative();
  const fake = fakeEngine();
  const view = renderWithApi(
    <SyncContext.Provider value={fake.engine}><ToastViewport /><AttentionNotifier /><Where /></SyncContext.Provider>,
    api, native,
  );
  return { api, native, fake, ...view };
}

beforeEach(() => {
  localStorage.clear();
  answer = [];
  useNotifyAttention.setState({ enabled: true });
  focused = vi.spyOn(document, "hasFocus").mockReturnValue(true);
});
afterEach(() => { focused.mockRestore(); });

describe("AttentionNotifier", () => {
  it("does not announce what already waited at start, then toasts a new video with a link to it", async () => {
    answer = [item("old")];
    const { api, fake, user } = setup();
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/attention")).toHaveLength(1));

    answer = [item("old"), item("new", { kind: "approve", source_id: "s2" })];
    act(() => fake.poke());
    expect(await screen.findByText("Video “Clip” is waiting for preview approval")).toBeVisible();
    expect(screen.getAllByText(/waiting for preview approval/)).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/projects/p1/sources/s2/editor?view=approve");
  });

  it("raises an operating-system notification only while the window is not focused", async () => {
    const { api, native, fake } = setup();
    await waitFor(() => expect(api.calls).toHaveLength(1));

    answer = [item("a", { kind: "failed" })];
    act(() => fake.poke());
    await screen.findByText("Video “Clip” needs you to retry");
    expect(native.notified).toEqual([]);

    focused.mockReturnValue(false);
    answer = [item("a", { kind: "failed" }), item("b", { kind: "ai_failed", title: null })];
    act(() => fake.poke());
    await screen.findByText("The AI failed on video “untitled”");
    expect(native.notified).toEqual([["FrameFlow", "The AI failed on video “untitled”"]]);
  });

  it("stays silent and does not ask while the preference is off", async () => {
    useNotifyAttention.setState({ enabled: false });
    const { api, fake } = setup();
    answer = [item("a")];
    act(() => fake.poke());
    await act(async () => { await Promise.resolve(); });
    expect(api.calls).toHaveLength(0);
    expect(screen.queryByText(/waiting for preview approval/)).toBeNull();
  });

  it("summarises a large burst in one toast", async () => {
    const { api, fake } = setup();
    await waitFor(() => expect(api.calls).toHaveLength(1));
    answer = Array.from({ length: 7 }, (_, i) => item(`k${i}`, { source_id: `s${i}`, title: `V${i}` }));
    act(() => fake.poke());
    expect(await screen.findByText("And 3 more videos need you")).toBeVisible();
  });
});
