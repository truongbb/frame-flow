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
import { notify } from "@/lib/ui/notifications";
import { useJob } from "./sync-context";
import { Icon } from "@/lib/ui/Icon";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";

export interface JobActionsProps {
  projectId: string; jobId: string; state: JobState;
  /** JobView/Job error_code, or the review reason PROVIDER_OUTCOME_UNKNOWN when only a review ref is known. */
  errorCode?: string | null;
  /** Project-relative, e.g. "outputs/<source_id>". */
  outputFolder?: string | null;
  onChanged?(job: JobView): void;
  cancelOnly?: boolean;
}
const CANCELLABLE: ReadonlySet<JobState> = new Set<JobState>(["queued", "running", "waiting_review"]);
const RETRYABLE: ReadonlySet<JobState> = new Set<JobState>(["failed", "cancelled", "waiting_review"]);

/** Cancel, retry (with the outcome-unknown acknowledgement) and open folder. Only one request runs at a time. */
export function JobActions({ projectId, jobId, state, errorCode, outputFolder, onChanged, cancelOnly = false }: JobActionsProps) {
  const api = useApi();
  const native = useNative();
  const stored = useSyncStore((s) => s.jobs[jobId]);
  const [resumedJob, setResumedJob] = useState<JobView | null>(null);
  const resumed = useJob(resumedJob?.id, resumedJob);
  const effectiveJobId = resumedJob?.id ?? jobId;
  const current = resumed?.state ?? stored?.state ?? state;
  const inFlight = useRef(false);
  const [pending, setPending] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [cancelDialog, setCancelDialog] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function run(request: () => Promise<JobView>): Promise<"ok" | ApiError> {
    if (inFlight.current) return "ok";
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const job = await request();
      if (job.id !== jobId) setResumedJob(job);
      useSyncStore.getState().applyJobSnapshot(job);
      notify(job.state === "queued" ? "Retry queued. Completed steps will be reused." : "Job updated.");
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
    const result = await run(() => retryJob(api, projectId, effectiveJobId, false));
    if (result === "ok") return;
    if (isApiError(result, "ACKNOWLEDGEMENT_REQUIRED")) setDialog(true); else setError(result);
  }
  async function confirmRetry() {
    const result = await run(() => retryJob(api, projectId, effectiveJobId, true));
    setDialog(false);
    if (result !== "ok") setError(result);
  }
  async function cancel() {
    const result = await run(() => cancelJob(api, projectId, effectiveJobId));
    if (result !== "ok") setError(result);
    setCancelDialog(false);
  }
  async function openFolder() {
    try { await native.revealInFolder(projectId, outputFolder!); }
    catch (e) { setError(toApiError(typeof e === "string" ? new Error(e) : e)); }
  }
  return <div className="job-actions">
    {CANCELLABLE.has(current) && <button type="button" className="button danger icon-only" aria-label="Cancel processing" title="Cancel processing" disabled={pending} onClick={() => setCancelDialog(true)}><Icon name="close" size={16} /></button>}
    {!cancelOnly && RETRYABLE.has(current) && <button type="button" className="button secondary icon-only" aria-label="Retry failed step" title={pending ? "Queueing…" : "Retry failed step"} disabled={pending} onClick={() => void retry()}><Icon name="refresh" size={16} /></button>}
    {outputFolder && current === "completed" && <button type="button" className="button secondary small" onClick={() => void openFolder()}>Open folder</button>}
    <RetryDialog open={dialog} pending={pending} onClose={() => setDialog(false)} onConfirm={() => void confirmRetry()} />
    {cancelDialog && <ConfirmDialog title="Cancel processing?" message="This stops the current step and its following steps. Completed work is kept so you can retry later." confirmLabel="Cancel processing" cancelLabel="Keep running" pending={pending} onCancel={() => setCancelDialog(false)} onConfirm={() => void cancel()} />}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </div>;
}
