import { useRef, useState } from "react";
import { useMediaUrl } from "@/lib/media-url";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import type { SourceSummaryModel } from "@/lib/api/types";
import { useApi } from "@/lib/api/context";
import { getSource, startExtraction, startSource } from "./api";
import { retryJob, renderReady } from "@/features/jobs/api";
import { RetryDialog } from "@/features/jobs/RetryDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { toApiError } from "@/lib/use-resource";
import type { ApiError } from "@/lib/api/errors";
import { isApiError } from "@/lib/api/errors";
import { formatDurationMs } from "@/lib/format";
import { Icon } from "@/lib/ui/Icon";
import { Tooltip } from "@/lib/ui/Tooltip";
import { JobActions } from "@/features/jobs/JobActions";
import { attentionLabel, jobKindLabel } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { Tone } from "@/features/jobs/status-tones";
import { PLATFORM_LABEL } from "./labels";
import rednoteLogo from "@/assets/platforms/rednote.svg";
import bilibiliLogo from "@/assets/platforms/bilibili.svg";
import douyinLogo from "@/assets/platforms/douyin.svg";
import { SETUP_STATUS_LABEL } from "./video-setup-model";
import { aiRunActive, pipelineStages, STAGE_TONE, type StageKey } from "./pipeline-stages";
import { WORKFLOW_MODES } from "@/features/settings/workflow-modes";
import { JobProgress } from "@/lib/ui/JobProgress";
import "./library-repair.css";
import { PipelineStartDialog, type PipelineUntil } from "./PipelineStartDialog";

const SETUP_TONE: Record<string, Tone> = {
  downloading: "info", needs_setup: "warn", ready_to_start: "accent", processing: "info", review: "warn", done: "ok", failed: "danger",
};

const MODE_TONE: Record<string, Tone> = { manual: "neutral", ai_review: "info", ai_auto: "accent" };
type WorkflowStatusKey = Exclude<SourceSummaryModel["workflow_status"], "none">;
const WORKFLOW_STATUS: Record<WorkflowStatusKey, { label: string; tone: Tone }> = {
  ai_running: { label: "AI đang chạy", tone: "info" },
  awaiting_approval: { label: "Chờ duyệt", tone: "warn" },
  ai_needs_you: { label: "AI cần bạn", tone: "warn" },
  ai_config_missing: { label: "Cần cấu hình AI", tone: "danger" },
};

export function SourceCard({ projectId, summary, onChanged }: { projectId: string; summary: SourceSummaryModel; onChanged?(): void | Promise<unknown> }) {
  const api = useApi();
  const navigate = useNavigate();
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
  const workflowStatus = summary.workflow_status === "none" ? null : WORKFLOW_STATUS[summary.workflow_status];
  // The Duyệt (approval) screen is the Editor route with an approve view marker.
  const approveTo = `${paths.editor(projectId, source.id)}?view=approve`;
  const statusTo = summary.workflow_status === "ai_config_missing" ? `${paths.settings}?section=workflow`
    : summary.workflow_status === "awaiting_approval" || summary.workflow_status === "ai_needs_you" ? approveTo : null;
  const title = source.title ?? "Video — waiting for download";
  const failed = review.state === "failed";
  const statusText = failed && review.job_kind ? `${jobKindLabel(review.job_kind)} failed` : SETUP_STATUS_LABEL[summary.setup_status];
  // The review frontier points at the failed job even after a later job (for example a
  // preview render) becomes current. Preserve the server's actionable admission detail.
  const frontierDetail = frontierJob?.state === "failed" ? frontierJob.error_detail?.trim() : null;
  const issues = review.reasons.map((reason) =>
    (reason === "TTS_LOCAL_OOM" || reason === "TTS_LOCAL_FAILED" || reason === "LOCAL_PROVIDER_UNAVAILABLE") && reason === errorCode && frontierDetail
      ? frontierDetail : attentionLabel(reason));
  const active = [frontier, live, renderEntry].find((j) => j && ["queued", "running"].includes(j.state));
  const running = !!active;
  const retryable = ["failed", "cancelled"].includes(frontierState ?? "") || outcomeUnknown;
  const downloadRetryable = review.job_kind === "download" && !!review.job_id && retryable;
  const nextStage = stages.find((s) => !["done", "skipped"].includes(s.state));
  const extractionNeedsReview = !!summary.pending_extraction_id;
  const staleInputs = review.reasons.includes("DEPENDENCIES_STALE");
  const vietsubReview = review.reasons.includes("VIETSUB_REVIEW_REQUIRED");
  const reviewAction = extractionNeedsReview ? "Review new subtitles" : aiMode ? null : staleInputs ? "Restart Translation and Voice" : vietsubReview ? "Review Vietsub" : null;
  const reviewHint = extractionNeedsReview
    ? "New subtitles are ready. Click to review and approve them."
    : vietsubReview ? "Review and edit Vietsub in the Editor, then choose Generate voice."
      : "Subtitles or settings changed. Click to restart Translation and Voice with the current subtitles.";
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
        throw new Error("Save subtitle settings and finish downloading before regenerating subtitles.");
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
      if (!result.started) throw new Error("Another step needs attention. Open this video's Logs before starting a new run.");
      setSubmittedKey(summaryKey);
      setStartDialog(null);
      await onChanged?.();
    } catch (error) { setActionError(toApiError(error)); }
    finally { inFlight.current = false; setPending(false); }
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
        if (!result.started) throw new Error("Another step needs attention. Open this video's Logs before starting a new run.");
      }
      setSubmittedKey(summaryKey);
      setStartDialog(null);
      setRetryDialog(false);
      await onChanged?.();
    } catch (error) {
      const converted = toApiError(error);
      if (isApiError(converted, "ACKNOWLEDGEMENT_REQUIRED")) setRetryDialog(true);
      else setActionError(converted);
    } finally { inFlight.current = false; setPending(false); }
  }
  return <article className="source-card" aria-label={title}>
    <div className="source-thumb-wrap">
      <Link className="source-thumb" to={paths.setup(projectId, source.id)} aria-label={`Open ${title}`}>
        {thumb && !thumbFailed ? <img src={thumb} alt="" onError={() => setThumbFailed(true)} /> : <div className="thumb-placeholder" data-testid="thumb-placeholder"><Icon name="film" size={24} /></div>}
        {source.duration_ms ? <span className="duration">{formatDurationMs(source.duration_ms)}</span> : null}
      </Link>
      <Tooltip align="start" placement="below" className="source-platform-badge" content={PLATFORM_LABEL[source.platform]}>
        {(id) => <span className={`platform-logo platform-${source.platform}`} role="img" aria-label={PLATFORM_LABEL[source.platform]} aria-describedby={id} tabIndex={0}>
          {source.platform === "local" ? <Icon name="film" size={18} /> : <img src={{ rednote: rednoteLogo, bilibili: bilibiliLogo, douyin: douyinLogo }[source.platform]} alt="" />}
        </span>}
      </Tooltip>
      {issues.length > 0 && !reviewAction && <Tooltip align="end" placement="below" className={`card-alert ${failed ? "is-failed" : ""}`} content={<ul className="tip-list">{issues.map((i) => <li key={i}>{i}</li>)}</ul>}>
        {(id) => <button type="button" className="card-alert-button" aria-label={`${issues.length === 1 ? "Problem" : `${issues.length} problems`}: ${issues.join(" ")}`} aria-describedby={id}><Icon name="alert" size={16} /></button>}
      </Tooltip>}
    </div>
    <div className="source-body">
      <div className="source-meta">
        <span className={`tone-pill tone-${failed ? "danger" : SETUP_TONE[summary.setup_status] ?? "neutral"}`}>{statusText}</span>
        {modeInfo && <Tooltip align="start" placement="below" content={modeInfo.help}>
          {(id) => <span className={`tone-pill mode-pill tone-${MODE_TONE[modeInfo.value] ?? "neutral"}`} aria-describedby={id} tabIndex={0}>{modeInfo.label}</span>}
        </Tooltip>}
        {workflowStatus && (statusTo
          ? <Link className={`tone-pill workflow-status-pill tone-${workflowStatus.tone}`} to={statusTo}>{workflowStatus.label}</Link>
          : <span className={`tone-pill workflow-status-pill tone-${workflowStatus.tone}`}>{workflowStatus.label}</span>)}
        {reviewAction && <Tooltip align="start" placement="below" className="source-review-action" content={reviewHint}>
          {(id) => <button type="button" className="review-action-button" aria-label={reviewAction} aria-describedby={id} disabled={pending || running || awaitingRefresh} onClick={() => extractionNeedsReview ? navigate(paths.extraction(projectId, source.id)) : vietsubReview ? navigate(paths.editor(projectId, source.id)) : setStartDialog("restart")}><Icon name="alert" size={18} /></button>}
        </Tooltip>}
      </div>
      <Link className="source-title" to={paths.setup(projectId, source.id)} title={title}>{title}</Link>
      <ol className="stage-strip" aria-label="Pipeline steps">
        {stages.map((s) => { const detail = stageDestination(s.key); const opensDetail = s.state === "done" && !!detail; const disabled = !opensDetail && (aiMode || pending || awaitingRefresh || running || (extractionNeedsReview && !["download", "extract"].includes(s.key)) || s.key !== nextStage?.key || (s.key === "render" && !source.batch_id)); const stageLabel = s.key === "download" && s.state === "failed" ? "Download failed" : null; return <li key={s.key} data-state={s.state}><span className="stage-control"><Tooltip content={`${s.detail}${opensDetail ? " · Open details" : !running && s.key === nextStage?.key ? " · Click to continue" : ""}`}>
          {(id) => <button type="button" className={`stage-dot tone-${STAGE_TONE[s.state]} ${s.state === "running" ? "is-running" : ""} ${!running && s.key === nextStage?.key ? "is-next" : ""}`} disabled={disabled} aria-label={opensDetail ? `Open ${s.label}` : aiMode ? s.detail : stageLabel ?? (staleInputs && s.key === nextStage?.key ? `Review ${s.label}` : ["done", "skipped"].includes(s.state) ? s.detail : `${retryable && s.key === nextStage?.key ? "Retry" : s.state === "review" ? "Review" : "Start"} ${s.label}`)} aria-describedby={id} aria-current={s.key === nextStage?.key ? "step" : undefined} onClick={() => opensDetail || staleInputs ? openStageDetail(s.key) : requestStage(s.key)}><Icon name={s.icon} size={16} /></button>}
        </Tooltip>{s.key === "download" && s.state === "failed" && downloadRetryable && <Tooltip className="stage-rerun-anchor stage-retry-anchor" content="Retry download">
          {(id) => <button type="button" className="stage-rerun" aria-label="Retry Download" aria-describedby={id} disabled={pending || running || awaitingRefresh} onClick={() => void runStage("download")}><Icon name="refresh" size={13} /></button>}
        </Tooltip>}{!aiMode && s.key === "extract" && s.state === "done" && <Tooltip className="stage-rerun-anchor" content="Regenerate subtitles">
          {(id) => <button type="button" className="stage-rerun" aria-label="Regenerate subtitles" aria-describedby={id} disabled={pending || running || awaitingRefresh} onClick={() => setRerunExtractionDialog(true)}><Icon name="regenerate" size={13} /></button>}
        </Tooltip>}</span></li>; })}
      </ol>
      {aiActive && summary.ai_run?.detail && <p className="field-help ai-run-detail">{summary.ai_run.detail}</p>}
      {aiMode && summary.ai_run && !aiActive && <div className="source-actions">
        <Link className="button secondary small" to={approveTo}>Yêu cầu AI sửa</Link>
      </div>}
      {!aiMode && !running && review.job_kind === "translate" && frontierState === "completed" && <p className="field-help">Vietsub is ready. <Link className="text-link" to={paths.editor(projectId, source.id)}>Review Vietsub in Editor</Link> before starting Voice.</p>}
      {running && active && <JobProgress label={active.state === "queued" ? "Queued — waiting for a worker" : active.step || "Processing video"} progress={active.state === "running" ? active.progress : null} startedAt={active.startedAt} action={<JobActions projectId={projectId} jobId={active.job?.id ?? (active === frontier ? review.job_id! : currentJob?.id ?? render!.job_id)} state={active.state} cancelOnly onChanged={() => void onChanged?.()} />} />}
      <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
      {startDialog && <PipelineStartDialog pending={pending} onClose={() => setStartDialog(null)} onStart={(until) => void (startDialog === "restart" ? restartTranslation(until) : runStage(startDialog, false, until))} />}
      <RetryDialog open={retryDialog} pending={pending} onClose={() => setRetryDialog(false)} onConfirm={() => { if (nextStage) void runStage(nextStage.key, true); }} />
      <ConfirmDialog open={rerunExtractionDialog} title="Regenerate subtitles?" message="Generate new subtitles from this video? If you edited the current subtitles, you will be asked before replacing them. Translation and Voice must be run again after replacement." confirmLabel="Regenerate subtitles" onCancel={() => setRerunExtractionDialog(false)} onConfirm={() => void rerunExtraction()} pending={pending} />
      {render && renderState === "completed" ? <div className="source-actions">
        {render && renderState === "completed" && <button type="button" className="button secondary small" onClick={() => void native.revealInFolder(projectId, `outputs/${source.id}`).catch(() => undefined)}><Icon name="folder" size={14} />Output</button>}
      </div> : null}
    </div>
  </article>;
}
