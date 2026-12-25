import { create } from "zustand";
import type { BatchView, JobEvent, JobLike, JobState, SourceReviewModel } from "@/lib/api/types";

export interface JobEntry {
  revision: number; complete: boolean; job: JobLike | null; state: JobState; step: string;
  progress: number | null; batchId: string | null; projectId: string | null;
  startedAt?: string | null;
}
export interface BatchEntry { revision: number; view: BatchView }
export interface SyncState {
  jobs: Record<string, JobEntry>;
  batches: Record<string, BatchEntry>;
  applyJobSnapshot(job: JobLike): boolean;
  applyJobEvent(e: JobEvent): boolean;
  applyBatchSnapshot(v: BatchView): boolean;
  /** The review frontier (job_id/job_state/job_revision) as a partial entry under the job revision rule. */
  applyReviewRef(r: SourceReviewModel): boolean;
  reset(): void;
}

/** Normalizes any job-shaped payload (M1 Job, M5 JobView) to the fields the store keeps. */
export function toJobLike(j: JobLike): JobLike {
  return { id: j.id, project_id: j.project_id, source_video_id: j.source_video_id, kind: j.kind, state: j.state, step: j.step, revision: j.revision, error_code: j.error_code ?? null, error_detail: j.error_detail ?? null, started_at: j.started_at ?? null };
}

export const useSyncStore = create<SyncState>()((set, get) => ({
  jobs: {},
  batches: {},
  applyJobSnapshot(raw) {
    const job = toJobLike(raw);
    const stored = get().jobs[job.id];
    const accept = !stored || job.revision > stored.revision || (job.revision === stored.revision && !stored.complete);
    if (!accept) return false;
    set((s) => ({ jobs: { ...s.jobs, [job.id]: {
      revision: job.revision, complete: true, job, state: job.state, step: job.step,
      progress: stored?.progress ?? null, batchId: stored?.batchId ?? null, projectId: job.project_id,
      startedAt: job.state === "running" ? job.started_at ?? stored?.startedAt ?? null : null,
    } } }));
    return true;
  },
  applyJobEvent(e) {
    const stored = get().jobs[e.job_id];
    if (stored && !(e.job_revision > stored.revision)) return false;
    set((s) => ({ jobs: { ...s.jobs, [e.job_id]: {
      revision: e.job_revision, complete: false, job: stored?.job ?? null, state: e.state, step: e.step,
      progress: e.progress, batchId: e.batch_id, projectId: e.project_id,
      startedAt: e.state !== "running" ? null : e.event_type === "state_changed" && stored?.state !== "running" ? e.created_at : stored?.startedAt ?? null,
    } } }));
    return true;
  },
  applyReviewRef(r) {
    if (r.job_id === null || r.job_revision === null || r.job_state === null) return false;
    const id = r.job_id;
    const stored = get().jobs[id];
    if (stored && !(r.job_revision > stored.revision)) return false;
    set((s) => ({ jobs: { ...s.jobs, [id]: {
      revision: r.job_revision!, complete: false, job: stored?.job ?? null, state: r.job_state!, step: stored?.step ?? "",
      progress: stored?.progress ?? null, batchId: stored?.batchId ?? null, projectId: stored?.projectId ?? null,
      startedAt: r.job_state === "running" ? stored?.startedAt ?? null : null,
    } } }));
    return true;
  },
  applyBatchSnapshot(v) {
    const stored = get().batches[v.batch.id];
    // The same revision still replaces: what is derived per video (its phase, whether it can be exported) changes with
    // edits that do not touch the batch. SyncEngine applies one batch's answers in the order they were asked for.
    if (stored && v.batch.revision < stored.revision) return false;
    set((s) => ({ batches: { ...s.batches, [v.batch.id]: { revision: v.batch.revision, view: v } } }));
    for (const item of v.sources) get().applyReviewRef(item.review);
    return true;
  },
  reset: () => set({ jobs: {}, batches: {} }),
}));
