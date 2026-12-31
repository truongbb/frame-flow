import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { useMediaUrl } from "@/lib/media-url";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import type { SetupStatus, SourceSummaryModel } from "@/lib/api/types";
import { useApi } from "@/lib/api/context";
import { getSource, startSource } from "./api";
import { retryJob } from "@/features/jobs/api";
import { RetryDialog } from "@/features/jobs/RetryDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { IconButton } from "@/components/app/IconButton";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { hasMessage, useLocale, useT, type T } from "@/i18n";
import { formatDurationMs } from "@/i18n/format";
import { engineText, jobStepLabel } from "@/i18n/engine";
import { toApiError } from "@/lib/use-resource";
import type { ApiError } from "@/lib/api/errors";
import { isApiError } from "@/lib/api/errors";
import { JobActions } from "@/features/jobs/JobActions";
import { attentionLabel, jobKindLabel } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore } from "@/features/jobs/sync-store";
import { phaseLabel, type Tone } from "@/features/jobs/status-tones";
import { platformLabel } from "./labels";
import rednoteLogo from "@/assets/platforms/rednote.svg";
import bilibiliLogo from "@/assets/platforms/bilibili.svg";
import douyinLogo from "@/assets/platforms/douyin.svg";
import facebookLogo from "@/assets/platforms/facebook.svg";
import youtubeLogo from "@/assets/platforms/youtube.svg";
import { aiRunActive, pipelineStages, stageOfKind, STAGE_TONE, type StageKey } from "./pipeline-stages";
import { StageRing } from "./StageRing";
import { pendingChecks } from "@/features/ai/pending-checks";
import { compactAIRunError } from "@/features/ai/run-error";
import { retriesUsedNotice, retryNotice } from "@/features/ai/retry-notice";
import { JobProgress } from "@/lib/ui/JobProgress";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { deleteSource, regenerateThumbnail } from "./api";
import { changeAIRun } from "@/features/ai/ai-api";

const SETUP_TONE: Record<SetupStatus, Tone> = {
  downloading: "info", ready_to_start: "accent", processing: "info", review: "warn", done: "ok", failed: "danger",
};

type WorkflowStatusKey = Exclude<SourceSummaryModel["workflow_status"], "none">;
const WORKFLOW_STATUS_TONE: Record<WorkflowStatusKey, Tone> = {
  ai_running: "info", awaiting_approval: "warn", ai_needs_you: "warn", ai_config_missing: "danger",
};
/** A translated `<prefix>.<value>` label; a value the catalogue does not know is shown as received. */
function statusLabel(t: T, prefix: "batch.card.setupStatus" | "batch.card.workflowStatus", value: string): string {
  const key = `${prefix}.${value}`;
  return hasMessage(key) ? t(key) : value;
}
/** The logos are white, so each sits on its brand colour. */
const PLATFORM_CHIP = { rednote: "bg-brand-rednote", bilibili: "bg-brand-bilibili", douyin: "bg-brand-douyin",
  tiktok: "bg-brand-tiktok", facebook: "bg-brand-facebook", youtube: "bg-brand-youtube", local: "border border-border bg-surface text-muted-strong" };
const PLATFORM_LOGO = { rednote: rednoteLogo, bilibili: bilibiliLogo, douyin: douyinLogo,
  tiktok: douyinLogo, facebook: facebookLogo, youtube: youtubeLogo };
/** Token classes for a stage button, by tone. */
const STAGE_TONE_CLASS: Record<Tone, string> = {
  neutral: "border-border bg-surface text-muted",
  accent: "border-accent-border bg-accent-tint text-accent-strong",
  info: "border-info-border bg-info-bg text-info",
  ok: "border-ok-border bg-ok-bg text-ok",
  warn: "border-warn-border bg-warn-bg text-warn",
  danger: "border-danger-border bg-danger-bg text-danger",
};

/** A tooltip on a non-button trigger (a badge or a wrapper around a button that may be disabled). */
function Hint({ content, children }: { content: ReactNode; children: ReactNode }) {
  return <Tooltip>
    <TooltipTrigger asChild>{children}</TooltipTrigger>
    <TooltipContent>{content}</TooltipContent>
  </Tooltip>;
}

export function SourceCard({ projectId, summary, onChanged }: { projectId: string; summary: SourceSummaryModel; onChanged?(): void | Promise<unknown> }) {
  const api = useApi();
  const navigate = useNavigate();
  // Subscribing to the locale re-renders the card on a language switch, so getter-based copy
  // (pipelineStages, attentionLabel) is read again in the new language.
  const t = useT();
  const { locale } = useLocale();
  const percent = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 });
  const [pending, setPending] = useState(false);
  const [submittedKey, setSubmittedKey] = useState<string | null>(null);
  const inFlight = useRef(false);
  const [retryDialog, setRetryDialog] = useState(false);
  const [deleteDialog, setDeleteDialog] = useState(false);
  const [deletePending, setDeletePending] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | null>(null);
  const deleteInFlight = useRef(false);
  const deleteDialogOpen = useRef(false);
  deleteDialogOpen.current = deleteDialog;
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const { source, review, latest_render: render, current_job: currentJob } = summary;
  const summaryKey = `${source.editor_revision}:${review.job_id}:${review.job_revision}:${currentJob?.revision}:${render?.revision}`;
  const awaitingRefresh = submittedKey === summaryKey;
  const native = useNative();
  const thumb = useMediaUrl(projectId, summary.thumbnail_artifact_id);
  const [failedThumb, setFailedThumb] = useState<string | null>(null);
  const live = useJob(currentJob?.id ?? null, currentJob);
  const renderEntry = useSyncStore((s) => (render ? s.jobs[render.job_id] ?? null : null));
  const renderState = render ? (renderEntry && renderEntry.revision > render.revision ? renderEntry.state : render.state) : null;
  const frontier = useJob(review.job_id, currentJob?.id === review.job_id ? currentJob : null);
  const frontierState = frontier?.state ?? review.job_state;
  const frontierJob = frontier?.complete && frontier.job?.revision === frontier.revision && frontier.revision >= (review.job_revision ?? 0) ? frontier.job : null;
  const outcomeUnknown = review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN");
  const errorCode = frontierJob?.error_code ?? (outcomeUnknown ? "PROVIDER_OUTCOME_UNKNOWN" : null);
  const stages = pipelineStages(summary, frontierState, renderState);
  const aiActive = aiRunActive(summary);
  const workflowStatus = summary.workflow_status === "none" ? null
    : { label: statusLabel(t, "batch.card.workflowStatus", summary.workflow_status), tone: WORKFLOW_STATUS_TONE[summary.workflow_status] ?? "neutral" };
  // The old approval address; it opens the studio on Review video.
  const approveTo = `${paths.editor(projectId, source.id)}?view=approve`;
  const statusTo = summary.workflow_status === "ai_config_missing" ? `${paths.settings}?section=workflow&show=ai`
    : summary.workflow_status === "awaiting_approval" ? approveTo : summary.workflow_status === "ai_needs_you" ? paths.source(projectId, source.id, "ai") : null;
  const title = source.title ?? t("batch.card.waitingTitle");
  const failed = review.state === "failed";
  // The review frontier points at the failed job even after a later job (for example a
  // preview render) becomes current. Preserve the server's actionable admission detail.
  const frontierDetail = frontierJob?.state === "failed" ? frontierJob.error_detail?.trim() : null;
  const aiLeft = pendingChecks(t, summary.ai_run?.pending);
  const issues = review.reasons.map((reason) =>
    (reason === "TTS_LOCAL_OOM" || reason === "TTS_LOCAL_FAILED" || reason === "LOCAL_PROVIDER_UNAVAILABLE") && reason === errorCode && frontierDetail
      ? engineText(t, frontierDetail) : attentionLabel(reason));
  // The voice was made, then the subtitles changed: the final render waits for a new one.
  if (review.state === "ready" && !review.exportable && ["voiced", "previewed", "awaiting_approval", "completed"].includes(summary.phase))
    issues.push(t("batch.card.voiceOld"));
  // The engine stops at a failed network download only once it has no automatic retry left. The failed job is the
  // review frontier, which need not be the current job; its attempt count includes retries the user started.
  const downloadAttempts = failed && review.job_kind === "download" && review.reasons.includes("SOURCE_NETWORK_ERROR")
    ? frontierJob?.attempts ?? (currentJob?.id === review.job_id ? currentJob?.attempts : undefined) : undefined;
  const networkFailure = downloadAttempts && downloadAttempts > 1
    ? t("batch.card.networkRetryExhausted", { attempts: downloadAttempts }) : null;
  if (networkFailure) issues.push(networkFailure);
  const active = [frontier, live, renderEntry].find((j) => j && ["queued", "running"].includes(j.state));
  const running = !!active;
  // JobProgress drops the percentage only for an English "Initializing" step; its label is translated here, so decide on the raw step.
  const activeProgress = active?.state === "running" && !/^Initializing\b/i.test(active.step ?? "") ? active.progress : null;
  const activeStage = active ? stageOfKind(active === renderEntry ? "render" : active === frontier ? review.job_kind : currentJob?.kind) : null;
  // A download put back in the queue after a failure is waiting on the app, not on the user.
  const activeAttempts = active?.job?.attempts ?? (active === live ? currentJob?.attempts : undefined) ?? 0;
  const queuedDownload = active?.state === "queued" && activeStage === "download";
  const downloadRetry = queuedDownload ? active.retry : null;
  const downloadRetryAt = downloadRetry ? Date.parse(downloadRetry.nextAt) : null;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (downloadRetryAt === null) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, downloadRetryAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [downloadRetryAt]);
  const pendingDownloadRetry = downloadRetryAt !== null && downloadRetryAt > now;
  const queuedDownloadRetry = queuedDownload && (activeAttempts > 0 || !!downloadRetry);
  const downloadWait = downloadRetry && pendingDownloadRetry
    ? t(downloadRetry.rateLimited ? "batch.card.downloadRetry.rateLimit" : "batch.card.downloadRetry.network", {
      time: new Date(downloadRetry.nextAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      attempt: downloadRetry.attempt, limit: downloadRetry.limit,
    })
    : queuedDownloadRetry && activeAttempts > 0 ? t.plural("batch.card.downloadRetry.queuedAgain", activeAttempts) : null;
  const aiRetry = retryNotice(t, summary.ai_run);
  const waitingRetry = !!aiRetry || queuedDownloadRetry;
  const statusText = failed && review.job_kind ? t("batch.card.failedKind", { kind: jobKindLabel(review.job_kind) })
    : waitingRetry ? t("batch.card.waitingRetry")
    : summary.setup_status === "processing" ? phaseLabel(summary.phase) : statusLabel(t, "batch.card.setupStatus", summary.setup_status);
  const activeLabel = !active ? null : downloadWait ?? (active.state === "queued" ? t("batch.card.queued") : active.step ? jobStepLabel(t, active.step) : t("batch.card.processing"));
  const aiRetriesUsed = retriesUsedNotice(t, summary.ai_run);
  const activeHint = activeLabel && activeProgress != null ? `${activeLabel} · ${percent.format(activeProgress)}` : activeLabel;
  const retryable = ["failed", "cancelled"].includes(frontierState ?? "") || outcomeUnknown;
  const downloadRetryable = review.job_kind === "download" && !!review.job_id && retryable;
  const nextStage = stages.find((s) => !["done", "skipped"].includes(s.state));
  const extractionNeedsReview = !!summary.pending_extraction_id;
  const reviewAction = extractionNeedsReview ? t("batch.card.reviewNewSubtitles") : null;
  const stageDestination = (key: StageKey): string | null => {
    if (key === "download") return paths.setup(projectId, source.id);
    if (key === "extract") return paths.extraction(projectId, source.id);
    if (["translate", "tts", "render"].includes(key)) return paths.editor(projectId, source.id);
    return null;
  };
  const openStageDetail = (key: StageKey): void => {
    const destination = stageDestination(key);
    if (destination) navigate(destination);
  };
  async function runStage(key: StageKey, acknowledge = false) {
    if (inFlight.current || running || awaitingRefresh) return;
    inFlight.current = true; setPending(true); setActionError(null);
    try {
      if (retryable && review.job_id && key === nextStage?.key) {
        if (outcomeUnknown && !acknowledge) { setRetryDialog(true); return; }
        const job = await retryJob(api, projectId, review.job_id, acknowledge);
        useSyncStore.getState().applyJobSnapshot(job);
      } else if (key === "download") {
        const detail = await getSource(api, projectId, source.id);
        const result = await startSource(api, projectId, source.id, {
          expected_editor_revision: detail.source.editor_revision, start_from: "download",
        });
        if (!result.started) throw new Error(t("batch.card.anotherStepNeedsAttention"));
      }
      setSubmittedKey(summaryKey);
      setRetryDialog(false);
      await onChanged?.();
    } catch (error) {
      const converted = toApiError(error);
      if (isApiError(converted, "ACKNOWLEDGEMENT_REQUIRED")) setRetryDialog(true);
      else setActionError(converted);
    } finally { inFlight.current = false; setPending(false); }
  }
  const stageName = (s: (typeof stages)[number], opensDetail: boolean): string => {
    if (opensDetail) return t("batch.stages.openStage", { label: s.label });
    return s.detail;
  };
  const downloadFailedHere = downloadRetryable && stages[0].state === "failed";
  const locked = pending || running || awaitingRefresh;
  async function removeSource() {
    if (deleteInFlight.current) return;
    deleteInFlight.current = true; setDeletePending(true); setDeleteError(null);
    try {
      const result = await deleteSource(api, projectId, source.id);
      notify(result.cleanup_pending ? t("batch.card.deleteCleanupPending") : t("batch.card.deleted"), result.cleanup_pending ? "warning" : "success");
      setDeleteDialog(false);
      await onChanged?.();
    } catch (error) {
      // Shown inside the dialog; a delete left to run in the background has no dialog, so it toasts instead.
      const err = toApiError(error); setDeleteError(err);
      if (!deleteDialogOpen.current) notify(err.message, "error");
    }
    finally { deleteInFlight.current = false; setDeletePending(false); }
  }
  const outputReady = !!render && renderState === "completed";
  const [aiPausing, setAiPausing] = useState(false);
  /** Same as the Studio's "pause the AI to edit": the run stops and keeps its progress. */
  async function pauseAI(runId: string) {
    if (aiPausing) return;
    setAiPausing(true);
    try {
      await changeAIRun(api, projectId, runId, "cancel");
      notify(t("batch.card.aiPausedForEdit"), "success");
      await onChanged?.();
    } catch (error) { notify(toApiError(error).message, "error"); }
    finally { setAiPausing(false); }
  }
  const openDeleteDialog = () => { setDeleteError(null); setDeleteDialog(true); };
  const [thumbPending, setThumbPending] = useState(false);
  async function remakeThumbnail() {
    if (thumbPending) return;
    setThumbPending(true);
    try {
      await regenerateThumbnail(api, projectId, source.id);
      setFailedThumb(null);
      notify(t("batch.card.thumbnailRemade"), "success");
      await onChanged?.();
    } catch (error) { notify(toApiError(error).message, "error"); }
    finally { setThumbPending(false); }
  }
  const canRemakeThumb = source.source_status === "downloaded" && !!summary.thumbnail_artifact_id;
  const platform = platformLabel(source.platform);
  /** The title link is the keyboard way in; a click anywhere on the card that is not a control of its own does the same. */
  function openCard(e: MouseEvent<HTMLElement>) {
    const target = e.target as HTMLElement;
    // Dialogs are portalled out of the card, but their clicks still bubble here through React.
    if (!e.currentTarget.contains(target) || target.closest("a, button, [data-slot=stage]")) return;
    navigate(paths.setup(projectId, source.id));
  }
  return <article className="flex min-w-0 cursor-pointer flex-col overflow-hidden rounded-lg border border-border bg-surface transition-colors hover:border-accent-border-strong" aria-label={title} onClick={openCard}>
    <div className="relative">
      <Link className="relative block aspect-video bg-surface-2" to={paths.setup(projectId, source.id)} aria-label={t("batch.card.open", { title })}>
        {thumb && thumb !== failedThumb
          ? <img className="size-full object-cover" src={thumb} alt="" onError={() => setFailedThumb(thumb)} />
          : <div className="flex size-full items-center justify-center text-muted" data-testid="thumb-placeholder"><Icons.video aria-hidden="true" className="size-6" /></div>}
        {source.duration_ms ? <span className="absolute left-2 bottom-2 rounded-sm bg-text-strong/80 px-1.5 py-0.5 text-xs text-surface tabular-nums">{formatDurationMs(source.duration_ms, locale)}</span> : null}
      </Link>
      <div className="absolute top-2 left-2 flex items-center gap-1.5">
      <Hint content={platform}>
        <span className={cn("inline-flex size-7 items-center justify-center rounded-md outline-none", PLATFORM_CHIP[source.platform], "focus-visible:ring-2 focus-visible:ring-accent/40")} role="img" aria-label={platform} tabIndex={0}>
          {source.platform === "local" ? <Icons.video aria-hidden="true" className="size-4" /> : <img className="size-4" src={PLATFORM_LOGO[source.platform]} alt="" />}
        </span>
      </Hint>
      </div>
      <div className="absolute right-2 bottom-2 flex items-center gap-1.5">
        {canRemakeThumb && <span className="rounded-md bg-surface">
          <IconButton icon={Icons.image} size="sm" label={t("batch.card.remakeThumbnail")} disabled={thumbPending} onClick={() => void remakeThumbnail()} />
        </span>}
        <span className="rounded-md bg-surface">
        <IconButton icon={Icons.delete} size="sm" variant="destructive" label={t("batch.card.deleteVideo", { title })} onClick={openDeleteDialog} />
        </span>
      </div>
      {issues.length > 0 && !reviewAction && <div className="absolute top-2 right-2 rounded-md bg-surface">
        <IconButton
          icon={Icons.warning}
          size="sm"
          className={failed ? "text-danger" : "text-warn"}
          label={t.plural("batch.card.problems", issues.length, { list: issues.join(" ") })}
          tooltip={<ul className="flex list-disc flex-col gap-1 pl-4">{issues.map((i) => <li key={i}>{i}</li>)}</ul>}
        />
      </div>}
    </div>
    <div className="flex min-w-0 flex-col gap-2 p-3">
      <div className="flex flex-wrap items-center gap-1.5" data-slot="card-status">
        <StatusBadge tone={failed ? "danger" : waitingRetry ? "info" : SETUP_TONE[summary.setup_status] ?? "neutral"}>{statusText}</StatusBadge>
        {workflowStatus && <span className="inline-flex" data-slot="workflow-status" data-tone={workflowStatus.tone}>
          {statusTo
            ? <Link className="rounded-sm outline-none hover:underline focus-visible:ring-2 focus-visible:ring-accent/40" to={statusTo}><StatusBadge tone={workflowStatus.tone}>{workflowStatus.label}</StatusBadge></Link>
            : <StatusBadge tone={workflowStatus.tone}>{workflowStatus.label}</StatusBadge>}
        </span>}
        {reviewAction && <IconButton
          icon={Icons.review}
          size="sm"
          className="text-warn"
          label={reviewAction}
          tooltip={t("batch.card.newSubtitlesHint")}
          disabled={locked}
          onClick={() => navigate(paths.extraction(projectId, source.id))}
        />}
        {aiActive && summary.ai_run?.id && <span className="ml-auto inline-flex">
          <IconButton icon={Icons.pause} size="sm" variant="destructive" label={t("studio.ai.pause")} disabled={aiPausing}
            className="size-6 border border-danger/40 bg-danger/10 [&_svg]:size-3.5" onClick={() => void pauseAI(summary.ai_run!.id)} />
        </span>}
        {downloadFailedHere && <span className="ml-auto inline-flex">
          <IconButton icon={Icons.retry} size="sm" label={t("batch.card.retryDownload")} disabled={locked} onClick={() => void runStage("download")} />
        </span>}
      </div>
      <Link className="truncate text-md font-medium text-text-strong hover:underline" to={paths.setup(projectId, source.id)} title={title}>{title}</Link>
      <ol className="flex items-center px-1 py-1.5" aria-label={t("batch.stages.label")}>
        {stages.map((s, i) => {
          const detail = stageDestination(s.key);
          const opensDetail = s.state === "done" && !!detail;
          const isNext = s.key === nextStage?.key;
          const disabled = !opensDetail;
          const StageIcon = Icons[s.icon];
          const inProgress = s.key === activeStage || (!activeStage && s.state === "running");
          const hint = s.key === activeStage && activeHint ? `${s.label}: ${activeHint}` : `${s.detail}${opensDetail ? t("batch.stages.openDetails") : ""}`;
          return <li key={s.key} className={cn("flex items-center", i > 0 && "flex-1")} data-slot="stage" data-state={s.state}>
            {i > 0 && <span aria-hidden="true" className={cn("mx-1.5 h-0.5 flex-1 rounded-full", ["done", "skipped"].includes(stages[i - 1].state) ? "bg-ok-border" : "bg-border")} />}
            <Hint content={hint}>
              <span className="relative inline-flex rounded-full">
                <Button
                  type="button"
                  variant="outline"
                  size="icon-sm"
                  className={cn("rounded-full disabled:opacity-100", STAGE_TONE_CLASS[STAGE_TONE[s.state]], !running && isNext && "ring-2 ring-accent/40")}
                  disabled={disabled}
                  aria-label={stageName(s, opensDetail)}
                  aria-current={isNext ? "step" : undefined}
                  onClick={() => openStageDetail(s.key)}
                >
                  <StageIcon aria-hidden="true" />
                </Button>
                {inProgress && <StageRing label={activeLabel ?? s.detail} value={s.key === activeStage ? activeProgress : null} />}
              </span>
            </Hint>
          </li>;
        })}
      </ol>
      {networkFailure && <p className="text-sm text-danger wrap-anywhere">{networkFailure}</p>}
      {aiRetry ? <p className="text-sm text-muted">{aiRetry}</p>
        : aiActive && summary.ai_run?.detail && !(running && active && activeLabel) && <p className="text-sm text-muted">{jobStepLabel(t, summary.ai_run.detail)}</p>}
      {summary.ai_run?.error && !aiActive && <p className="text-sm text-danger wrap-anywhere">{t("batch.card.aiStopped", { reason: compactAIRunError(t, summary.ai_run.error) })}
        {aiLeft.length > 0 && <> {t("studio.ai.pending.summary", { items: aiLeft.join("; ") })}</>}</p>}
      {aiRetriesUsed && <p className="text-sm text-muted">{aiRetriesUsed}</p>}
      {((summary.ai_run && !aiActive) || outputReady) && <div className="flex flex-wrap items-center gap-2" data-slot="card-actions">
        {summary.ai_run && !aiActive && <Button asChild variant="outline"><Link to={summary.ai_run.state === "completed" ? approveTo : paths.source(projectId, source.id, "ai")}>
          <Icons.ai aria-hidden="true" />{t("batch.card.askAiRevise")}</Link></Button>}
        {outputReady && <Button type="button" variant="default" onClick={() => void native.revealInFolder(projectId, `outputs/${source.id}`).catch(() => notify(t("studio.menu.openOutputFailed"), "error"))}><Icons.folder aria-hidden="true" />{t("batch.card.output")}</Button>}
      </div>}
      {running && active && activeLabel && <JobProgress bar={false} label={activeLabel} progress={activeProgress} startedAt={active.startedAt} action={<JobActions projectId={projectId} jobId={active.job?.id ?? (active === frontier ? review.job_id! : currentJob?.id ?? render!.job_id)} state={active.state} cancelOnly onChanged={() => void onChanged?.()} />} />}
      <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
      <RetryDialog open={retryDialog} pending={pending} onClose={() => setRetryDialog(false)} onConfirm={() => { if (nextStage) void runStage(nextStage.key, true); }} />
      {/* The delete keeps running when the dialog closes; its result arrives as a notification. */}
      <ConfirmDialog open={deleteDialog} pending={deletePending} title={t("batch.card.deleteVideoTitle")} message={t("batch.card.deleteVideoMessage", { title })}
        confirmLabel={t("batch.card.deleteVideoConfirm")} pendingLabel={t("common.screens.deleting")} pendingText={t("projects.delete.progress")}
        backgroundHint={t("projects.delete.backgroundHint")} onBackground={() => setDeleteDialog(false)}
        error={deleteError} errorTitle={t("projects.delete.errorTitle")}
        errorAction={isApiError(deleteError, "PROJECT_BUSY") ? <p className="text-sm text-muted">{t("batch.card.deleteVideoBusy")}</p> : undefined}
        onConfirm={() => void removeSource()} onCancel={() => setDeleteDialog(false)} />
    </div>
  </article>;
}
