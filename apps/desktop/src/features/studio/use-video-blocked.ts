import { useJob } from "@/features/jobs/sync-context";
import { ACTIVE_JOB_STATES, JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import type { JobKind, JobState } from "@/lib/api/types";
import { selectDirty } from "./studio-store";
import { useEditorState, useStudio } from "./StudioContext";
import { useStudioSelector } from "./use-studio-spec";

/** Jobs that write the video or its voice: a video action waits for them (EditorPage.tsx:308). */
const VIDEO_JOB_KINDS: JobKind[] = ["render", "preview_render", "tts"];
const isActive = (state: JobState | null | undefined) => !!state && ACTIVE_JOB_STATES.has(state);

/** Video actions (preview, export, voice) save the editor draft and work on the saved video: never over unsaved drafts,
 *  during a save, a run action (start, mode, engine) or an AI run, nor while a job already writes the video. */
export function useVideoBlocked(): boolean {
  const blocked = useStudioSelector((s, e) => selectDirty(s, e) || s.saving || s.busy || !!s.video.busy || s.detail?.workflow_status === "ai_running");
  const jobRunning = useStudio((s) => !!s.detail?.jobs.some((j) => VIDEO_JOB_KINDS.includes(j.kind) && isActive(j.state)));
  const jobId = useStudio((s) => s.video.jobId);
  const job = useJob(jobId);
  // The job this page queued last, until it ends or stops for review.
  const queued = !!jobId && (!job || !JOB_TERMINAL_OR_REVIEW.has(job.state));
  const pendingDep = useEditorState((e) => {
    const deps = e.derivedResources?.preview.dependencies;
    return isActive(deps?.preview_render?.job_state) || isActive(deps?.render?.job_state);
  });
  return blocked || jobRunning || queued || pendingDep;
}
