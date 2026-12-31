import { createContext, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { useBridges } from "@/app/providers";
import { refreshSidecarConnection } from "@/app/SidecarGate";
import { useConnectionStore } from "@/lib/connection-store";
import type { JobEvent, JobLike } from "@/lib/api/types";
import { openProjectId, useProjectStore } from "@/features/projects/project-store";
import { SyncEngine, type SyncStatus } from "./sync-engine";
import { toJobLike, useSyncStore, type BatchEntry, type JobEntry } from "./sync-store";

export const SyncContext = createContext<SyncEngine | null>(null);

/** Builds, starts and stops one SyncEngine per sidecar connection generation. */
export function SyncProvider({ children }: { children: ReactNode }) {
  const { connectEvents, pollIntervalMs, sidecar, createApi } = useBridges();
  const api = useConnectionStore((s) => s.api);
  const connection = useConnectionStore((s) => s.connection);
  const generation = useConnectionStore((s) => s.generation);
  const wsUrl = connection?.ws_url ?? null;
  const token = connection?.token ?? null;
  const engine = useMemo(() => {
    if (!api || !wsUrl || !token) return null;
    return new SyncEngine({
      api, conn: { ws_url: wsUrl, token }, connect: connectEvents, projectId: openProjectId, pollIntervalMs,
      refreshConnection: () => refreshSidecarConnection(sidecar, createApi),
    });
    // The generation identifies the connection; api/wsUrl/token change together with it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generation, connectEvents, pollIntervalMs]);
  useEffect(() => {
    if (!engine) return;
    engine.start();
    let last = openProjectId();
    const off = useProjectStore.subscribe(() => { const next = openProjectId(); if (next !== last) { last = next; engine.projectChanged(); } });
    return () => { off(); engine.stop(); };
  }, [engine]);
  return <SyncContext.Provider value={engine}>{children}</SyncContext.Provider>;
}

export function useSyncOptional(): SyncEngine | null { return useContext(SyncContext); }
export function useSync(): SyncEngine {
  const engine = useContext(SyncContext);
  if (!engine) throw new Error("Live updates are not connected yet.");
  return engine;
}
export function useSyncStatus(): SyncStatus {
  const engine = useSyncOptional();
  return useSyncExternalStore(
    (cb) => (engine ? engine.onStatus(cb) : () => undefined),
    () => (engine ? engine.status : "stopped"),
  );
}

// R29: M7 imports this owner type and hook; it does not invent a second event bus.
export interface EditorEventSource { subscribe(cb: (e: JobEvent) => void): () => void }
const NO_EVENTS: EditorEventSource = { subscribe: () => () => undefined };
/** Memoized adapter per engine. Events include nullable source_video_id (R24). */
export function useEditorEvents(): EditorEventSource {
  const engine = useSyncOptional();
  return useMemo(() => (engine ? { subscribe: (cb: (e: JobEvent) => void) => engine.onJobEvent((e) => cb(e)) } : NO_EVENTS), [engine]);
}

/** The job entry, tracked while mounted. A fallback snapshot (e.g. a summary's current_job) seeds the store. */
export function useJob(jobId: string | null | undefined, fallback?: JobLike | null): JobEntry | null {
  const engine = useSyncOptional();
  const fallbackRevision = fallback?.revision;
  const fallbackId = fallback?.id;
  useEffect(() => {
    if (fallback && fallback.id === jobId) useSyncStore.getState().applyJobSnapshot(fallback);
    // Re-apply only when the fallback's identity or revision changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, fallbackId, fallbackRevision]);
  useEffect(() => {
    if (!engine || !jobId) return;
    return engine.trackJob(jobId);
  }, [engine, jobId]);
  const stored = useSyncStore((s) => (jobId ? s.jobs[jobId] ?? null : null));
  return useMemo(() => {
    if (stored || !fallback || fallback.id !== jobId) return stored;
    const job = toJobLike(fallback);
    return { revision: job.revision, complete: true, job, state: job.state, step: job.step, progress: null, batchId: null, projectId: job.project_id, startedAt: job.state === "running" ? job.started_at ?? null : null };
  }, [stored, fallback, jobId]);
}

/** The batch entry, tracked while mounted. Polling and refetching are owned by the engine. */
export function useBatch(batchId: string | null): BatchEntry | null {
  const engine = useSyncOptional();
  useEffect(() => {
    if (!engine || !batchId) return;
    return engine.trackBatch(batchId);
  }, [engine, batchId]);
  return useSyncStore((s) => (batchId ? s.batches[batchId] ?? null : null));
}
/** Imperative tracking for code that is not a component (ref-counted, returns the untracker). */
export function useTrackBatch(batchId: string | null): void { useBatch(batchId); }
