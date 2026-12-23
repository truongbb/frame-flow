import { Link } from "react-router";
import { hasMessage, useT } from "@/i18n";
import { jobStateLabel } from "@/i18n/engine";
import { paths } from "@/app/paths";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { useJob } from "@/features/jobs/sync-context";
import { selectDirty } from "./studio-store";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

const ACTIVE = ["created", "queued", "running"];
const ENDED = ["completed", "failed", "cancelled"];
/** Jobs that write the video or its voice: a video action waits for them (EditorPage.tsx:308). */
const VIDEO_JOB_KINDS = ["render", "preview_render", "tts"];

/** Under the stage: the rendered preview's state, Render preview, Export full video and Review video (ApproximationNotice.tsx). */
export function StageActions() {
  const t = useT();
  const { projectId, sourceId, studio } = useStudioContext();
  const previewDep = useEditorState((e) => e.derivedResources?.preview.dependencies.preview_render);
  const finalDep = useEditorState((e) => e.derivedResources?.preview.dependencies.render);
  // `engine_changed`: the saved voice was made with another engine than the video now uses.
  const engineChanged = useEditorState((e) => !!e.derivedResources?.preview.dependencies.voice_track?.engine_changed);
  // Video actions save the editor draft and render the saved video: never over unsaved drafts, during a save, or
  // while a run action (start, mode, engine) is in progress.
  const blocked = useStudioSelector((s, e) => selectDirty(s, e) || s.saving || s.busy);
  const aiRunning = useStudio((s) => s.detail?.workflow_status === "ai_running");
  const jobRunning = useStudio((s) => !!s.detail?.jobs.some((j) => VIDEO_JOB_KINDS.includes(j.kind) && ACTIVE.includes(j.state)));
  const video = useStudio((s) => s.video);
  const job = useJob(video.jobId);
  const queuedAction = !!video.jobId && (!job || !ENDED.includes(job.state));
  const pendingDep = [previewDep?.job_state, finalDep?.job_state].some((s) => ACTIVE.includes(s ?? ""));
  const disabled = blocked || !!video.busy || aiRunning || jobRunning || queuedAction || pendingDep;

  const previewState = previewDep?.state ?? "none";
  const stateKey = `studio.stage.previewStates.${previewState}`;
  const status = job?.state === "completed" ? t("studio.stage.jobCompleted")
    : job?.state === "failed" || job?.state === "cancelled" ? t("studio.stage.jobEnded") : video.notice;
  return (
    <div className="flex shrink-0 flex-col gap-2 border-t border-border bg-surface px-3 py-2">
      <p className="text-sm text-muted">{t("studio.stage.previewNote")}</p>
      <p className="text-sm text-muted-strong">
        {t("studio.stage.previewState", { state: hasMessage(stateKey) ? t(stateKey) : previewState })}
        {previewDep?.job_state ? ` · ${jobStateLabel(t, previewDep.job_state)}` : ""}
      </p>
      {video.error && <p role="alert" className="text-sm text-danger">{video.error}</p>}
      {status && <p role="status" className="text-sm text-text-body">{status}</p>}
      <div role="group" aria-label={t("studio.stage.actions")} className="flex flex-wrap items-center gap-2">
        {engineChanged && <p role="status" className="text-sm text-warn">{t("studio.stage.voiceRegenerate")}</p>}
        {previewDep?.artifact_id && <Button asChild variant="outline">
          <Link to={paths.source(projectId, sourceId, "ai")}><Icons.approve aria-hidden="true" />{t("studio.stage.reviewVideo")}</Link>
        </Button>}
        <Button type="button" variant="outline" disabled={disabled} onClick={() => void studio.getState().renderPreview()}>
          <Icons.render aria-hidden="true" />{t("studio.stage.renderPreview")}
        </Button>
        <Button type="button" disabled={disabled} onClick={() => void studio.getState().exportFull()}>
          <Icons.export aria-hidden="true" />{t("studio.stage.exportFull")}
        </Button>
      </div>
    </div>
  );
}
