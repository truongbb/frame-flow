import { useState } from "react";
import { Link } from "react-router";
import { hasMessage, useT } from "@/i18n";
import { jobStateLabel } from "@/i18n/engine";
import { paths } from "@/app/paths";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { useJob } from "@/features/jobs/sync-context";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { RenderedPreviewDialog } from "./RenderedPreviewDialog";
import { selectDirty } from "./studio-store";
import { useStudioSelector } from "./use-studio-spec";
import { useVideoBlocked } from "./use-video-blocked";

/** Under the stage: the rendered preview's state, Render preview, Export full video and Review video. */
export function StageActions() {
  const t = useT();
  const { projectId, sourceId, studio, player } = useStudioContext();
  const previewDep = useEditorState((e) => e.derivedResources?.preview.dependencies.preview_render);
  // `engine_changed`: the saved voice was made with another engine than the video now uses.
  const engineChanged = useEditorState((e) => !!e.derivedResources?.preview.dependencies.voice_track?.engine_changed);
  const video = useStudio((s) => s.video);
  const job = useJob(video.jobId);
  const disabled = useVideoBlocked();
  // The AI panel plays the preview only while it asks for approval (AIPanel.tsx); otherwise it opens here.
  const approving = useStudio((s) => s.detail?.effective_workflow_mode !== "manual" && s.detail?.workflow_status === "awaiting_approval");
  const [reviewing, setReviewing] = useState(false);
  // The engine compares the preview with the saved video only; edits still in the draft make it out of date too.
  const dirty = useStudioSelector(selectDirty);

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
        {previewDep?.artifact_id && (approving
          ? <Button asChild variant="outline">
              <Link to={paths.source(projectId, sourceId, "ai")}><Icons.approve aria-hidden="true" />{t("studio.stage.reviewVideo")}</Link>
            </Button>
          : <Button type="button" variant="outline" onClick={() => { player.current?.pause(); setReviewing(true); }}>
              <Icons.approve aria-hidden="true" />{t("studio.stage.reviewVideo")}
            </Button>)}
        <Button type="button" variant="outline" disabled={disabled} onClick={() => void studio.getState().renderPreview()}>
          <Icons.render aria-hidden="true" />{t("studio.stage.renderPreview")}
        </Button>
        <Button type="button" disabled={disabled} onClick={() => void studio.getState().exportFull()}>
          <Icons.export aria-hidden="true" />{t("studio.stage.exportFull")}
        </Button>
      </div>
      {reviewing && previewDep?.artifact_id && <RenderedPreviewDialog projectId={projectId} artifactId={previewDep.artifact_id}
        stale={dirty || previewDep.state !== "current"} onClose={() => setReviewing(false)} />}
    </div>
  );
}
