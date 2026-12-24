import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { useJob } from "@/features/jobs/sync-context";
import { useEditorState, useStudio } from "./StudioContext";
import { useReviewPreview } from "./use-review-preview";

/** Under the stage, only while there is something to say: how the last preview, export or voice action went, or a voice made with another engine. */
export function StageStatus() {
  const t = useT();
  // `engine_changed`: the saved voice was made with another engine than the video now uses.
  const engineChanged = useEditorState((e) => !!e.derivedResources?.preview.dependencies.voice_track?.engine_changed);
  const video = useStudio((s) => s.video);
  const job = useJob(video.jobId);
  const { available, review, dialog } = useReviewPreview();
  const completed = job?.state === "completed";
  const status = completed ? t("studio.stage.jobCompleted")
    : job?.state === "failed" || job?.state === "cancelled" ? t("studio.stage.jobEnded") : video.notice;
  if (!engineChanged && !video.error && !status) return null;
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-border bg-surface px-3 py-2">
      {engineChanged && <p role="status" className="text-sm text-warn">{t("studio.stage.voiceRegenerate")}</p>}
      {video.error && <p role="alert" className="text-sm text-danger">{video.error}</p>}
      {status && <p role="status" className="text-sm text-text-body">{status}</p>}
      {completed && available && <Button type="button" variant="outline" size="sm" onClick={review}>
        <Icons.approve aria-hidden="true" />{t("studio.stage.reviewVideo")}
      </Button>}
      {dialog}
    </div>
  );
}
