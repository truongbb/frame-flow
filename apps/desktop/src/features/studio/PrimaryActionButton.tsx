import { useEffect, type ReactNode } from "react";
import { useT, type MessageKey } from "@/i18n";
import { jobKindLabel, jobStateLabel, jobStepLabel } from "@/i18n/engine";
import type { JobKind, JobState } from "@/lib/api/types";
import { JobProgress } from "@/lib/ui/JobProgress";
import { notify } from "@/lib/ui/notifications";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { JobActions } from "@/features/jobs/JobActions";
import { JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { focusFirstConflict } from "./conflict-focus";
import type { PrimaryAction } from "./primary-action";
import { selectCanSave } from "./studio-store";
import { useStudio, useStudioContext } from "./StudioContext";
import { saveBlocker } from "./top-bar-state";
import { useOpenOutput } from "./use-open-output";
import { useStartPipeline } from "./use-start-pipeline";
import { useStudioSelector } from "./use-studio-spec";
import { useVideoBlocked } from "./use-video-blocked";

/** The studio's one primary action, as `primaryAction` picked it; `secondary` when it stands next to that one. */
export function PrimaryActionButton({ action, secondary = false }: { action: PrimaryAction; secondary?: boolean }) {
  const t = useT();
  const { panel, setPanel } = useStudioContext();
  const openOutput = useOpenOutput();
  switch (action.kind) {
    case "save": return <SaveAction />;
    case "resolveConflict": return <ActionButton icon={Icons.warning} label="studio.primary.resolveConflict" onClick={focusFirstConflict} />;
    case "progress": return action.jobId
      ? <JobStatus key={action.jobId} jobId={action.jobId} kind="download" cancellable={false} />
      : <ProgressRow kind={jobKindLabel(t, "download")} status={jobStateLabel(t, "running")} progress={null} />;
    case "cancel": return <JobStatus key={action.jobId} jobId={action.jobId} kind={action.jobKind} cancellable={action.cancellable} />;
    case "reviewSubtitles": return <ActionButton icon={Icons.subtitles} label="studio.primary.reviewSubtitles" onClick={() => setPanel("subtitles")} />;
    case "retry": return <RetryAction jobId={action.jobId} jobState={action.jobState} errorCode={action.errorCode} />;
    case "reviewAI": return panel === "review" ? null : <ActionButton icon={Icons.approve} label="studio.primary.reviewAI" secondary={secondary} onClick={() => setPanel("review")} />;
    case "start": return <StartAction />;
    case "generateVoice": return <VideoAction kind="generateVoice" />;
    case "export": return <VideoAction kind="export" />;
    case "openOutput": return <ActionButton icon={Icons.folder} label="studio.primary.openOutput" onClick={openOutput} />;
    case "none": return null;
  }
}

/** Retries a failed, cancelled or stopped job; also shown next to another primary action. */
export function RetryAction({ jobId, jobState, errorCode }: { jobId: string; jobState: JobState; errorCode: string | null }) {
  const { projectId, studio } = useStudioContext();
  return <JobActions key={jobId} projectId={projectId} jobId={jobId} state={jobState} errorCode={errorCode}
    onChanged={() => void studio.getState().reloadDetail()} />;
}

/** A labelled action. While disabled it can say why, in a tooltip on a focusable wrapper (as IconButton's `disabledReason`). */
function ActionButton({ icon: Icon, label, disabled = false, secondary = false, reasons = [], shortcut, onClick }: {
  icon: LucideIcon; label: MessageKey; disabled?: boolean; secondary?: boolean; reasons?: MessageKey[]; shortcut?: string; onClick(): void;
}) {
  const t = useT();
  const explain = disabled && reasons.length > 0;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span tabIndex={explain ? 0 : undefined} className="inline-flex shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
          <Button type="button" size="lg" variant={secondary ? "outline" : "default"} disabled={disabled} aria-keyshortcuts={shortcut} onClick={onClick}>
            <Icon aria-hidden="true" />{t(label)}
          </Button>
        </span>
      </TooltipTrigger>
      {explain && <TooltipContent>{reasons.map((reason) => <div key={reason}>{t(reason)}</div>)}</TooltipContent>}
    </Tooltip>
  );
}

function SaveAction() {
  const { studio } = useStudioContext();
  const canSave = useStudioSelector(selectCanSave);
  const blocker = useStudioSelector(saveBlocker);
  return <ActionButton icon={Icons.save} label="studio.primary.save" shortcut="Mod+S" disabled={!canSave} reasons={blocker ? [blocker] : []}
    onClick={() => void studio.getState().saveAll()} />;
}

function StartAction() {
  const { reasons, disabled, begin, dialog } = useStartPipeline();
  return <>
    <ActionButton icon={Icons.start} label="studio.primary.start" disabled={disabled} reasons={reasons} onClick={begin} />
    {dialog}
  </>;
}

/** Makes the voice or exports the video, then follows the queued job in the top bar. */
export function VideoAction({ kind }: { kind: "generateVoice" | "export" }) {
  const t = useT();
  const { studio } = useStudioContext();
  const blocked = useVideoBlocked();
  const run = async () => {
    const before = studio.getState().video.jobId;
    await (kind === "export" ? studio.getState().exportFull() : studio.getState().generateVoice());
    if (studio.getState().video.jobId === before) return;                 // failed: StageStatus or the review screen shows video.error
    if (kind === "generateVoice") notify(t("studio.primary.voiceQueued"));
    await studio.getState().reloadDetail();                               // the queued job's progress and Cancel take over
  };
  return <ActionButton icon={kind === "export" ? Icons.export : Icons.voice} label={`studio.primary.${kind}` as const} disabled={blocked} onClick={() => void run()} />;
}

/** A job's live progress, with Cancel when it has one. */
function JobStatus({ jobId, kind, cancellable }: { jobId: string; kind: JobKind; cancellable: boolean }) {
  const t = useT();
  const { projectId, studio, editor } = useStudioContext();
  const fallback = useStudio((s) => s.detail?.current_job?.id === jobId ? s.detail.current_job : s.detail?.jobs.find((j) => j.id === jobId) ?? null);
  const job = useJob(jobId, fallback);
  // A job can end without an event reaching the studio (polling only): then its snapshot re-reads the video.
  const ended = !!job && JOB_TERMINAL_OR_REVIEW.has(job.state);
  useEffect(() => {
    if (!ended) return;
    void studio.getState().reloadDetail();
    editor.getState().refreshResources();
  }, [ended, studio, editor]);
  const running = job?.state === "running";
  const state = job?.state ?? "queued";
  // An initializing step has nothing to measure yet; decide on the raw step, since its label is translated.
  const initializing = /^Initializing\b/i.test(job?.step ?? "");
  return <ProgressRow kind={jobKindLabel(t, kind)} status={running && job.step ? jobStepLabel(t, job.step) : jobStateLabel(t, state)}
    progress={running && !initializing ? job.progress : null} startedAt={job?.startedAt}
    action={cancellable && !ended ? <JobActions projectId={projectId} jobId={jobId} state={state} cancelOnly onChanged={() => void studio.getState().reloadDetail()} /> : undefined} />;
}

function ProgressRow({ kind, status, progress, startedAt, action }: {
  kind: string; status: string; progress: number | null; startedAt?: string | null; action?: ReactNode;
}) {
  return (
    <div className="ms-2 w-88"><JobProgress compact label={`${kind} · ${status}`} progress={progress} startedAt={startedAt} action={action} /></div>
  );
}
