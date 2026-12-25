import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SyncEngine } from "@/features/jobs/sync-engine";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeEvents } from "../../support/fake-events";
import { fx } from "../../support/fixtures";

async function flush() { for (let i = 0; i < 20; i++) await Promise.resolve(); }
function setup(opts?: { project?: () => string | null; refresh?: () => Promise<void>; api?: MockApi }) {
  const api = opts?.api ?? createMockApi();
  const events = createFakeEvents();
  const refreshConnection = vi.fn(opts?.refresh ?? (() => Promise.resolve()));
  const engine = new SyncEngine({
    api, conn: { ws_url: "ws://127.0.0.1:5000/events", token: "tok" }, connect: events.connect,
    projectId: opts?.project ?? (() => "p1"), refreshConnection, pollIntervalMs: 15_000,
  });
  return { api, events, engine, refreshConnection };
}
const gets = (api: MockApi, path: string) => api.calls.filter((c) => c.method === "GET" && c.path === path).length;

beforeEach(() => { useSyncStore.getState().reset(); vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("SyncEngine reconnect protocol", () => {
  it("polls a tracked job to review when no websocket event arrives", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 2, state: "queued" }));
    const untrack = engine.trackJob("j1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 5, state: "waiting_review", error_code: "DEPENDENCIES_STALE" }));
    await vi.advanceTimersByTimeAsync(15_000);
    expect(useSyncStore.getState().jobs.j1).toMatchObject({ revision: 5, state: "waiting_review" });
    expect(gets(api, "/jobs/j1")).toBe(2);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(gets(api, "/jobs/j1")).toBe(2);
    untrack();
    engine.stop();
  });

  it("sends no GET before authentication and GETs tracked state after it", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView());
    engine.trackBatch("b1");
    engine.start();
    expect(api.calls).toHaveLength(0);
    expect(engine.status).toBe("connecting");
    events.sockets[0].authenticate();
    await flush();
    expect(api.calls[0]).toMatchObject({ method: "GET", path: "/batches/b1", projectId: "p1" });
    expect(engine.status).toBe("live");
  });

  it("discards an older GET response that resolves after a newer event", async () => {
    const { api, events, engine } = setup();
    engine.trackJob("j1");
    const d1 = api.defer("GET", "/jobs/j1");
    engine.start();
    events.sockets[0].authenticate();
    d1.resolve(fx.jobView({ revision: 2, state: "running" }));
    await flush();
    expect(engine.status).toBe("live");
    const d2 = api.defer("GET", "/jobs/j1");
    const refetch = engine.refetchJob("j1");
    events.sockets[0].emit({ job_id: "j1", job_revision: 4, state: "running", progress: 0.5 });
    d2.resolve(fx.jobView({ revision: 3, state: "queued" }));
    await refetch;
    expect(useSyncStore.getState().jobs.j1).toMatchObject({ revision: 4, state: "running", progress: 0.5 });
  });

  it("applies a terminal event buffered during the initial GET and refetches the batch", async () => {
    const { api, events, engine } = setup();
    engine.trackBatch("b1");
    const d = api.defer("GET", "/batches/b1");
    engine.start();
    events.sockets[0].authenticate();
    events.sockets[0].emit({ job_id: "j1", job_revision: 3, state: "completed", batch_id: "b1", batch_revision: 2 });
    await flush();
    expect(useSyncStore.getState().jobs.j1).toBeUndefined();
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 3, state: "completed" }));
    const second = api.defer("GET", "/batches/b1");
    d.resolve(fx.batchView({ batch: { revision: 1, status: "running" }, sources: [fx.batchItem({ review: { state: "processing", job_id: "j1", job_state: "running", job_revision: 2 } })] }));
    await flush();
    expect(useSyncStore.getState().jobs.j1.state).toBe("completed");
    expect(gets(api, "/jobs/j1")).toBe(1);
    expect(gets(api, "/batches/b1")).toBe(2);
    second.resolve(fx.batchView({ batch: { revision: 2, status: "completed" }, sources: [fx.batchItem({ review: { state: "ready", job_id: "j1", job_state: "completed", job_revision: 3 } })] }));
    await flush();
    expect(useSyncStore.getState().batches.b1.view.sources[0].review.state).toBe("ready");
  });

  it("refetches the job and batch once for a burst of terminal events (single-flight)", async () => {
    const { api, events, engine } = setup();
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    const d = api.defer("GET", "/jobs/j1");
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 5, state: "failed" }));
    api.on("GET", "/batches/b1", fx.batchView());
    for (const rev of [3, 4, 5]) events.sockets[0].emit({ job_id: "j1", job_revision: rev, state: "failed", batch_id: "b1" });
    d.resolve(fx.jobView({ revision: 3, state: "failed" }));
    await flush();
    expect(gets(api, "/jobs/j1")).toBe(2);
    expect(gets(api, "/batches/b1")).toBe(2);
  });

  it("does not GET on progress events whose batch_revision is not newer", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 4 } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].emit({ job_id: "j1", job_revision: 2, state: "running", batch_id: "b1", batch_revision: 4, progress: 0.2 });
    await flush();
    expect(api.calls).toHaveLength(1);
  });

  it("refetches the batch when an event carries a newer batch_revision", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 4 } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].emit({ job_id: "j1", job_revision: 2, state: "running", batch_id: "b1", batch_revision: 5 });
    await flush();
    expect(gets(api, "/batches/b1")).toBe(2);
  });

  it("polls a non-terminal batch every 15 s and stops when it becomes terminal", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 1, status: "running" } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    await vi.advanceTimersByTimeAsync(14_999);
    expect(gets(api, "/batches/b1")).toBe(1);
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 2, status: "completed" } }));
    await vi.advanceTimersByTimeAsync(1);
    expect(gets(api, "/batches/b1")).toBe(2);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(gets(api, "/batches/b1")).toBe(2);
  });

  it("keeps polling a needs_review batch", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 1, status: "needs_review" } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(gets(api, "/batches/b1")).toBe(3);
  });

  it("poll responses obey the revision rule", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 5, status: "running", input_count: 2 } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 4, status: "running", input_count: 9 } }));
    await vi.advanceTimersByTimeAsync(15_000);
    expect(useSyncStore.getState().batches.b1.view.batch.input_count).toBe(2);
  });

  it("reconnects with backoff and repeats the full protocol after a drop", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 1 } }));
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].drop(1006);
    expect(engine.status).toBe("reconnecting");
    await vi.advanceTimersByTimeAsync(999);
    expect(events.sockets).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(events.sockets).toHaveLength(2);
    const d = api.defer("GET", "/batches/b1");
    events.sockets[1].authenticate();
    events.sockets[1].emit({ job_id: "j9", job_revision: 7, state: "running" });
    await flush();
    expect(useSyncStore.getState().jobs.j9).toBeUndefined();
    d.resolve(fx.batchView({ batch: { revision: 2 } }));
    await flush();
    expect(useSyncStore.getState().jobs.j9.revision).toBe(7);
    expect(engine.status).toBe("live");
    // A successful sync resets the backoff; consecutive failures walk 1 s, 2 s, 5 s, 10 s, 10 s.
    events.sockets[1].drop(1011);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(events.sockets).toHaveLength(3);
    for (const [i, delay] of [[3, 2_000], [4, 5_000], [5, 10_000], [6, 10_000]] as const) {
      events.sockets[i - 1].drop(1006);
      await vi.advanceTimersByTimeAsync(delay - 1);
      expect(events.sockets).toHaveLength(i);
      await vi.advanceTimersByTimeAsync(1);
      expect(events.sockets).toHaveLength(i + 1);
    }
  });

  it("keeps a batch asked for during the reconnect sync over the sync's older answer", async () => {
    const { api, events, engine } = setup();
    const answer = (revision: number, exportable: boolean) => fx.batchView({ batch: { revision }, sources: [fx.batchItem({ review: { state: "ready", exportable } })] });
    const shown = () => useSyncStore.getState().batches.b1.view.sources[0].review.exportable;
    engine.trackBatch("b1");
    engine.trackJob("j1");
    const older = api.defer("GET", "/batches/b1");
    const job = api.defer("GET", "/jobs/j1");
    engine.start();
    events.sockets[0].authenticate();
    older.resolve(answer(2, false));
    api.on("GET", "/batches/b1", answer(2, true));
    await engine.refetchBatch("b1");
    expect(shown()).toBe(true);
    job.resolve(fx.jobView({ revision: 1, state: "completed" }));   // only now does the sync apply its answers
    await flush();
    expect(engine.status).toBe("live");
    expect(shown()).toBe(true);
    engine.stop();
  });

  it("calls refreshConnection before reconnecting after 4401", async () => {
    const { events, engine, refreshConnection } = setup();
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].drop(4401);
    expect(engine.status).toBe("reconnecting");
    expect(refreshConnection).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(events.sockets).toHaveLength(1);
  });

  it.each([4403, 4408])("stops automatic reconnect and exposes protocol error %s", async (code) => {
    const { events, engine } = setup();
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].drop(code);
    expect(engine.status).toBe("error");
    expect(engine.error).toMatchObject({ code });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(events.sockets).toHaveLength(1);
  });

  it("reconnects/refetches once after 4409 then reports repeated overflow without looping", async () => {
    const { api, events, engine } = setup();
    api.on("GET", "/batches/b1", fx.batchView());
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].drop(4409);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(events.sockets).toHaveLength(2);
    events.sockets[1].authenticate();
    await flush();
    expect(gets(api, "/batches/b1")).toBe(2);
    events.sockets[1].drop(4409);
    expect(engine.status).toBe("error");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(events.sockets).toHaveLength(2);
  });

  it.each([401, 404, 503])("never drains events or reports live after failed initial GET %s", async (status) => {
    const { api, events, engine, refreshConnection } = setup();
    api.fail("GET", "/batches/b1", { status, code: status === 404 ? "NOT_FOUND" : status === 401 ? "UNAUTHORIZED" : "INTERNAL_ERROR" });
    engine.trackBatch("b1");
    engine.start();
    events.sockets[0].authenticate();
    events.sockets[0].emit({ job_id: "j1", job_revision: 2, state: "running" });
    await flush();
    expect(engine.status).not.toBe("live");
    expect(useSyncStore.getState().jobs.j1).toBeUndefined();
    if (status === 401) expect(refreshConnection).toHaveBeenCalledTimes(1);
    if (status === 404) { expect(engine.status).toBe("error"); expect(engine.error).toMatchObject({ code: "NOT_FOUND" }); }
    if (status === 503) {
      expect(engine.status).toBe("reconnecting");
      await vi.advanceTimersByTimeAsync(1_000);
      expect(events.sockets).toHaveLength(2);
    }
  });

  it("ignores old success, rejection and dirty follow-up after engine replacement or project switch", async () => {
    let project: string | null = "p1";
    const { api, events, engine } = setup({ project: () => project });
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    const d = api.defer("GET", "/jobs/j1");
    const p = engine.refetchJob("j1");
    void engine.refetchJob("j1"); // marks dirty
    project = "p2";
    engine.projectChanged();
    d.resolve(fx.jobView({ revision: 9, state: "completed" }));
    await p;
    await flush();
    expect(useSyncStore.getState().jobs.j1).toBeUndefined();
    expect(gets(api, "/jobs/j1")).toBe(1);
    const d2 = api.defer("GET", "/jobs/j2");
    const p2 = engine.refetchJob("j2");
    engine.stop();
    d2.resolve(fx.jobView({ id: "j2", revision: 3 }));
    await p2;
    expect(useSyncStore.getState().jobs.j2).toBeUndefined();
    expect(engine.status).toBe("stopped");
  });

  it("reruns the initial sync for the new project when the project changes during it", async () => {
    let project: string | null = "p1";
    const { api, events, engine } = setup({ project: () => project });
    engine.trackBatch("b1");
    const stale = api.defer("GET", "/batches/b1");
    engine.start();
    events.sockets[0].authenticate();
    events.sockets[0].emit({ job_id: "j1", job_revision: 2, state: "running", project_id: "p2" });
    await flush();
    project = "p2";
    api.on("GET", "/batches/b1", fx.batchView({ batch: { project_id: "p2", revision: 3 } }));
    engine.projectChanged();
    stale.resolve(fx.batchView({ batch: { revision: 1 } }));
    await flush();
    expect(engine.status).toBe("live");
    expect(api.calls.filter((c) => c.path === "/batches/b1").map((c) => c.projectId)).toEqual(["p1", "p2"]);
    expect(useSyncStore.getState().batches.b1.revision).toBe(3);
    expect(useSyncStore.getState().jobs.j1.revision).toBe(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(gets(api, "/batches/b1")).toBe(3);
  });

  it("skips GET /jobs when no project is open but still applies events", async () => {
    const { api, events, engine } = setup({ project: () => null });
    engine.trackJob("t1");
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].emit({ job_id: "t1", job_revision: 3, state: "completed", project_id: null });
    await flush();
    expect(api.calls).toHaveLength(0);
    expect(useSyncStore.getState().jobs.t1.state).toBe("completed");
  });

  it("stop() closes the socket, clears timers and ignores late GET results", async () => {
    const { api, events, engine } = setup();
    engine.trackBatch("b1");
    const d = api.defer("GET", "/batches/b1");
    engine.start();
    events.sockets[0].authenticate();
    engine.stop();
    expect(events.sockets[0].closed).toBe(true);
    d.resolve(fx.batchView());
    await flush();
    expect(useSyncStore.getState().batches.b1).toBeUndefined();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(api.calls).toHaveLength(1);
    expect(engine.status).toBe("stopped");
  });

  it("notifies job event listeners with the applied flag after revision filtering", async () => {
    const { events, engine } = setup();
    const seen: [number, boolean][] = [];
    engine.onJobEvent((e, applied) => seen.push([e.job_revision, applied]));
    engine.start();
    events.sockets[0].authenticate();
    await flush();
    events.sockets[0].emit({ job_id: "j1", job_revision: 2 });
    events.sockets[0].emit({ job_id: "j1", job_revision: 1 });
    expect(seen).toEqual([[2, true], [1, false]]);
  });
});
