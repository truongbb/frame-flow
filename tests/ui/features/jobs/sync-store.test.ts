import { beforeEach, describe, expect, it } from "vitest";
import { useSyncStore } from "@/features/jobs/sync-store";
import { fx } from "../../support/fixtures";

beforeEach(() => useSyncStore.getState().reset());
describe("revision store", () => {
  it("applies a newer job event and ignores an older or equal one", () => {
    const s = useSyncStore.getState();
    expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 3, state: "running" }))).toBe(true);
    expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 2, state: "queued" }))).toBe(false);
    expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 3, state: "failed" }))).toBe(false);
    expect(useSyncStore.getState().jobs.j.state).toBe("running");
  });
  it("keeps when an automatic retry is due, whichever of the snapshot and the event comes first", () => {
    const s = useSyncStore.getState();
    const requeued = fx.event({ job_id: "j", job_revision: 4, state: "queued", created_at: "2026-12-30T07:00:00Z",
      message: "Rate limited by the video host, retrying in 120 s (1/1)" });
    const due = { nextAt: "2026-12-30T07:02:00.000Z", attempt: 1, limit: 1, rateLimited: true };
    s.applyJobEvent(requeued);
    s.applyJobSnapshot(fx.jobView({ id: "j", revision: 4, state: "queued" }));
    expect(useSyncStore.getState().jobs.j.retry).toEqual(due);
    s.reset();
    s.applyJobSnapshot(fx.jobView({ id: "j", revision: 4, state: "queued" }));
    expect(s.applyJobEvent(requeued)).toBe(false);
    expect(useSyncStore.getState().jobs.j.retry).toEqual(due);
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 5, state: "running" }));
    expect(useSyncStore.getState().jobs.j.retry).toBeNull();
  });
  it("rejects an older job snapshot after a newer event", () => {
    const s = useSyncStore.getState();
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 5, state: "completed" }));
    expect(s.applyJobSnapshot(fx.jobView({ id: "j", revision: 4, state: "running" }))).toBe(false);
    expect(useSyncStore.getState().jobs.j.state).toBe("completed");
  });
  it("lets an equal-revision snapshot complete an event-derived entry exactly once", () => {
    const s = useSyncStore.getState();
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 5, state: "failed", progress: 0.3 }));
    expect(useSyncStore.getState().jobs.j.complete).toBe(false);
    expect(s.applyJobSnapshot(fx.jobView({ id: "j", revision: 5, state: "failed", error_code: "X" }))).toBe(true);
    expect(useSyncStore.getState().jobs.j).toMatchObject({ complete: true, progress: 0.3, job: { error_code: "X" } });
    expect(s.applyJobSnapshot(fx.jobView({ id: "j", revision: 5, state: "failed", error_code: "Y" }))).toBe(false);
  });
  it("takes what a video can do now from a batch snapshot of the same revision", () => {
    const s = useSyncStore.getState();
    const snapshot = (exportable: boolean) => fx.batchView({ batch: { revision: 7 }, sources: [fx.batchItem({ review: { state: "ready", exportable } })] });
    s.applyBatchSnapshot(snapshot(false));
    expect(s.applyBatchSnapshot(snapshot(true))).toBe(true);
    expect(useSyncStore.getState().batches.b1.view.sources[0].review.exportable).toBe(true);
  });
  it("rejects an older batch snapshot", () => {
    const s = useSyncStore.getState();
    expect(s.applyBatchSnapshot(fx.batchView({ batch: { revision: 7, status: "running" } }))).toBe(true);
    expect(s.applyBatchSnapshot(fx.batchView({ batch: { revision: 6, status: "completed" } }))).toBe(false);
    expect(useSyncStore.getState().batches.b1.view.batch.status).toBe("running");
  });
  it("keeps the running start time and clears it at terminal state", () => {
    const s = useSyncStore.getState();
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 1, state: "running", event_type: "state_changed", created_at: "2026-12-16T08:00:00Z" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBe("2026-12-16T08:00:00Z");
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 2, state: "running", event_type: "progress", created_at: "2026-12-16T08:05:00Z" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBe("2026-12-16T08:00:00Z");
    s.applyJobSnapshot(fx.jobView({ id: "j", revision: 2, state: "running", started_at: "2026-12-16T07:59:59Z" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBe("2026-12-16T07:59:59Z");
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 3, state: "queued", event_type: "state_changed" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBeNull();
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 4, state: "running", event_type: "state_changed", created_at: "2026-12-16T08:10:00Z" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBe("2026-12-16T08:10:00Z");
    s.applyJobEvent(fx.event({ job_id: "j", job_revision: 5, state: "completed", event_type: "state_changed" }));
    expect(useSyncStore.getState().jobs.j.startedAt).toBeNull();
  });
  it("batch snapshot feeds item review jobs through the job revision rule", () => {
    const s = useSyncStore.getState();
    s.applyJobSnapshot(fx.jobView({ id: "j", revision: 9, state: "running" }));
    s.applyBatchSnapshot(fx.batchView({ batch: { revision: 1 }, sources: [fx.batchItem({ review: { job_id: "j", job_revision: 8, job_state: "queued" } })] }));
    expect(useSyncStore.getState().jobs.j.revision).toBe(9);
    s.applyBatchSnapshot(fx.batchView({ batch: { revision: 2 }, sources: [fx.batchItem({ review: { job_id: "j", job_revision: 10, job_state: "completed" } })] }));
    expect(useSyncStore.getState().jobs.j).toMatchObject({ revision: 10, complete: false, state: "completed" });
  });
});
