import type { IconName } from "@/components/app/icons";
import { translate } from "@/i18n";
import type { Tone } from "@/features/jobs/status-tones";
import type { JobState, SourceSummaryModel } from "@/lib/api/types";

export type StageKey = "download" | "extract" | "translate" | "tts" | "render";
export type StageState = "pending" | "running" | "done" | "review" | "failed" | "skipped";
export interface Stage { key: StageKey; label: string; icon: IconName; state: StageState; detail: string }

const STAGES: { key: StageKey; icon: IconName }[] = [
  { key: "download", icon: "download" },
  { key: "extract", icon: "subtitles" },
  { key: "translate", icon: "translate" },
  { key: "tts", icon: "voice" },
  { key: "render", icon: "render" },
];
/** Where each pipeline job kind sits on the card's stage strip. */
const KIND_STAGE: Record<string, StageKey> = {
  download: "download", proxy: "download", separate: "extract", extract: "extract", translate: "translate", tts: "tts",
  preview_render: "render", render: "render",
};
/** The stage a job of this kind belongs to. */
export const stageOfKind = (kind: string | null | undefined): StageKey | null => (kind ? KIND_STAGE[kind] ?? null : null);
const ORDER: StageKey[] = STAGES.map((s) => s.key);
/** In the AI modes the last stage is the preview the AI stops at; final render is the user's decision. */
const stageLabel = (key: StageKey, ai: boolean): string =>
  ai && key === "render" ? translate("batch.stages.preview") : translate(`batch.stages.${key}`);
const AI_ACTIVE = ["queued", "running", "waiting_job"];

/** True for an AI-mode video that has an AI run in flight (`queued|running|waiting_job`). */
export const aiRunActive = (summary: SourceSummaryModel): boolean =>
  summary.effective_workflow_mode !== "manual" && !!summary.ai_run && AI_ACTIVE.includes(summary.ai_run.state);
/** AI checks remain part of Preview even when the run pauses or stops. */
const followsAiRun = (summary: SourceSummaryModel): boolean =>
  summary.effective_workflow_mode !== "manual" && !!summary.ai_run;

export const STAGE_TONE: Record<StageState, Tone> = {
  pending: "neutral", running: "info", done: "ok", review: "warn", failed: "danger", skipped: "neutral",
};

function fromJob(state: JobState | null | undefined): StageState {
  switch (state) {
    case "completed": return "done";
    case "failed": case "cancelled": return "failed";
    case "waiting_review": return "review";
    case "queued": case "running": return "running";
    default: return "pending";
  }
}

/**
 * Derives the five stage badges of a video card from its summary. The review frontier is the furthest job of the
 * latest pipeline chain: stages before it are done, its own stage takes the job state, later stages are pending.
 * Download and subtitle extraction have their own stored status, which wins when known.
 */
export function pipelineStages(summary: SourceSummaryModel, liveState?: JobState | null, renderState?: JobState | null): Stage[] {
  const { source, review } = summary;
  const states: Record<StageKey, StageState> = { download: "pending", extract: "pending", translate: "pending", tts: "pending", render: "pending" };
  const frontier = review.job_kind ? KIND_STAGE[review.job_kind] : undefined;
  if (frontier) {
    const at = ORDER.indexOf(frontier);
    ORDER.forEach((k, i) => { if (i < at) states[k] = "done"; });
    const own = fromJob(liveState ?? review.job_state);
    // A finished chain tail that still hands off to a later job counts as done for its own stage.
    states[frontier] = review.job_kind === "preview_render" && own === "done" ? "pending"
      : own === "pending" && review.state === "processing" ? "running" : own;
  }
  states.download = source.source_status === "downloaded" ? "done"
    : source.source_status === "failed" ? "failed"
      : source.source_status === "downloading" ? "running" : states.download;
  switch (summary.active_extraction_status) {
    case "complete": states.extract = "done"; break;
    case "no_content": case "unsupported": states.extract = "review"; break;
    case "failed": states.extract = "failed"; break;
    case "queued": case "running": states.extract = "running"; break;
    default: break;
  }
  if (frontier === "extract" && ["failed", "cancelled"].includes(liveState ?? review.job_state ?? "")) states.extract = "failed";
  if (renderState) {
    const r = fromJob(renderState);
    if (r !== "pending") states.render = r;
  }
  const ai = followsAiRun(summary);
  let runDetail: string | null = null;
  if (ai && summary.ai_run) {
    // The summary does not expose translated cues or the AI voice track, so stages come from the job frontier and
    // extraction status above. The run only adds: a preview job/render as evidence (it implies Translation and Voice),
    // and, for an active run, the first unfinished stage as running once Download is done.
    // A previous preview must not override a job that is running again or needs attention.
    const previewDone = (review.job_kind === "preview_render" && (liveState ?? review.job_state) === "completed")
      || (renderState ?? summary.latest_render?.state) === "completed";
    if (previewDone) {
      const unfinished = ORDER.findIndex((k) => ["running", "review", "failed"].includes(states[k]));
      ORDER.forEach((k, i) => {
        if (unfinished >= 0 && i > unfinished && states[k] === "done") states[k] = "pending";
        else if ((unfinished < 0 || i < unfinished) && ["translate", "tts", "render"].includes(k)) states[k] = "done";
      });
    }
    // Making the preview does not finish the AI's checks. Its last step is only
    // done after the run completes, including when those checks pause or fail.
    if (summary.ai_run.state !== "completed" && ORDER.every((k) => states[k] === "done")) {
      states.render = AI_ACTIVE.includes(summary.ai_run.state) ? "running"
        : summary.ai_run.state === "failed" ? "failed" : "review";
    }
    if (AI_ACTIVE.includes(summary.ai_run.state)) {
      const open = ORDER.find((k) => k !== "download" && states[k] !== "done");
      if (states.download === "done" && open && states[open] === "pending") states[open] = "running";
      runDetail = summary.ai_run.detail?.trim() || null;
    }
  }
  return STAGES.map((s) => {
    const label = stageLabel(s.key, ai);
    const text = states[s.key] === "running" && runDetail ? runDetail : translate(`batch.stages.state.${states[s.key]}`);
    return { ...s, label, state: states[s.key], detail: translate("batch.stages.detail", { label, state: text }) };
  });
}
