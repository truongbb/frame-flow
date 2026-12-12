import { useRef, useState } from "react";
import { useApi } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { JobState, JobView } from "@/lib/api/types";
import { useNative } from "@/app/providers";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError } from "@/lib/use-resource";
import { cancelJob, retryJob } from "./api";
import { RetryDialog } from "./RetryDialog";
import { useSyncStore } from "./sync-store";

export interface JobActionsProps {
  projectId: string; jobId: string; state: JobState;
  /** JobView/Job error_code, or the review reason PROVIDER_OUTCOME_UNKNOWN when only a review ref is known. */
  errorCode?: string | null;
  /** Project-relative, e.g. "outputs/<source_id>". */
  outputFolder?: string | null;
  onChanged?(job: JobView): void;
}
const CANCELLABLE: ReadonlySet<JobState> = new Set<JobState>(["queued", "running", "waiting_review"]);
const RETRYABLE: ReadonlySet<JobState> = new Set<JobState>(["failed", "cancelled", "waiting_review"]);

/** Cancel, retry (with the outcome-unknown acknowledgement) and open folder. Only one request runs at a time. */
export function JobActions({ projectId, jobId, state, errorCode, outputFolder, onChanged }: JobActionsProps) {
  const api = useApi();
  const native = useNative();
  const stored = useSyncStore((s) => s.jobs[jobId]);
  const current = stored?.state ?? state;
  const inFlight = useRef(false);
  const [pending, setPending] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function run(request: () => Promise<JobView>): Promise<"ok" | ApiError> {
    if (inFlight.current) return "ok";
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const job = await request();
      useSyncStore.getState().applyJobSnapshot(job);
      onChanged?.(job);
      return "ok";
    } catch (e) {
      return toApiError(e);
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }
  async function retry() {
    if (errorCode === "PROVIDER_OUTCOME_UNKNOWN") { setDialog(true); return; }
    const result = await run(() => retryJob(api, projectId, jobId, false));
    if (result === "ok") return;
    if (isApiError(result, "ACKNOWLEDGEMENT_REQUIRED")) setDialog(true); else setError(result);
  }
  async function confirmRetry() {
    const result = await run(() => retryJob(api, projectId, jobId, true));
    setDialog(false);
    if (result !== "ok") setError(result);
  }
  async function cancel() {
    const result = await run(() => cancelJob(api, projectId, jobId));
    if (result !== "ok") setError(result);
  }
  async function openFolder() {
    try { await native.revealInFolder(projectId, outputFolder!); }
    catch (e) { setError(toApiError(typeof e === "string" ? new Error(e) : e)); }
  }
  return <div className="job-actions">
    {CANCELLABLE.has(current) && <button type="button" className="button secondary small" disabled={pending} onClick={() => void cancel()}>Cancel</button>}
    {RETRYABLE.has(current) && <button type="button" className="button secondary small" disabled={pending} onClick={() => void retry()}>Retry</button>}
    {outputFolder && current === "completed" && <button type="button" className="button secondary small" onClick={() => void openFolder()}>Open folder</button>}
    <RetryDialog open={dialog} pending={pending} onClose={() => setDialog(false)} onConfirm={() => void confirmRetry()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </div>;
}
