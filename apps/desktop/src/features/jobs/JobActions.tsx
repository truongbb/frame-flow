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
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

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
  const t = useT();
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
      notify(job.state === "queued" ? t("batch.jobs.actions.retryQueued") : t("batch.jobs.actions.updated"));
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
  // The buttons keep one non-shrinking row; an error goes on its own full-width line below them.
  return <div className="grid gap-1">
    <div className="flex shrink-0 items-center gap-1">
      {CANCELLABLE.has(current) && <IconButton
        icon={Icons.cancel}
        label="batch.jobs.actions.cancel"
        className="text-danger hover:bg-danger-bg hover:text-danger"
        disabled={pending}
        onClick={() => setCancelDialog(true)}
      />}
      {!cancelOnly && RETRYABLE.has(current) && <IconButton
        icon={Icons.retry}
        label="batch.jobs.actions.retry"
        tooltip={pending ? t("batch.jobs.actions.queueing") : undefined}
        disabled={pending}
        onClick={() => void retry()}
      />}
      {outputFolder && current === "completed" && <Button type="button" variant="outline" size="sm" onClick={() => void openFolder()}>
        <Icons.folder aria-hidden="true" />{t("common.screens.openFolder")}
      </Button>}
    </div>
    <RetryDialog open={dialog} pending={pending} onClose={() => setDialog(false)} onConfirm={() => void confirmRetry()} />
    <ConfirmDialog
      open={cancelDialog}
      title={t("batch.jobs.actions.confirmCancelTitle")}
      message={t("batch.jobs.actions.confirmCancelMessage")}
      confirmLabel={t("batch.jobs.actions.cancel")}
      cancelLabel={t("batch.jobs.actions.keepRunning")}
      pending={pending}
      onCancel={() => setCancelDialog(false)}
      onConfirm={() => void cancel()}
    />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </div>;
}
