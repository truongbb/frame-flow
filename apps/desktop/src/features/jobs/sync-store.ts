import { create } from "zustand";
import type { BatchView, JobEvent, JobLike, JobState, SourceReviewModel } from "@/lib/api/types";

export interface JobEntry {
  revision: number; complete: boolean; job: JobLike | null; state: JobState; step: string;
  progress: number | null; batchId: string | null; projectId: string | null;
  startedAt?: string | null;
  /** The automatic retry a queued job is waiting for, read from the event that requeued it. */
  retry?: JobRetry | null;
}
export interface JobRetry { nextAt: string; attempt: number; limit: number; rateLimited: boolean }

/** The engine's requeue message (engine/frameflow/jobs/policy.py): "Network error, retrying in 10 s (1/10)". */
function retryOf(e: JobEvent): JobRetry | null {
  const match = e.state === "queued" ? /^(.+), retrying in ([\d.]+) s \((\d+)\/(\d+)\)$/.exec(e.message ?? "") : null;
  const next = match ? Date.parse(e.created_at) + Number(match[2]) * 1000 : NaN;
  if (!match || Number.isNaN(next)) return null;
  return { nextAt: new Date(next).toISOString(), attempt: Number(match[3]), limit: Number(match[4]), rateLimited: /^Rate limited/.test(match[1]) };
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
  return { id: j.id, project_id: j.project_id, source_video_id: j.source_video_id, kind: j.kind, state: j.state, step: j.step, revision: j.revision, error_code: j.error_code ?? null, error_detail: j.error_detail ?? null, started_at: j.started_at ?? null,
    ...(j.attempts !== undefined && { attempts: j.attempts }), ...(j.max_attempts !== undefined && { max_attempts: j.max_attempts }) };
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
      retry: stored?.revision === job.revision ? stored.retry ?? null : null,
    } } }));
    return true;
  },
  applyJobEvent(e) {
    const stored = get().jobs[e.job_id];
    const retry = retryOf(e);
    if (stored && !(e.job_revision > stored.revision)) {
      // A snapshot of this revision can arrive first; only the event says when the retry is due.
      if (retry && !stored.retry && e.job_revision === stored.revision && stored.state === e.state)
        set((s) => ({ jobs: { ...s.jobs, [e.job_id]: { ...stored, retry } } }));
      return false;
    }
    set((s) => ({ jobs: { ...s.jobs, [e.job_id]: {
      revision: e.job_revision, complete: false, job: stored?.job ?? null, state: e.state, step: e.step,
      progress: e.progress, batchId: e.batch_id, projectId: e.project_id,
      startedAt: e.state !== "running" ? null : e.event_type === "state_changed" && stored?.state !== "running" ? e.created_at : stored?.startedAt ?? null,
      retry,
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
