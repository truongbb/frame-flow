import { useEffect, useRef } from "react";
import { useShallow } from "zustand/react/shallow";
import type { JobState } from "@/lib/api/types";
import { JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import { useSyncStatus } from "@/features/jobs/sync-context";
import { useSyncStore, type JobEntry } from "@/features/jobs/sync-store";

/**
 * Live entries for app-wide jobs (tool updates, model installs). They come from job events only: these jobs have no
 * project, so the sync engine never refetches them and nothing here calls GET /jobs.
 */
export function useJobEntries(jobIds: readonly string[]): Record<string, JobEntry | undefined> {
  return useSyncStore(useShallow((s) => {
    const out: Record<string, JobEntry | undefined> = {};
    for (const id of jobIds) out[id] = s.jobs[id];
    return out;
  }));
}

/**
 * Calls `onEnd(jobId, state)` once per job when its entry reaches a terminal or review state, and `onResync()` when
 * live updates come back after a gap (events may have been missed, so the owner refetches its list).
 */
export function useJobEnds(jobIds: readonly string[], onEnd: (jobId: string, state: JobState) => void, onResync: () => void): void {
  const entries = useJobEntries(jobIds);
  const handled = useRef(new Set<string>());
  const endRef = useRef(onEnd);
  const resyncRef = useRef(onResync);
  useEffect(() => { endRef.current = onEnd; resyncRef.current = onResync; });
  useEffect(() => {
    for (const [id, entry] of Object.entries(entries)) {
      if (!entry || handled.current.has(id) || !JOB_TERMINAL_OR_REVIEW.has(entry.state)) continue;
      handled.current.add(id);
      endRef.current(id, entry.state);
    }
  }, [entries]);
  // Only a reconnect counts: the first "live" after mount follows the initial load.
  const status = useSyncStatus();
  const wasLive = useRef(status === "live");
  const everLive = useRef(status === "live");
  const tracking = jobIds.length > 0;
  useEffect(() => {
    const live = status === "live";
    if (live && !wasLive.current && everLive.current && tracking) resyncRef.current();
    wasLive.current = live;
    if (live) everLive.current = true;
  }, [status, tracking]);
}
