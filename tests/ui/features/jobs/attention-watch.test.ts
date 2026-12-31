import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionItem } from "@/features/jobs/attention-model";
import { startAttentionWatch, type WatchEngine } from "@/features/jobs/attention-watch";
import type { JobEvent } from "@/lib/api/types";
import type { SyncStatus } from "@/features/jobs/sync-engine";

function item(key: string): AttentionItem {
  return { project_id: "p1", project_name: "P", source_id: `s-${key}`, title: "Clip", kind: "approve", key };
}

function fakeEngine(status: SyncStatus = "live") {
  const events = new Set<(e: JobEvent, applied: boolean) => void>();
  const statuses = new Set<(s: SyncStatus) => void>();
  const engine: WatchEngine & { status: SyncStatus } = {
    status,
    onJobEvent: (l) => { events.add(l); return () => { events.delete(l); }; },
    onStatus: (l) => { statuses.add(l); return () => { statuses.delete(l); }; },
  };
  return {
    engine,
    emit: (event_type: string) => events.forEach((l) => l({ event_type } as JobEvent, true)),
    setStatus: (s: SyncStatus) => { engine.status = s; statuses.forEach((l) => l(s)); },
    listeners: () => events.size + statuses.size,
  };
}

let answer: AttentionItem[];
const load = vi.fn(() => Promise.resolve(answer.map((i) => ({ ...i }))));

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  load.mockClear();
  answer = [];
});
afterEach(() => { vi.useRealTimers(); });

describe("startAttentionWatch", () => {
  it("seeds silently on the first answer, then reports new occurrences once", async () => {
    answer = [item("a")];
    const fake = fakeEngine();
    const onFresh = vi.fn();
    startAttentionWatch({ engine: fake.engine, load, onFresh });
    await vi.advanceTimersByTimeAsync(0);
    expect(load).toHaveBeenCalledTimes(1);
    expect(onFresh).not.toHaveBeenCalled();

    answer = [item("a"), item("b")];
    await vi.advanceTimersByTimeAsync(30_000);
    expect(onFresh).toHaveBeenCalledTimes(1);
    expect(onFresh.mock.calls[0][0].map((i: AttentionItem) => i.key)).toEqual(["b"]);

    await vi.advanceTimersByTimeAsync(30_000);
    expect(onFresh).toHaveBeenCalledTimes(1);
    expect(JSON.parse(localStorage.getItem("frameflow.attentionSeen") ?? "[]").sort()).toEqual(["a", "b"]);
  });

  it("notifies again for a key that went away and came back", async () => {
    answer = [item("a")];
    const fake = fakeEngine();
    const onFresh = vi.fn();
    startAttentionWatch({ engine: fake.engine, load, onFresh });
    await vi.advanceTimersByTimeAsync(0);
    answer = [];
    await vi.advanceTimersByTimeAsync(30_000);
    answer = [item("a")];
    await vi.advanceTimersByTimeAsync(30_000);
    expect(onFresh).toHaveBeenCalledTimes(1);
  });

  it("refetches one second after job state events, once for a burst, and ignores other events", async () => {
    const fake = fakeEngine();
    startAttentionWatch({ engine: fake.engine, load, onFresh: vi.fn(), throttleMs: 0 });
    await vi.advanceTimersByTimeAsync(0);
    load.mockClear();
    fake.emit("progress");
    await vi.advanceTimersByTimeAsync(2_000);
    expect(load).not.toHaveBeenCalled();
    fake.emit("state_changed");
    fake.emit("state_changed");
    await vi.advanceTimersByTimeAsync(999);
    expect(load).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("refetches after job events at most once per ten seconds, while the poll keeps its own cadence", async () => {
    const fake = fakeEngine();
    startAttentionWatch({ engine: fake.engine, load, onFresh: vi.fn() });
    await vi.advanceTimersByTimeAsync(0);
    expect(load).toHaveBeenCalledTimes(1); // t=0
    await vi.advanceTimersByTimeAsync(2_000);
    fake.emit("state_changed"); // t=2s: held back until ten seconds after the last fetch
    await vi.advanceTimersByTimeAsync(7_999);
    expect(load).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledTimes(2); // t=10s
    fake.emit("state_changed"); // t=10s again: the next one waits until t=20s
    await vi.advanceTimersByTimeAsync(9_999);
    expect(load).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(10_000); // the 30 s poll still fires
    expect(load).toHaveBeenCalledTimes(4);
  });

  it("fetches when the connection becomes live, and not before", async () => {
    const fake = fakeEngine("connecting");
    startAttentionWatch({ engine: fake.engine, load, onFresh: vi.fn(), pollMs: 1_000_000 });
    await vi.advanceTimersByTimeAsync(0);
    expect(load).not.toHaveBeenCalled();
    fake.setStatus("live");
    await vi.advanceTimersByTimeAsync(0);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("keeps going after a failed request and stops cleanly", async () => {
    const fake = fakeEngine();
    const onFresh = vi.fn();
    load.mockRejectedValueOnce(new Error("engine restarting"));
    const stop = startAttentionWatch({ engine: fake.engine, load, onFresh });
    await vi.advanceTimersByTimeAsync(0);
    answer = [item("a")];
    await vi.advanceTimersByTimeAsync(30_000);
    expect(load).toHaveBeenCalledTimes(2);
    stop();
    expect(fake.listeners()).toBe(0);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("does not run two requests at once", async () => {
    const fake = fakeEngine();
    let release!: (items: AttentionItem[]) => void;
    const slow = vi.fn(() => new Promise<AttentionItem[]>((resolve) => { release = resolve; }));
    startAttentionWatch({ engine: fake.engine, load: slow, onFresh: vi.fn() });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(slow).toHaveBeenCalledTimes(1);
    fake.setStatus("live");
    await vi.advanceTimersByTimeAsync(0);
    expect(slow).toHaveBeenCalledTimes(1);
    release([]);
    await vi.advanceTimersByTimeAsync(0);
    expect(slow).toHaveBeenCalledTimes(2);
  });

  it("treats a previous run's announced keys as already known", async () => {
    localStorage.setItem("frameflow.attentionSeen", JSON.stringify(["a"]));
    answer = [item("a"), item("b")];
    const onFresh = vi.fn();
    startAttentionWatch({ engine: fakeEngine().engine, load, onFresh });
    await vi.advanceTimersByTimeAsync(0);
    expect(onFresh.mock.calls[0][0].map((i: AttentionItem) => i.key)).toEqual(["b"]);
  });
});
