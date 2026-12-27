import { useRef, useState, type MouseEvent, type ReactNode } from "react";
import { useMediaUrl } from "@/lib/media-url";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import type { SetupStatus, SourceSummaryModel, WorkflowMode } from "@/lib/api/types";
import { useApi } from "@/lib/api/context";
import { getSource, startExtraction, startSource } from "./api";
import { retryJob, renderReady } from "@/features/jobs/api";
import { RetryDialog } from "@/features/jobs/RetryDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { IconButton } from "@/components/app/IconButton";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Icons, type LucideIcon } from "@/components/app/icons";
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
import { WORKFLOW_MODES } from "@/features/settings/workflow-modes";
import { JobProgress } from "@/lib/ui/JobProgress";
import { PipelineStartDialog, type PipelineUntil } from "./PipelineStartDialog";

const SETUP_TONE: Record<SetupStatus, Tone> = {
  downloading: "info", needs_setup: "warn", ready_to_start: "accent", processing: "info", review: "warn", done: "ok", failed: "danger",
};

const MODE_TONE: Record<WorkflowMode, Tone> = { manual: "neutral", ai_review: "info", ai_auto: "accent" };
const MODE_ICON: Record<WorkflowMode, LucideIcon> = { manual: Icons.manual, ai_review: Icons.review, ai_auto: Icons.ai };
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
  // (WORKFLOW_MODES, pipelineStages, attentionLabel) is read again in the new language.
  const t = useT();
  const { locale } = useLocale();
  const percent = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 });
  const [pending, setPending] = useState(false);
  const [submittedKey, setSubmittedKey] = useState<string | null>(null);
  const inFlight = useRef(false);
  const [retryDialog, setRetryDialog] = useState(false);
  const [rerunExtractionDialog, setRerunExtractionDialog] = useState(false);
  const [startDialog, setStartDialog] = useState<StageKey | "restart" | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const { source, review, latest_render: render, current_job: currentJob } = summary;
  const summaryKey = `${source.editor_revision}:${review.job_id}:${review.job_revision}:${currentJob?.revision}:${render?.revision}`;
  const awaitingRefresh = submittedKey === summaryKey;
  const native = useNative();
  const thumb = useMediaUrl(projectId, summary.thumbnail_artifact_id);
  const [thumbFailed, setThumbFailed] = useState(false);
  const live = useJob(currentJob?.id ?? null, currentJob);
  const renderEntry = useSyncStore((s) => (render ? s.jobs[render.job_id] ?? null : null));
  const renderState = render ? (renderEntry && renderEntry.revision > render.revision ? renderEntry.state : render.state) : null;
  const frontier = useJob(review.job_id, currentJob?.id === review.job_id ? currentJob : null);
  const frontierState = frontier?.state ?? review.job_state;
  const frontierJob = frontier?.complete && frontier.job?.revision === frontier.revision && frontier.revision >= (review.job_revision ?? 0) ? frontier.job : null;
  const outcomeUnknown = review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN");
  const errorCode = frontierJob?.error_code ?? (outcomeUnknown ? "PROVIDER_OUTCOME_UNKNOWN" : null);
  const stages = pipelineStages(summary, frontierState, renderState);
  const aiMode = summary.effective_workflow_mode !== "manual";
  const aiActive = aiRunActive(summary);
  const modeInfo = WORKFLOW_MODES.find((m) => m.value === summary.effective_workflow_mode);
  const ModeIcon = modeInfo && MODE_ICON[modeInfo.value];
  const workflowStatus = summary.workflow_status === "none" ? null
    : { label: statusLabel(t, "batch.card.workflowStatus", summary.workflow_status), tone: WORKFLOW_STATUS_TONE[summary.workflow_status] ?? "neutral" };
  // The old approval address; it opens the studio on Review video.
  const approveTo = `${paths.editor(projectId, source.id)}?view=approve`;
  const statusTo = summary.workflow_status === "ai_config_missing" ? `${paths.settings}?section=workflow&show=ai`
    : summary.workflow_status === "awaiting_approval" ? approveTo : summary.workflow_status === "ai_needs_you" ? paths.source(projectId, source.id, "ai") : null;
  const title = source.title ?? t("batch.card.waitingTitle");
  const failed = review.state === "failed";
  const statusText = failed && review.job_kind ? t("batch.card.failedKind", { kind: jobKindLabel(review.job_kind) }) : summary.setup_status === "processing" ? phaseLabel(summary.phase) : statusLabel(t, "batch.card.setupStatus", summary.setup_status);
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
  const active = [frontier, live, renderEntry].find((j) => j && ["queued", "running"].includes(j.state));
  const running = !!active;
  // JobProgress drops the percentage only for an English "Initializing" step; its label is translated here, so decide on the raw step.
  const activeProgress = active?.state === "running" && !/^Initializing\b/i.test(active.step ?? "") ? active.progress : null;
  const activeStage = active ? stageOfKind(active === renderEntry ? "render" : active === frontier ? review.job_kind : currentJob?.kind) : null;
  const activeLabel = !active ? null : active.state === "queued" ? t("batch.card.queued") : active.step ? jobStepLabel(t, active.step) : t("batch.card.processing");
  const activeHint = activeLabel && activeProgress != null ? `${activeLabel} · ${percent.format(activeProgress)}` : activeLabel;
  const retryable = ["failed", "cancelled"].includes(frontierState ?? "") || outcomeUnknown;
  const downloadRetryable = review.job_kind === "download" && !!review.job_id && retryable;
  const nextStage = stages.find((s) => !["done", "skipped"].includes(s.state));
  const extractionNeedsReview = !!summary.pending_extraction_id;
  const staleInputs = review.reasons.includes("DEPENDENCIES_STALE");
  const vietsubReview = review.reasons.includes("VIETSUB_REVIEW_REQUIRED");
  const reviewAction = extractionNeedsReview ? t("batch.card.reviewNewSubtitles") : aiMode ? null
    : staleInputs ? t("batch.card.restartTranslation") : vietsubReview ? t("batch.card.reviewVietsub") : null;
  const reviewHint = extractionNeedsReview ? t("batch.card.newSubtitlesHint")
    : vietsubReview ? t("batch.card.vietsubHint") : t("batch.card.staleHint");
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
  async function rerunExtraction() {
    if (inFlight.current || running || awaitingRefresh) return;
    inFlight.current = true; setPending(true); setActionError(null);
    try {
      const detail = await getSource(api, projectId, source.id);
      if (!detail.extraction_config?.revision || !detail.source.source_hash) {
        throw new Error(t("batch.card.needsSaveFirst"));
      }
      await startExtraction(api, projectId, source.id, detail.extraction_config.revision, detail.source.source_hash);
      setRerunExtractionDialog(false);
      navigate(paths.extraction(projectId, source.id));
      await onChanged?.();
    } catch (error) {
      setActionError(toApiError(error));
    } finally { inFlight.current = false; setPending(false); }
  }
  async function restartTranslation(until: PipelineUntil) {
    if (inFlight.current || running || awaitingRefresh || extractionNeedsReview) return;
    inFlight.current = true; setPending(true); setActionError(null);
    try {
      const detail = await getSource(api, projectId, source.id);
      if (detail.pending_extraction) { navigate(paths.extraction(projectId, source.id)); return; }
      const result = await startSource(api, projectId, source.id, {
        expected_editor_revision: detail.source.editor_revision,
        expected_extraction_config_revision: detail.extraction_config?.revision ?? null,
        until, start_from: "translate",
      });
      if (!result.started) throw new Error(t("batch.card.anotherStepNeedsAttention"));
      setSubmittedKey(summaryKey);
      setStartDialog(null);
      await onChanged?.();
    } catch (error) {
      // Close the start dialog so the error banner under it is visible.
      setStartDialog(null); setActionError(toApiError(error));
    } finally { inFlight.current = false; setPending(false); }
  }
  function requestStage(key: StageKey) {
    if (!retryable && ["extract", "translate"].includes(key) && !extractionNeedsReview && !staleInputs) setStartDialog(key);
    else void runStage(key);
  }
  async function runStage(key: StageKey, acknowledge = false, until: PipelineUntil = "preview_rendered") {
    if (inFlight.current || running || awaitingRefresh) return;
    inFlight.current = true; setPending(true); setActionError(null);
    try {
      if (key === "extract" && extractionNeedsReview) { navigate(paths.extraction(projectId, source.id)); return; }
      if (nextStage?.state === "review" && !retryable) { navigate(paths.editor(projectId, source.id)); return; }
      if (retryable && review.job_id && key === nextStage?.key) {
        if (outcomeUnknown && !acknowledge) { setRetryDialog(true); return; }
        const job = await retryJob(api, projectId, review.job_id, acknowledge);
        useSyncStore.getState().applyJobSnapshot(job);
      } else if (key === "render" && source.batch_id) {
        const result = await renderReady(api, projectId, source.batch_id, [source.id]);
        const failure = result.results.find((r) => r.error_code);
        if (failure) throw new Error(attentionLabel(failure.error_code!));
      } else if (key !== "render") {
        if (key !== "download" && summary.setup_status === "needs_setup") {
          navigate(paths.setup(projectId, source.id)); return;
        }
        const detail = await getSource(api, projectId, source.id);
        if (detail.pending_extraction) { navigate(paths.extraction(projectId, source.id)); return; }
        const result = await startSource(api, projectId, source.id, {
          expected_editor_revision: detail.source.editor_revision,
          expected_extraction_config_revision: detail.extraction_config?.revision ?? null,
          until, start_from: key,
        });
        if (!result.started) throw new Error(t("batch.card.anotherStepNeedsAttention"));
      }
      setSubmittedKey(summaryKey);
      setStartDialog(null);
      setRetryDialog(false);
      await onChanged?.();
    } catch (error) {
      setStartDialog(null);
      const converted = toApiError(error);
      if (isApiError(converted, "ACKNOWLEDGEMENT_REQUIRED")) setRetryDialog(true);
      else setActionError(converted);
    } finally { inFlight.current = false; setPending(false); }
  }
  const stageName = (s: (typeof stages)[number], opensDetail: boolean): string => {
    if (opensDetail) return t("batch.stages.openStage", { label: s.label });
    if (aiMode) return s.detail;
    if (s.key === "download" && s.state === "failed") return t("batch.stages.downloadFailed");
    if (staleInputs && s.key === nextStage?.key) return t("batch.stages.reviewStage", { label: s.label });
    if (["done", "skipped"].includes(s.state)) return s.detail;
    const verb = retryable && s.key === nextStage?.key ? "retryStage" : s.state === "review" ? "reviewStage" : "startStage";
    return t(`batch.stages.${verb}`, { label: s.label });
  };
  const downloadFailedHere = downloadRetryable && stages[0].state === "failed";
  const canRegenerate = !aiMode && stages.some((s) => s.key === "extract" && s.state === "done");
  const locked = pending || running || awaitingRefresh;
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
        {thumb && !thumbFailed
          ? <img className="size-full object-cover" src={thumb} alt="" onError={() => setThumbFailed(true)} />
          : <div className="flex size-full items-center justify-center text-muted" data-testid="thumb-placeholder"><Icons.video aria-hidden="true" className="size-6" /></div>}
        {source.duration_ms ? <span className="absolute right-2 bottom-2 rounded-sm bg-text-strong/80 px-1.5 py-0.5 text-xs text-surface tabular-nums">{formatDurationMs(source.duration_ms, locale)}</span> : null}
      </Link>
      <div className="absolute top-2 left-2 flex items-center gap-1.5">
      <Hint content={platform}>
        <span className={cn("inline-flex size-7 items-center justify-center rounded-md outline-none", PLATFORM_CHIP[source.platform], "focus-visible:ring-2 focus-visible:ring-accent/40")} role="img" aria-label={platform} tabIndex={0}>
          {source.platform === "local" ? <Icons.video aria-hidden="true" className="size-4" /> : <img className="size-4" src={PLATFORM_LOGO[source.platform]} alt="" />}
        </span>
      </Hint>
      {modeInfo && ModeIcon && <Hint content={<><span className="font-medium">{modeInfo.label}</span><span className="mt-1 block text-xs">{aiActive ? t("studio.rail.aiRunning") : modeInfo.help}</span></>}>
        <span className={cn("inline-flex size-7 items-center justify-center rounded-md border outline-none focus-visible:ring-2 focus-visible:ring-accent/40", STAGE_TONE_CLASS[MODE_TONE[modeInfo.value]])}
          data-slot="mode" data-tone={MODE_TONE[modeInfo.value]} role="img" aria-label={modeInfo.label} aria-description={aiActive ? t("studio.rail.aiRunning") : undefined} tabIndex={0}>
          <span className={cn("inline-flex size-full items-center justify-center rounded-sm", aiActive && "bg-accent-solid text-on-accent motion-safe:animate-pulse")}>
            <ModeIcon aria-hidden="true" className="size-4" />
          </span>
        </span>
      </Hint>}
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
        <StatusBadge tone={failed ? "danger" : SETUP_TONE[summary.setup_status] ?? "neutral"}>{statusText}</StatusBadge>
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
          tooltip={reviewHint}
          disabled={locked}
          onClick={() => extractionNeedsReview ? navigate(paths.extraction(projectId, source.id)) : vietsubReview ? navigate(paths.editor(projectId, source.id)) : setStartDialog("restart")}
        />}
        {(downloadFailedHere || canRegenerate) && <span className="ml-auto inline-flex">
          {downloadFailedHere && <IconButton icon={Icons.retry} size="sm" label={t("batch.card.retryDownload")} disabled={locked} onClick={() => void runStage("download")} />}
          {canRegenerate && <IconButton icon={Icons.regenerate} size="sm" label={t("batch.card.regenerate")} disabled={locked} onClick={() => setRerunExtractionDialog(true)} />}
        </span>}
      </div>
      <Link className="truncate text-md font-medium text-text-strong hover:underline" to={paths.setup(projectId, source.id)} title={title}>{title}</Link>
      <ol className="flex items-center px-1 py-1.5" aria-label={t("batch.stages.label")}>
        {stages.map((s, i) => {
          const detail = stageDestination(s.key);
          const opensDetail = s.state === "done" && !!detail;
          const isNext = s.key === nextStage?.key;
          const disabled = !opensDetail && (aiMode || pending || awaitingRefresh || running || (extractionNeedsReview && !["download", "extract"].includes(s.key)) || !isNext || (s.key === "render" && !source.batch_id));
          const StageIcon = Icons[s.icon];
          const inProgress = s.key === activeStage || (!activeStage && s.state === "running");
          const hint = s.key === activeStage && activeHint ? `${s.label}: ${activeHint}` : `${s.detail}${opensDetail ? t("batch.stages.openDetails") : !running && isNext ? t("batch.stages.clickToContinue") : ""}`;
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
                  onClick={() => opensDetail || staleInputs ? openStageDetail(s.key) : requestStage(s.key)}
                >
                  <StageIcon aria-hidden="true" />
                </Button>
                {inProgress && <StageRing label={activeLabel ?? s.detail} value={s.key === activeStage ? activeProgress : null} />}
              </span>
            </Hint>
          </li>;
        })}
      </ol>
      {aiActive && summary.ai_run?.detail && !(running && active && activeLabel) && <p className="text-sm text-muted">{jobStepLabel(t, summary.ai_run.detail)}</p>}
      {aiMode && summary.ai_run?.error && !aiActive && <p className="text-sm text-danger wrap-anywhere">{t("batch.card.aiStopped", { reason: compactAIRunError(t, summary.ai_run.error) })}
        {aiLeft.length > 0 && <> {t("studio.ai.pending.summary", { items: aiLeft.join("; ") })}</>}</p>}
      {aiMode && summary.ai_run && !aiActive && <div className="flex flex-wrap gap-2">
        <Button asChild variant="outline" size="sm"><Link to={summary.ai_run.state === "completed" ? approveTo : paths.source(projectId, source.id, "ai")}>{t("batch.card.askAiRevise")}</Link></Button>
      </div>}
      {!aiMode && !running && review.job_kind === "translate" && frontierState === "completed" && <p className="text-sm text-muted">
        {t("batch.card.vietsubReady")} <Link className="text-accent-strong underline-offset-4 hover:underline" to={paths.editor(projectId, source.id)}>{t("batch.card.reviewInEditor")}</Link>
      </p>}
      {running && active && activeLabel && <JobProgress bar={false} label={activeLabel} progress={activeProgress} startedAt={active.startedAt} action={<JobActions projectId={projectId} jobId={active.job?.id ?? (active === frontier ? review.job_id! : currentJob?.id ?? render!.job_id)} state={active.state} cancelOnly onChanged={() => void onChanged?.()} />} />}
      <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
      {startDialog && <PipelineStartDialog pending={pending} onClose={() => setStartDialog(null)} onStart={(until) => void (startDialog === "restart" ? restartTranslation(until) : runStage(startDialog, false, until))} />}
      <RetryDialog open={retryDialog} pending={pending} onClose={() => setRetryDialog(false)} onConfirm={() => { if (nextStage) void runStage(nextStage.key, true); }} />
      <ConfirmDialog open={rerunExtractionDialog} destructive={false} title={t("batch.card.regenerateTitle")} message={t("batch.card.regenerateMessage")} confirmLabel={t("batch.card.regenerate")} onCancel={() => setRerunExtractionDialog(false)} onConfirm={() => void rerunExtraction()} pending={pending} />
      {render && renderState === "completed" && <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => void native.revealInFolder(projectId, `outputs/${source.id}`).catch(() => notify(t("studio.menu.openOutputFailed"), "error"))}><Icons.folder aria-hidden="true" />{t("batch.card.output")}</Button>
      </div>}
    </div>
  </article>;
}
